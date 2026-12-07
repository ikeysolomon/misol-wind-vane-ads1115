# Hardware notes

## The vane

The MS-WH-SP-WD contains eight reed switches, each with its own resistor.
Published nominal values:

| Heading | N | NE | E | SE | S | SW | W | NW |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Resistor | 33 k | 8.2 k | 1 k | 2.2 k | 3.9 k | 16 k | 120 k | 64.9 k |

Between two primary positions, the magnet closes both neighbouring switches, so
the vane reads the two resistors in parallel. That gives 16 distinct values
(`NOMINAL_RESISTANCES` in [misol_vane/vane.py](../misol_vane/vane.py)).

### Where the table comes from

The vane is a Fine Offset OEM part. The same unit is sold as the MISOL
WH-SP-WD, the Argent Data Systems 80422 kit and the SparkFun SEN-15901 kit.
The values in this repo come from these published sources:

| Source | What it publishes |
| --- | --- |
| [Argent Data Systems 80422 datasheet](https://www.argentdata.com/files/80422_datasheet.pdf) | All 16 resistances, plus the expected voltage for each with a 5 V supply and a 10 kΩ pull-up. |
| [SparkFun SEN-15901 datasheet](https://cdn.sparkfun.com/assets/d/1/e/0/6/DS-15901-Weather_Meter.pdf) | The OEM's bilingual (Chinese/English) sheet, with the same 16 resistances. |
| [MISOL WH-SP-WD listing](https://www.misolie.net/products/spare-part-for-weather-station-to-test-the-wind-direction) | Photos only, with no electrical data. They show the same housing, with the anemometer's RJ11 socket in the base. |

Other projects that name the MISOL WH-SP-WD use the same table:

- [tiimsvk/WeatherStation-V-3.0-Esphome](https://github.com/tiimsvk/WeatherStation-V-3.0-Esphome/blob/main/weather-station.yaml) lists the resistances with a 10 kΩ pull-up.
- [Lucasgb7/Weather_Station](https://github.com/Lucasgb7/Weather_Station/blob/master/src/main.cpp) uses ESP32 ADC windows for 3.3 V and 10 kΩ, labelled with the same resistances.
- [mmornati/weather-station-zigbee](https://github.com/mmornati/weather-station-zigbee/blob/main/docs/01-hardware-and-wiring.md) describes the kit as "Misol / Fine Offset … also sold as SparkFun SEN-15901".

The code stores only the resistances and calculates every voltage from them
(`misol-vane table`, the diagrams). With 5 V and a 10 kΩ pull-up, all 16
calculated voltages match Argent's published column within ±0.005 V, which is
rounding. `test_nominal_table_matches_argent_published_voltages` pins that.

**Checking your vane:** with the vane unplugged, measure the vane pair at N
(≈33 kΩ), E (≈1 kΩ), S (≈3.9 kΩ) and W (≈120 kΩ). If any reading is far off,
record your vane with `misol-vane calibrate`, then read with `--table` (see
[Calibration and mounting](#calibration-and-mounting)).

### Finding the vane pair

The vane usually arrives on an RJ11 cable, which on many MISOL and
SparkFun-style kits it shares with the anemometer. Don't rely on pin position:

1. With the plug disconnected, measure resistance between each pair of contacts.
2. The vane pair reads a value from the table above, between 0.7 kΩ and 120 kΩ,
   and changes as you turn the vane.
3. The anemometer pair flips between open and near 0 Ω as the cups turn. Leave
   it unconnected, or wire it to a GPIO for wind speed.

The vane isn't polarised, so either wire can go to SIG.

## Divider and input limits

- The pull-up runs from the board's VCC to A0, with the vane from A0 to GND. A
  10 kΩ pull-up keeps every pair at least 30 mV apart (ENE vs E at 3.3 V), which
  is about 240 ADC counts on the ±4.096 V range. A 4.7 kΩ pull-up widens that
  gap but draws more current. A 22 kΩ pull-up shrinks it to about 15 mV.
- Never let an input go above VDD + 0.3 V. The board's own VCC feeds the
  divider, so this can't happen as wired.
- A 100 nF capacitor from A0 to GND is optional. It helps on long cable runs.
- `misol-vane table --supply-voltage 5 --pullup 4700` prints the expected
  voltages for other values.

### Supply tolerance

The decoder works on the ratio `V(A0) / V(supply)`. If the code assumes 3.3 V
and the rail is actually 3.22 V, every ratio is about 2.4 % off, which is enough
to confuse SW (0.615) with WSW (0.585). Jumpering the A1 port's signal pin to
its `+` pin lets the code measure the rail on every reading (`--supply-channel
1`), which removes this error. `misol-vane table` prints the tolerance for your
pull-up.

### Power consumption

The vane has no powered electronics, but the divider still draws current:
current flows from VCC through the 10 kΩ pull-up and the vane's selected
resistance to GND. The ADS1115 input itself is high impedance; it does not
provide the excitation current. With the nominal table, the divider draws
about 25–309 µA at 3.3 V, or 38–468 µA at 5 V, depending on vane direction.
The largest draw is at ESE (688 Ω); the smallest is at W (120 kΩ). That is
about 0.08–1.02 mW at 3.3 V.

The ADS1115's own conversion current is small by comparison. In single-shot
mode it powers down between conversions. At the configured 128 samples per
second, one conversion takes about 8 ms; at one reading per second, the
converter's average current is only a few microamps, rather than its roughly
150 µA while converting continuously. The I²C pull-ups add little at that
reading rate.

These figures describe the divider and ADC, not necessarily the complete
DFRobot breakout. A power LED or regulator on a particular board revision can
draw more than the sensor circuit, so measure the module's supply current if
you need an accurate system budget. For a Raspberry Pi, an extra milliwatt is
negligible beside the computer's own consumption. For a battery-powered build,
the divider is the main load to address: switching its supply on only while
taking a reading can reduce its average draw, but requires coordinating the
switched rail, ADC reading and supply-ratio measurement.

## Address and cascading

The board's ADDR switch selects 0x48 (default) or 0x49. Two boards can share
one bus, giving up to eight inputs. Pass `--address 0x49` or
`ADS1115(address=0x49)` for the second board.

## Calibration and mounting

- `misol-vane calibrate --output vane.json` asks you to point the vane at each
  of the 16 marks. It records the median ratio at each mark, then checks that
  the table is usable: unique headings, ratios strictly between 0 and 1, and no
  two headings with the same ratio.
- Mount the vane with its N mark facing true north. If that isn't possible, use
  `--offset` (Python) or `OFFSET_DEG` (Arduino) to correct the heading.
- Readings outside the table are reported as faults:
  - `open` means a cable fault or a broken switch;
  - `short` means a pinched cable.

## Why the Python driver is not imported directly

`vendor/DFRobot_ADS1115` keeps DFRobot's upstream code unchanged. The Arduino
sketch uses that library as-is. The Python side reimplements the driver
(`misol_vane/ads1115.py`), because the upstream `python/raspberry` module:

- opens `smbus.SMBus(1)` when imported, so importing it fails on a PC or in CI,
  and bus 1 is hard-coded;
- keeps gain, channel and address in module globals, so two boards (0x48 and
  0x49) can't be used at once;
- sets continuous mode while also requesting a single-shot conversion, then
  sleeps a fixed 100 ms per read instead of polling the conversion-ready bit;
- converts negative readings by subtracting 65535 instead of 65536;
- returns truncated whole millivolts in a dict. That's enough for the vane, but
  it hides the 16-bit resolution.

The replacement uses the same registers and gain table, with:

- an injectable bus, so it can be tested without hardware;
- per-instance state;
- single-shot conversions that poll the OS bit, with a timeout;
- floating-point volts.
