/*
 * MISOL MS-WH-SP-WD wind vane -> DFRobot Gravity I2C ADS1115 (DFR0553) -> Arduino.
 *
 * Wiring: docs/wiring/arduino-uno-wiring.svg
 *   - Gravity I2C port to the Uno's 5V, GND, SDA (A4) and SCL (A5).
 *   - Vane between A0 signal and GND, 10k pull-up from A0 signal to A0 VCC.
 *   - Optional: A1 signal tied to A1 VCC so the divider supply is measured.
 *
 * Requires the DFRobot_ADS1115 library (vendored in vendor/DFRobot_ADS1115;
 * see README for installation).
 */

#include <Wire.h>
#include <DFRobot_ADS1115.h>

// Board address switch: ADS1115_IIC_ADDRESS0 (0x48) or ADS1115_IIC_ADDRESS1 (0x49).
const uint8_t ADC_ADDRESS = ADS1115_IIC_ADDRESS0;
const uint8_t VANE_CHANNEL = 0;
// Set to 1 when A1 signal is tied to A1 VCC; otherwise SUPPLY_MV is assumed.
#define USE_SUPPLY_CHANNEL 1
const uint8_t SUPPLY_CHANNEL = 1;
const float SUPPLY_MV = 5000.0;
const float PULLUP_OHMS = 10000.0;
// Degrees added to every heading when the vane's N mark can't face true north.
const float OFFSET_DEG = 0.0;

struct VanePosition {
  float headingDeg;
  float ohms;
};

// Nominal resistances shared by MISOL/Fine Offset and SparkFun SEN-15901 vanes.
const VanePosition POSITIONS[16] = {
  {0.0, 33000},    {22.5, 6570},   {45.0, 8200},   {67.5, 891},
  {90.0, 1000},    {112.5, 688},   {135.0, 2200},  {157.5, 1410},
  {180.0, 3900},   {202.5, 3140},  {225.0, 16000}, {247.5, 14120},
  {270.0, 120000}, {292.5, 42120}, {315.0, 64900}, {337.5, 21880},
};

DFRobot_ADS1115 ads(&Wire);
float expectedRatio[16];
float openThreshold;
float shortThreshold;

const char *compassName(float headingDeg) {
  static const char *NAMES[16] = {"N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
                                  "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"};
  int index = (int)((headingDeg + 11.25) / 22.5) % 16;
  return NAMES[index];
}

void setup() {
  Serial.begin(115200);
  ads.setAddr_ADS1115(ADC_ADDRESS);
  ads.setGain(eGAIN_TWOTHIRDS);  // +/-6.144 V range, needed for a 5 V divider
  ads.setMode(eMODE_SINGLE);
  ads.setRate(eRATE_128);
  ads.setOSMode(eOSMODE_SINGLE);
  ads.init();

  float lowest = 1.0;
  float highest = 0.0;
  for (uint8_t i = 0; i < 16; i++) {
    expectedRatio[i] = POSITIONS[i].ohms / (POSITIONS[i].ohms + PULLUP_OHMS);
    lowest = min(lowest, expectedRatio[i]);
    highest = max(highest, expectedRatio[i]);
  }
  openThreshold = (highest + 1.0) / 2.0;
  shortThreshold = lowest / 2.0;
}

void loop() {
  if (!ads.checkADS1115()) {
    Serial.println(F("ADS1115 not found - check the I2C cable and address switch"));
    delay(1000);
    return;
  }

  float vaneMv = ads.readVoltage(VANE_CHANNEL);
#if USE_SUPPLY_CHANNEL
  float supplyMv = ads.readVoltage(SUPPLY_CHANNEL);
#else
  float supplyMv = SUPPLY_MV;
#endif
  if (supplyMv < 100) {
    Serial.println(F("Supply channel reads ~0 V - check A1 wiring or set USE_SUPPLY_CHANNEL 0"));
    delay(1000);
    return;
  }

  float ratio = vaneMv / supplyMv;
  Serial.print(F("vane "));
  Serial.print(vaneMv, 0);
  Serial.print(F(" mV  supply "));
  Serial.print(supplyMv, 0);
  Serial.print(F(" mV  ratio "));
  Serial.print(ratio, 4);

  if (ratio >= openThreshold) {
    Serial.println(F("  FAULT open circuit"));
  } else if (ratio <= shortThreshold) {
    Serial.println(F("  FAULT short circuit"));
  } else {
    uint8_t best = 0;
    for (uint8_t i = 1; i < 16; i++) {
      if (fabs(expectedRatio[i] - ratio) < fabs(expectedRatio[best] - ratio)) {
        best = i;
      }
    }
    float heading = fmod(POSITIONS[best].headingDeg + OFFSET_DEG + 360.0, 360.0);
    Serial.print(F("  heading "));
    Serial.print(heading, 1);
    Serial.print(F(" deg "));
    Serial.println(compassName(heading));
  }

  delay(1000);
}
