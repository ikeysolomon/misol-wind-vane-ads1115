# Hardware notes

For a first installation, start with the [README quick start](../README.md#raspberry-pi-quick-start).
For details, see:

- [Troubleshooting](#troubleshooting) — symptoms, likely causes and fixes.
- [Installation and command reference](#installation-and-command-reference).
- [Finding the vane pair](#finding-the-vane-pair) and [the DFR0553 board](#the-dfr0553-board).
- [Divider and input limits](#divider-and-input-limits) — electrical calculations.
- [Calibration and mounting](#calibration-and-mounting) — options, checks and offsets.
- [Hardware validation](#hardware-validation) and [evidence status](#evidence-status).

## Troubleshooting

| Symptom | Likely cause | Corrective action |
|---|---|---|
| ADC not detected | I²C is disabled, wiring is wrong or loose, or the address differs | Enable I²C, check SDA/SCL/VCC/GND and run `i2cdetect -y 1`; use `0x49` if the DFR0553 address switch selects it |
| ADC cannot be opened | I²C is disabled or the user lacks permission | Check `/dev/i2c-1` and I²C group access; enable I²C and reconnect after any group change |
| ADC reports a full-scale error | Input exceeds the selected ADC range | Use `--full-scale 4.096` or a larger range, confirm 3V3 power and recheck the divider wiring; never exceed the input voltage limit |
| Supply voltage is incorrect or headings shift | A1 is not sensing the supply or wiring is wrong | Connect A1 signal to A1 `+` and select A1 in setup; otherwise measure the rail and configure `--supply-voltage` |
| Headings are consistently rotated | Housing is not aligned with the nominal table | Calibrate with the housing fixed in place, or use `--offset` to add a heading correction |
| Direction jumps between positions | Poor calibration, electrical noise, loose joints or wrong pull-up value | Check the vane pair, resistor and joints; recalibrate with steady airflow and identify noise before adding a filter |
| Open-circuit fault | Vane wire, RJ11 connection or joint is disconnected | Disconnect power, identify the vane pair and check continuity with a multimeter; repair or reseat the wiring |
| Short-circuit fault | Vane or wiring is shorted, or A0 is connected to GND | Disconnect power and check for unintended connections between A0 signal and GND |
| Calibration warns of large deviations | Resistors differ from nominal or a position was mislabelled | Repeat the compass alignment, use `--all-positions`, and check that airflow sets the requested position |

## Installation and command reference

The [quick start](../README.md#raspberry-pi-quick-start) installs the pinned
release using `scripts/install-linux.sh`. The script requires Python 3.11 or
newer, checks the version before and after installing prerequisites, and
places the isolated environment and command under `~/.local`. Run it as a
normal user. It can enable I²C and add the user to the I²C group, but does not
reboot automatically. Add `~/.local/bin` to `PATH` and reconnect or reboot as
instructed.

The installer defaults to its release tag; `MISOL_VANE_REPOSITORY_REF` selects
another ref and `MISOL_VANE_I2C_BUS` changes the bus used by the installer.
Download the current installer again when upgrading, since an older script may
select its old tag. It verifies an existing checkout's origin before updating.
`--setup` starts the guided wizard after installation; if `/dev/i2c-1` is
unavailable, it preserves the installation and prints the command to run after
reboot.

For driver-only installation, run the reviewed installer with `--driver-only`.
If no calibration exists, it installs an **uncalibrated nominal** table for a
4.7 kΩ pull-up, A0 vane input, A1 supply sensing and DFR0553 at `0x48` on bus 1.
Fit the A1 jumper, verify headings against a compass, and run setup to
calibrate. Installation does not read the ADC. Existing calibration is
preserved; invalid or incomplete existing files are reported without being
overwritten and must be inspected or restored before retrying.

For manual installation instead:

```sh
sudo apt-get update
sudo apt-get install -y git python3 python3-venv python3-pip i2c-tools
sudo raspi-config nonint do_i2c 0
sudo reboot
```

After reconnecting, check `i2cdetect -y 1`, then:

```sh
git clone https://github.com/ikeysolomon/misol-wind-vane-ads1115.git
cd misol-wind-vane-ads1115
python3 -m venv .venv && . .venv/bin/activate
pip install .
misol-vane setup --eight-positions
misol-vane read --json --count 20
```

For direct measurement of all 16 directions, replace `--eight-positions` with
`--all-positions`. Add `--verify` to revisit the measured directions before
installation.

Setup records hardware settings and an installed calibration; subsequent plain
`read` commands use them. `--table PATH` selects another table, `--nominal`
ignores the installed calibration, and `MISOL_VANE_CALIBRATION` changes its
path. For a separate calibration file use `misol-vane calibrate --output
vane.json --all-positions`, then `misol-vane read --table vane.json`. For
another DFR0553 address, configure setup accordingly or pass `--address 0x49`
to both standalone commands. The physical ADDR switch must match.
`--table` and `--nominal` are mutually exclusive. If no installed calibration
is found, `read` warns before using the uncalibrated nominal table; its headings
may be rotated.

For a circular average, use `misol-vane read --average 8 --sample-interval
0.1 --interval 1 --json --count 20`. The sample interval is the delay between
samples; the interval is the delay between results. Fault samples are excluded
and the JSON includes good and total counts. A missing or cancelled direction
is `null`.

For long-running reads, `--retries 3` permits three retries per result for
supply faults and, separately, I²C errors or conversion timeouts. Override
either budget with `--supply-fault-retries` or `--io-fault-retries`. Retries
warn, wait 0.1 seconds and restart the entire reading or average; a wedged bus
may still require intervention. Calibration retries a position up to twice on a
supply fault, discarding the partial window.

When reporting a hardware issue, run `misol-vane diagnose` and paste its output.
It reports the software and Python versions, I²C bus and detected addresses,
the ADC configuration register, each channel's voltage range with raw ADC
counts, the measured supply minimum and maximum, and the installed
calibration's provenance (measured versus inferred positions, offset,
verification, closest pair). It uses the saved calibration's hardware settings
and still reports when the ADC cannot be opened or the calibration file is
invalid, listing each problem under "Warnings". Options: `--samples N` and
`--interval SECONDS` (readings per channel, default 20 at 0.05 s), `--table
PATH` or `--nominal` to choose the table, and `--json` for a machine-readable
report. It exits 0 whenever the report was produced, so read the warnings.
Also include the Pi model/OS, ADC revision, pull-up, calibration mode and any
wrong headings, and, for an installer installation, the commit from:

```sh
cat "${MISOL_VANE_VENV_DIR:-$HOME/.local/share/misol-wind-vane-venv}/.misol-vane-source-commit"
```

Manual installs can report the checkout commit instead. The `v0.1.0` tag was
temporarily moved, so its version alone cannot distinguish every historical
installation.

## The vane

The MS-WH-SP-WD is assumed to contain eight reed switches, each with its own
resistor, as the Argent and SparkFun datasheets show for their vanes (see
[Where the table comes from](#where-the-table-comes-from)). Published nominal
values:

| Heading | N | NE | E | SE | S | SW | W | NW |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Resistor | 33 k | 8.2 k | 1 k | 2.2 k | 3.9 k | 16 k | 120 k | 64.9 k |

Between two primary positions, the magnet closes both neighbouring switches, so
the vane reads the two resistors in parallel. That gives 16 distinct values
(`NOMINAL_RESISTANCES` in [misol_vane/vane.py](../misol_vane/vane.py)).

### Where the table comes from

The values in this repo come from the Argent and SparkFun datasheets:

This design uses a **4.7 kΩ pull-up**. The source descriptions below retain
their published resistor values; they are not wiring instructions for this build.

| Source | What it publishes |
| --- | --- |
| [Argent Data Systems 80422 datasheet](https://www.argentdata.com/files/80422_datasheet.pdf) | All 16 resistances, plus the expected voltage for each with a 5 V supply and a 10 kΩ pull-up. |
| [SparkFun SEN-15901 datasheet](https://cdn.sparkfun.com/assets/d/1/e/0/6/DS-15901-Weather_Meter.pdf) | The OEM's bilingual (Chinese/English) sheet, with the same 16 resistances. |
| [MISOL WH-SP-WD listing](https://www.misolie.net/products/spare-part-for-weather-station-to-test-the-wind-direction) | Photos only, with no electrical data. The housing looks similar. |

Other projects that name the MISOL WH-SP-WD use the same table:

- [tiimsvk/WeatherStation-V-3.0-Esphome](https://github.com/tiimsvk/WeatherStation-V-3.0-Esphome/blob/main/weather-station.yaml) lists the resistances with a 10 kΩ pull-up.
- [Lucasgb7/Weather_Station](https://github.com/Lucasgb7/Weather_Station/blob/master/src/main.cpp) uses ESP32 ADC windows for 3.3 V and 10 kΩ, labelled with the same resistances.
- [mmornati/weather-station-zigbee](https://github.com/mmornati/weather-station-zigbee/blob/main/docs/01-hardware-and-wiring.md) describes the kit as "Misol / Fine Offset … also sold as SparkFun SEN-15901".

### Prior art and field data

Similar projects corroborate parts of this design. None measured a MISOL vane,
and none amounts to a 16-position validation.

| Project | What it shows | Limits |
| --- | --- | --- |
| [rrochati/weather-station `windvane.py`](https://github.com/rrochati/weather-station/blob/5433edb4d089fb63122ed854225ae142039f8bb3/modules/windvane.py) | The same DFR0553 board on a Pi 5, ±4.096 V range, 10 kΩ divider, with 16 voltages described as "Custom calibrated values from your SparkFun Weather Kit". If the 10 kΩ goes to ground and the vane to 3.3 V, 14 of the 16 fall within 40 mV of the values calculated from the nominal table, and W, NW, N, NNW, SW and NE within 12 mV. **This shows the measurements resemble the expected voltage pattern, not that all 16 positions were identified:** 40 mV is wider than the 30 mV closest gap between two directions, so a value within 40 mV can't single out which of two neighbouring levels it belongs to. | SparkFun, not MISOL. The divider orientation isn't stated, so it is inferred from the fit. Only 12 of the 16 nominal levels appear; two pairs of headings share a value (0.252/0.254 V, 1.260/1.261 V); and the headings don't line up with the nominal ones. That looks like missed or mislabelled positions, the failure described in [Calibration and mounting](#calibration-and-mounting). |
| [switchdoclabs/SDL_Pi_WeatherRack](https://github.com/switchdoclabs/SDL_Pi_WeatherRack/blob/bdb93ef0683216d53f36e2e50a1b09f1542d7be9/SDL_Pi_WeatherRack.py) | A long-standing Python driver reading the 80422 vane through an ADS1015/ADS1115 on a Pi. | It uses Argent's 5 V voltage column with a ±5 % window and a fixed 0.66 scale factor for 3.3 V, rather than ratios. A comment calls the 315° chart value wrong. The current Argent sheet gives 4.33 V, which matches 64.9 kΩ. |
| [AndresMercad0/PiZero_LowCost_WeatherAirQualityStation](https://github.com/AndresMercad0/PiZero_LowCost_WeatherAirQualityStation/blob/2b890e615cb4036377a07964a5e75111c2254f93/codeAllSensors.py) | SparkFun kit, ADS1115, 10 kΩ pull-up, on a Pi Zero 2 W. It measures the divider supply on A3 "because of the voltage drop", the same idea as `--supply-channel`. | Calculated table only. |
| [Raspberry Pi Foundation, "Build your own weather station"](https://github.com/RaspberryPiLearning/build-your-own-weather-station/blob/master/en/step_8.md) | Calculates the vane voltages for 3.3 V from the same resistances, and recommends 4.7 kΩ for its 10-bit MCP3008. | Calculated, not measured. This build also uses 4.7 kΩ to increase the voltage-noise margin, even though the ADS1115 has finer resolution ([Divider and input limits](#divider-and-input-limits)). |
| [BeardedTinker/SolarWS](https://github.com/BeardedTinker/SolarWS/blob/1eab2558224f7d6ccda740a5a76d7353458d248d/README.md) | Uses a MISOL MS-WH-SP-WD and advises measuring the resistance at each position by hand. | Publishes no values. |

Searches of GitHub found no independent published measurement of a MISOL
vane's resistances, and no report that a MISOL unit differs from the table.
The single-unit field ratios below do not establish its exact resistances.

**This is an assumption, not an established fact.** The datasheets document
the Argent and SparkFun vanes. Other projects using the table with MISOL vanes,
and the similar housing, suggest that all three are the same Fine Offset part.
Neither shows that the MISOL unit has identical internal components. Treat the
table as unverified for a MISOL vane until that vane has been measured
([Hardware validation](#hardware-validation)). Calibration replaces the table
with measured ratios in any case.

The code stores only the resistances and calculates every voltage from them
(`misol-vane table`, the diagrams). With 5 V and a 10 kΩ pull-up, all 16
calculated voltages match Argent's published column within ±0.005 V, which is
rounding. `test_nominal_table_matches_argent_published_voltages` pins that. This
shows that the code matches the Argent datasheet, not that it matches your vane.

### Single-unit field observations

The following is a **provisional descriptive summary**, not a manufacturer
specification or a validated calibration. It uses six distinct user-provided
eight-position runs on one MISOL vane with a DFRobot DFR0553 ADS1115,
a nominal 4.7 kΩ pull-up and A1 supply sensing, plus the reported retries.
One repeated log was counted only once. The logs report each capture's median
ratio, not all individual samples: each capture median is weighted equally,
even though captures used 24 or 40 samples.

For each heading, the mean below includes capture medians within 0.0100 ratio
of that heading's median of capture medians. This descriptive cutoff excludes
conflicting observations; it does **not** prove which capture was correct.
Counts include retries and are not independent devices or experiments.

| Heading | Included / reported captures | All-capture mean ratio | All-capture equivalent V | Filtered mean ratio | Filtered equivalent V |
| --- | ---: | ---: | ---: | ---: | ---: |
| N | 6 / 9 | 0.9105 | 3.0048 V | 0.9621 | 3.1750 V |
| NE | 4 / 7 | 0.9160 | 3.0229 V | 0.9319 | 3.0754 V |
| E | 7 / 7 | 0.8747 | 2.8867 V | 0.8747 | 2.8867 V |
| SE | 6 / 6 | 0.6343 | 2.0932 V | 0.6343 | 2.0932 V |
| S | 6 / 7 | 0.1686 | 0.5564 V | 0.1754 | 0.5788 V |
| SW | 7 / 8 | 0.3077 | 1.0153 V | 0.3186 | 1.0515 V |
| W | 8 / 9 | 0.4486 | 1.4803 V | 0.4545 | 1.4998 V |
| NW | 4 / 8 | 0.7838 | 2.5865 V | 0.7722 | 2.5483 V |

Excluded capture medians were N: 0.7726, 0.7501, 0.8994;
NE: 0.9622, 0.8998, 0.8226; S: 0.1278; SW: 0.2308; W: 0.4011;
NW: 0.9321, 0.7501, 0.7498, 0.7496. The equivalent voltages are the
unrounded mean ratios multiplied by 3.3 V; the actual sensed supply voltage
was not logged, so these are **not measured voltages**. The reported headings
and approximately 270° nominal electrical offset have not been independently
verified, and the between-mark positions were not measured in these runs.
These observations cannot establish a manufacturer-wide pattern.

This table is documentation only: the driver does not use it as a default,
fit, or calibration. For another manufacturer or an uncertain switch pattern,
check electrical compatibility and measure all 16 positions using
`--all-positions`.

For this particular unit, the filtered means are within 0.0014 ratio of the
nominal table at a 270° electrical offset. As a starting point, try
`misol-vane read --nominal --supply-channel 1 --offset 90` and check north
first; if north reads south, try `--offset -90`. Independently check all 16
directions before relying on the result. Mounting and other vanes may differ.
`--nominal` ignores an installed calibration, and the offset must be included
on every command.

**Checking your vane:** with the vane unplugged, measure the vane pair at N
(≈33 kΩ), E (≈1 kΩ), S (≈3.9 kΩ) and W (≈120 kΩ). If any reading is far off,
record your vane with `misol-vane calibrate`, then read with `--table` (see
[Calibration and mounting](#calibration-and-mounting)). Measuring all 16
positions is step 3 of [Hardware validation](#hardware-validation).

### Finding the vane pair

This repo targets the vane **on its own, with its own RJ11 cable**, not a full
weather-station kit.

The standalone vane shown here has four conductors: **red, black, yellow and
green**. The photo confirms the wire colours on this unit, not which pair
carries the direction signal. In particular, do not assume red is power or
black is ground.

![Stripped MISOL wind vane cable showing four conductors](wiring/misol-vane-stripped-cable.png)

The [Argent 80422 datasheet](https://www.argentdata.com/files/80422_datasheet.pdf)
describes the full kit, in which "a short cable connects the two wind sensors"
and "the anemometer switch is connected to the inner two conductors of the RJ11
cable shared by the anemometer and wind vane (pins 2 and 3.)" It gives no pin
numbers for the vane itself. That pinout belongs to the kit's shared cable. It
says nothing about a standalone MISOL vane's cable, so don't rely on pin
position:

1. With the vane disconnected from all electronics, set the meter to
   resistance (Ω). Probe the plug contacts, or the bare wire ends if the plug
   has been removed. Keep the other bare ends apart.
2. Test all six pairs: red–black, red–yellow, red–green, black–yellow,
   black–green and yellow–green. Turn the vane slowly for each pair and pause
   at several angles.
3. Look for a single pair with repeatable resistance values that change as
   the vane turns. About 0.7 kΩ to 120 kΩ is expected from the published table,
   but has not been verified on this MISOL vane. A pair that stays open (`OL`)
   or only toggles between open and near 0 Ω is not the expected direction
   signal. If no pair or more than one pair matches, don't connect the ADC yet.

The vane pair isn't polarised, so either wire can go to SIG and the other to
GND. Leave the two unused wires disconnected and insulate them separately.

**First measurement on this unit:** black–green reads **8.15 kΩ**, within 1 %
of the 8.2 kΩ nominal NE value. The other five pairs (red–black, red–yellow,
red–green, black–yellow, yellow–green) showed no continuity, and the
black–green reading changes as the vane turns (see the sweeps below), so
**black and green are the vane pair** on this unit. Red and yellow are unused.

| Probes on black and green | Meter reading |
| --- | --- |
| ![Meter probes clipped to the black and green wires](wiring/misol-vane-black-green-probes.png) | ![Multimeter showing 8.15 kΩ](wiring/misol-vane-black-green-meter.png) |

### Bench resistance sweep

Eight sweeps were made on one standalone MISOL vane; the best (run 4b) is
shown. Resistance was measured across the black–green pair. The vane started
at compass south and turned clockwise as viewed from above (S → SW → W).

| Target vane bearing | Measured (kΩ) | Expected with −90° offset (kΩ) |
| --- | ---: | ---: |
| S | 120.100 | W: 120 |
| SW | 64.600 | NW: 64.9 |
| W | 32.870 | N: 33 |
| NW | 8.150 | NE: 8.2 |
| N | 1.002 | E: 1 |
| NE | 2.203 | SE: 2.2 |
| E | 3.924 | S: 3.9 |
| SE | 14.080 | SW: 16 |

The first seven readings are within 0.7 % of the expected values, supporting
a 90° mounting offset (`--offset -90`). The last reading matches nominal
WSW (14.12 kΩ), 22.5° clockwise from the expected SW (16 kΩ). No return-to-start
reading was recorded, so the heading map remains provisional.

## The DFR0553 board

The software also accepts other normal 7-bit I²C addresses for devices with
ADS1115-compatible registers; this does not imply the ADS1115 itself uses
those addresses. The DFRobot DFR0553 is the only board physically
tested here, and that testing is limited to I²C detection and live A0 reads;
the heading map and complete setup workflow remain unvalidated.

**Register compatibility does not make boards electrically interchangeable.**
The wiring, voltage limits, input-loading and power estimates below are
**DFR0553-specific**, based on the DFRobot V1.0 reference schematic. Before
using another board, check its schematic and datasheets for:

- Supply routing, regulators, analogue connector pins and ADC input limits;
  verify the divider and any supply-sense input remain within those limits.
- I²C pull-up resistors and their supply rail; verify SDA and SCL levels are
  safe for the Pi's 3.3 V GPIO.
- Analogue series resistors, onboard pull-ups and filters, and ADC input
  loading; these can alter the divider voltage and decoded headings. Verify
  the fitted divider resistance, then calibrate and check known headings.

From the [DFR0553 schematic V1.0](https://dfimg.dfrobot.com/wiki/19356/DFR0553_gravity-ads1115-16-big-adc-module_schematics_V1.0.pdf)
(linked from the [DFRobot wiki](https://wiki.dfrobot.com/dfr0553/)):

- **ADS1115 VDD (pin 8) is the board's `VDD` net**, the same net as the I²C
  ports' VCC pin (P1/P2 pin 4), every analogue port's `+` pin (P4), the
  decoupling capacitors C1/C2 and the regulator's input. The chip therefore runs
  at whatever voltage powers the board: 3.3 V from the Pi's 3V3.
- **An LP5907-3.3 regulator** takes `VDD` in and produces a separate `3V3` net,
  clamped by a 3.6 V zener (D1). On the schematic, `3V3` feeds only the I²C
  pull-ups R1 and R2 (10 kΩ). It does **not** power the ADS1115. With a 3.3 V
  supply the regulator is in dropout, and its output sits slightly below VDD.
- **300 Ω resistors (R5–R8) are in series with A0–A3**, between the port
  signal pins and the chip's inputs.

What follows from that:

- *Input limit.* The ADS1115's analogue inputs must stay within GND − 0.3 V and
  VDD + 0.3 V ([TI ADS1115 datasheet, SBAS444E](https://www.ti.com/lit/ds/symlink/ads1115.pdf),
  Absolute Maximum Ratings and Equation 3). The pull-up goes to A0's `+` pin,
  which is VDD, so the divider's highest output is VDD × 0.962 at W (3.18 V)
  and VDD on an open circuit, both inside the limit. A pull-up taken from the
  Pi's 5 V pins (2 and 4) would put 4.81 V on A0 at W, above the 3.6 V limit.
  Don't wire the pull-up to anything except the port's `+` pin.
  `test_divider_fed_from_the_pi_3v3_stays_inside_the_input_limit` and
  `test_pullup_from_the_pi_5v_pin_would_exceed_the_limit` compute both cases.
- *I²C levels.* SDA and SCL are pulled to the board's `3V3` net, which suits
  the Pi's 3.3 V GPIO. This hasn't been checked on an oscilloscope.
- *Series resistors and input loading.* The ADS1115's input is a switched
  capacitor that draws a small average current. TI specifies 6 MΩ common-mode and
  15 MΩ differential input impedance on the ±4.096 V range. Treating a
  single-ended input as those two in parallel (4.3 MΩ) and taking the worst
  source impedance (4.7 kΩ ∥ 120 kΩ at W, plus 300 Ω, = 4.82 kΩ), the vane reading
  is pulled low by roughly 0.1 % (0.113 % in the test). Treat this as an
  order-of-magnitude estimate, not a bound. The ADS1115's input is a
  switched-capacitor stage with internal nodes near 0.7 V (TI describes
  this in the datasheet), so its common-mode and differential impedances are
  not two ordinary resistors to ground, and the real loading depends on
  data rate, input voltage and source impedance. The estimate is well under
  the 1.35 % ratio error the table tolerates, and calibration absorbs a
  constant offset. The supply-sense channel sees only the 300 Ω, a much
  smaller error. `test_input_loading_error_is_well_inside_the_supply_tolerance`
  reproduces the arithmetic only. Nothing here has been measured.

## Divider and input limits

See the [divider schematic](wiring/vane-divider-schematic.svg) and
[expected voltage chart](wiring/direction-voltages.svg).

- The pull-up runs from the A0 port's `+` pin (the board's VDD) to A0, with the
  vane from A0 to GND. The chosen **4.7 kΩ pull-up** keeps every pair at least
  53.0 mV apart (ENE vs E at 3.3 V), which is 424 ADC counts on the ±4.096 V
  range (125 µV per count). Compared with 10 kΩ (30.0 mV / 240 counts), it
  increases the margin against voltage noise, but draws more current and cuts
  supply tolerance from **2.44 % to 1.35 %**. Measure the supply on A1 to
  remove supply error. A 22 kΩ pull-up shrinks the gap to 15 mV.
- The input limit is covered under [The DFR0553 board](#the-dfr0553-board).
- A 100 nF capacitor from A0 to GND is shown as optional; **leave it out at
  first.** With the 4.82 kΩ source it makes a low-pass filter with a time
  constant of at most 0.48 ms (cutoff about 330 Hz). That is far too high to
  attenuate 50 or 60 Hz mains interference, so don't fit it for that. It may
  help with higher-frequency pickup, but that is untested. If readings turn
  out noisy, find the noise frequency first and then choose the capacitor.
- `misol-vane table` prints the expected voltages for the default 4.7 kΩ
  pull-up; `--pullup` accepts other values in ohms. If you change the physical
  pull-up, regenerate any saved calibration table: its ratios depend on that
  resistor.

### Supply tolerance

The decoder works on the ratio `V(A0) / V(supply)`. Without supply sensing, the
code assumes 3.3 V, and every ratio is off by the supply's relative error. The
nominal table with 4.7 kΩ tolerates **1.35 %**, limited by N (0.875) and
WNW (0.900), whose ratio gap is 0.0243. A 3.26 V rail (1.21 % low) still
decodes SW, but a 3.25 V rail (1.52 % low) reads SW as WSW
(`test_supply_tolerance_example`). The SW/WSW pair alone has a 1.47 %
tolerance; it is not the table's limiting pair. Jumpering the A1 port's signal pin
to its `+` pin (recommended) lets the code measure the rail on every reading
(`--supply-channel 1`), which removes this error. The two channels are
converted one after the other (about 8 ms apart at 128 SPS), so ripple between
the two conversions still adds a small error; it is small next to the 1.35 %
margin. `misol-vane table` prints the
tolerance for your pull-up.

### Power consumption

The vane has no powered electronics, but the divider still draws current:
current flows from VDD through the 4.7 kΩ pull-up and the vane's selected
resistance to GND. The ADS1115 input is high impedance (see above) and doesn't
supply that current. With the nominal table, the divider draws 26.5–612.5 µA at
3.3 V, depending on direction: most at ESE (688 Ω),
least at W (120 kΩ). That is 0.09–2.02 mW at 3.3 V.

The ADS1115 takes 150 µA (typical) while converting and 0.5 µA in power-down
(TI SBAS444E, Electrical Characteristics). In single-shot mode it powers down
after each conversion, and at 128 samples per second a conversion takes
1/128 s (section 7.3.6). At one reading per second the conversions average
1.2 µA, or 2.3 µA with the supply-sense channel.

The rest of the board, from the V1.0 schematic, is the LP5907 regulator, with
12 µA typical quiescent current (TI LP5907 datasheet, SNVS798Q), and the I²C
pull-ups, which draw current only while a line is held low. The schematic shows
no power LED. Adding the ADS1115's power-down current gives **about 12.5 µA.
That is a theoretical standby estimate built from typical datasheet values
and the schematic, not the current you should expect to measure.**
`test_divider_current_and_power` and `test_board_idle_and_conversion_current`
reproduce these figures.

DFRobot's own [DFR0553 product page](https://www.dfrobot.com/product-1730.html)
gives **"Operating Current: 2~3mA (Not include sensor module)"**, 160–240
times the estimate above. The discrepancy remains **unresolved pending an
actual DFR0553 current measurement**. The two figures have not been reconciled.
Possible reasons:

- DFRobot's figure may describe continuous conversion, or the board as
  shipped with its default configuration, rather than single-shot standby.
  (The ADS1115's config register defaults to single-shot, power-down mode,
  MODE = 1 in reset value 8583h (TI SBAS444E, Config register), so a 2–3 mA
  draw would have to come from something other than an idle converter.)
- The board may have parts or revisions the V1.0 schematic doesn't show, such
  as a power LED.
- The figure may be a conservative rating rather than a measurement.

Until someone measures a real board, budget for DFRobot's **2–3 mA**. Don't
use the 12.5 µA figure as an expected real-world measurement: it is a
theoretical estimate from typical datasheet values and the V1.0 schematic,
not a lower bound.

None of the figures in this section has been measured. Board revisions after
V1.0 may differ, so measure the module's supply current if you need an
accurate budget. For a Raspberry Pi, even 3 mA at 3.3 V (10 mW) is negligible
beside the computer's own consumption. For a battery-powered build, measure
first: if DFRobot's figure holds, the board, not the divider, is the main load.
Powering the board or divider only while reading would cut the average draw,
but the switched rail, the ADC reading and the supply-ratio measurement would
then need coordinating.

## Address and cascading

The **DFRobot DFR0553 board's ADDR switch selects `0x48` (default) or `0x49`
only**. Set it to match the address used by the driver. Two such boards can
share a bus, giving up to eight inputs: set one to each address and pass
`--address 0x49` or `ADS1115(address=0x49)` for the second board.

The ADS1115 chip itself has four possible I²C addresses, `0x48`–`0x4B`;
the DFR0553's switch does not provide `0x4A` or `0x4B`.

The driver and setup also accept other normal 7-bit addresses (`0x03`–`0x77`)
for ADS1115-compatible register devices. Confirm compatibility and electrical
limits against that device's documentation before use. An I²C response or a
passing config-register sanity check does not establish device identity or
compatibility.

## Calibration and mounting

A temporary [chalk-mark guide](calibration-chalk-marks.png) can make each
requested direction easier to find. Secure the vane housing in its intended
orientation, then mark N, NE, E, SE, S, SW, W and NW around its pivot without
moving the housing. Establish north with a compass away from metal weights,
reinforced concrete and electronics that can affect it; account for local
magnetic declination if headings must be relative to true north. For each
prompt, blow gently **from** the corresponding mark toward the vane, or gently
point the vane toward that mark. Keep the housing and wiring secure and do not
force the shaft. For `--all-positions`, add the intermediate 22.5° marks.
The photo illustrates the setup, not a verified compass alignment.

- `misol-vane setup --supply-channel 1 --eight-positions` is a guided path for
  a new install. It measures the eight primary marks, estimates from all their
  samples how far the published resistor ladder is rotated against them, and
  installs the published table rotated to match. The eight-position mode is
  also the default when neither position option is given. `--all-positions`
  can instead measure every position. If eight-position calibration is
  rejected, enter `all` at the retry prompt to measure the remaining eight
  positions without repeating the first eight. All 16 are then checked;
  conflicting readings may still need a retry. Setup asks whether the weather
  vane and ADS1115 are connected, scans the chosen bus,
  displays all detected I²C addresses, and requires the selected address
  to be a detected normal 7-bit address (`0x03`–`0x77`). Addresses outside
  `0x48`–`0x4B` are for ADS1115-compatible register devices, not the ADS1115
  itself; a scan does not identify a device. It then asks the operator to select
  the fitted pull-up from 2.2, 4.7, 10 or 22 kΩ, or a custom value, and the
  A0–A3 channel carrying the supply-sense jumper. It runs the calibration
  with that channel, or the operator can choose `N` to skip supply sensing and
  use the configured `--supply-voltage` (A1 remains the recommended default).
  It installs a JSON table at `~/.config/misol-vane/calibration.json` (or under
  `$XDG_CONFIG_HOME`). Before calibration starts, setup first reads the config
  register without writing config or conversion data (SMBus still sends the
  register-pointer byte). It checks only fields this driver leaves unchanged:
  `(config & 0x011f) == 0x0103`, which accepts the reset value and A0/A1
  config words written by prior reads. This six-bit check is only a sanity
  check, not proof of device identity. Any other value produces a warning and
  requires confirmation; another process may have left the chip in continuous
  conversion mode. Confirming continues normally. It then reads the
  selected vane input and rejects an open or short fault. `misol-vane read`
  automatically uses this file and its saved bus, address and channel
  settings. Use
  `--nominal` for the published table, `--table PATH` for another file, or
  `MISOL_VANE_CALIBRATION` to change the installed path.
- When CLI `read`, `setup` or `calibrate` uses supply sensing, it checks the
  selected channel against 2.9–3.6 V for a configured 3.3 V supply, scaling
  the limits proportionally for other configured supply voltages. Setup checks
  before calibration; calibration checks before prompting, and both check
  every sample. This cannot prove a jumper is fitted: a floating input can
  read within range. Direct library reads do not perform this range check.
- Without supply sensing, an open circuit can be decoded as a direction if the
  real supply differs from the assumed voltage. For example, with the nominal
  table, a 3.23 V open circuit can read as west when 3.3 V is assumed. Connect
  the supply-sense jumper and select its channel to reduce this risk.
- By default, after calibration checks pass, setup asks for confirmation and
  installs without another pass over the directions. This does **not** prove
  that positions were labelled correctly. With `setup --verify`, before
  installing, setup asks the operator to check north, south, east, west,
  north-east, north-west, south-east and south-west and compares each decoded
  heading in software with the requested heading. A fault or mismatch offers
  a retry of that verification position; declining aborts installation. On
  failure, it prints the observed median and range alongside the calibrated
  ratio to help distinguish a positioning mismatch from a wiring fault.
  Each verification uses the median of the configured `--samples` readings.
  Up to `--samples // 4` readings may decode differently (10 of the default
  40, rounded down for other counts), but the median must decode as the
  requested heading and any short or open fault prevents installation.
  Differing readings are reported and can indicate movement or wiring trouble,
  which should be investigated before relying on the table.
  If all selected headings match, the operator must explicitly confirm
  installation. A rejection leaves the existing
  installed calibration untouched and makes setup exit without installing the
  new table. This catches some obvious heading-label mistakes, though it cannot
  detect every human calibration error. In `--all-positions` mode all 16
  readings are verified before confirmation.
- Calibration files include UTC date, I²C bus and address, vane and
  supply-sensing channels, pull-up resistance, samples per position, and the
  numbers of measured and inferred positions, ADC full-scale range and assumed
  supply voltage. `metadata.nominal_electrical_offset_deg` records the
  rotation of the published table in degrees (the estimate in eight-position
  mode, the fitted offset in `--all-positions` mode), not a measured physical
  mounting angle; it is `null` for a poor or ambiguous all-position fit. An
  eight-position table also records `metadata.table_source:
  "published_rotated"` and `metadata.rotation_estimate` (the rotation, its
  standard error and spread, how many marks agreed, `earlier_samples_used`
  from previous runs, and each mark's centre, sample count and agreement).
  `metadata.declination_deg` and `metadata.declination_source` record an
  accepted magnetic declination (east positive; the source is `user` or
  `time zone <name> (World Magnetic Model)`); `read` adds it as the heading
  offset unless `--offset` is given.
  `metadata.live_verification` is `passed` when setup's optional live check
  passed, or `not_performed` when no live check was run.
  `metadata.noise_transient_budget_per_position` records the noise budget for
  one capture. Per-heading `samples_used_by_heading`,
  `samples_recorded_by_heading` and `noise_transient_budgets_by_heading`
  record the actual counts after retries. `read`
  uses saved hardware settings unless the corresponding command-line option is
  supplied. Readers still accept older JSON files without this metadata.
- `misol-vane calibrate --output vane.json` first prints what you need (a
  compass and a way to set each heading), then asks you to point the vane
  into wind from each direction (for example, from the south). After Enter it
  displays a three-second
  countdown, then takes `--samples` readings (default 40) evenly over five
  seconds and stores the median. With at least 20 samples, if the retained
  readings still span more than 0.02 ratio after the transient allowance, it
  automatically captures that position once more before moving on. It combines
  compatible earlier samples as described below. If the two capture medians
  differ by more than `--min-separation`, it asks you to realign and remeasure
  immediately; you can explicitly keep the latest capture or cancel instead.
  Optional setup verification uses the same
  timing for each verification mark. On a supply fault, the partial window is discarded and
  the countdown and position are retried up to twice; a persistent fault
  aborts without replacing the calibration. The initial supply check is not
  retried. Either mode writes all 16 headings:
  - **`--eight-positions` (default):** measures the 8 main marks (N, NE, E, SE,
    S, SW, W, NW) and installs the published table rotated by the offset the
    marks agree on (see *Rotation estimate* below);
  - **`--all-positions`:** measures all 16 marks and records your own values.
    Use it when you prefer every position measured.

  On success it prints the `misol-vane read --table` command to use. It stores
  the median ratio, averaging the two middle samples when the count is even.
- Calibration needs a compass. Blow gently from the requested heading, or
  gently hold the vane pointer facing that heading without moving the housing
  or forcing the mechanism. Each capture reports its median and full sample
  range; large swings can indicate movement or wiring trouble. More samples
  alone do not correct a vane held at the wrong mark.
- If `--output` is a symlink, calibration verifies that the target directory
  is writable before prompting for positions.
- **Rotation estimate (`--eight-positions`, the default).** The vane's resistor
  ladder is the published one (Argent 80422, SparkFun SEN-15901, Fine Offset),
  so setup only needs the rotation of that table against your marks. Every
  sample at a mark is matched to the nearest published ratio for your pull-up,
  but only if it is within 0.008 (half the published closest gap of 0.0161);
  a sample farther away is ignored. A match implies a rotation: the published
  position's heading minus the mark's heading. A mark's centre is the circular
  mean of the implied rotations in the densest 45° window (at least half its
  samples must match). Because a mark placed between two positions makes the
  vane hop between them, the samples, not the median, carry the information.
  If at least 6 of the 8 marks have centres within 22.5° of each other, setup
  installs the published table rotated by their circular mean, rounded to
  0.5°. Setup prints, per mark, the samples matched, its centre and whether it
  agrees, then the rotation, its standard error and spread, and the marks not
  used. A spread above 15° is warned about but does not block. The saved
  metadata records `table_source: "published_rotated"` and a
  `rotation_estimate`. The reported offset maps a physical heading to the
  published electrical heading; the table already incorporates it, so do not
  apply it again.
  - **Evidence persists across runs.** After a setup run that does not pass,
    the per-mark counts of implied rotations are saved as
    `setup-evidence.json` beside `--output` (keyed on bus, address, channel,
    supply channel and pull-up; kept up to 7 days; corrupt or mismatched files
    are ignored). The next `setup` run pools them with its own captures. A
    successful install deletes the file. `--fresh` ignores and discards it.
    Captures are weighted equally, so an earlier bad capture needs two good
    ones to outvote it; `calibrate` and `--all-positions` keep no evidence.
  - **Declination.** Setup reads the time zone (`TZ`, `/etc/timezone`, or the
    `/etc/localtime` link), looks up the zone's coordinates in the system
    `zone.tab`/`zone1970.tab`, and computes the declination offline from the
    embedded WMM2025 coefficients (valid 2025–2030; outside that range it
    says so). It offers the value; Enter accepts, a number overrides, `N`
    skips. It never uses the network or IP location, and the lookup is
    skipped when `--declination` is given. Declination is not folded into the
    rotation; it is saved separately and applied by `read`.
  - Marks are judged independently, so remeasuring one never changes another's
    result. If fewer than 6 agree, setup names the disagreeing marks; choose
    `suggested` to redo only those.
  - Passing does not prove the marks were placed correctly: a consistent error
    in all marks is absorbed into the rotation, and the estimate cannot tell
    which of two inconsistent runs had them in the right place. Check a known
    mark with `misol-vane read` after setup.
  - Only the table's ratios come from the published values; your supply
    sensing and pull-up value scale them. A wrong pull-up selection, or no
    supply-sense jumper with a supply that differs from `--supply-voltage`, can
    move every ratio beyond 0.008, so nothing matches. Setup then says so and
    suggests checking those or using `--all-positions`.
  - A short or open reading in any captured window always stops setup. Noise
    does not.
  - A vane that is not the published type will not agree on a rotation. When at
    least 4 of the 8 marks match no published position, the retry prompt also
    offers `measured`: the table is built from the 8 measured medians, and each
    in-between position is its two neighbouring switches in parallel,
    `1/ratio = 1/ratio_a + 1/ratio_b − 1`, which holds for any eight-switch
    ring whatever its resistor values. Only separation (default 0.007) and
    short/open faults are checked, and the metadata records
    `table_source: "measured_marks_inferred_between"` with 8 measured and 8
    inferred positions. Check a few headings afterwards. `--all-positions`
    measures every position instead.
- **`--all-positions` results.** It prints a table with all 16 headings, the
  published ratio, the calibrated ratio and the deviation, and tries to match
  the nominal electrical pattern at 22.5° steps. The reported offset maps
  measured headings to nominal electrical headings, not necessarily a physical
  mounting angle. The calibrated table already incorporates the measured
  headings: do not apply that offset again. A poor or ambiguous fit is reported
  as uncertain and the comparison uses the unrotated reference instead. A fit is
  not proof of correct direction labels or of manufacturer values.
- `calibrate --samples` below 2 is rejected, because one reading has no spread
  and would pass the noise and fault-margin checks below whatever the real
  noise. Guided `setup` requires at least 3 readings, including when optional
  verification is enabled. Two is only the
  low-level calibration minimum: **40 is the recommended setting**, not merely
  a convenient default.
  `--min-separation` must be
  a finite number greater than 0, since 0 or less would switch that check off.
- In `--all-positions` mode, before it writes the file, it checks that the
  table can be used:
  - headings are unique and ratios lie strictly between 0 and 1;
  - **minimum separation:** neighbouring positions, in ratio order, must be at
    least `--min-separation` apart (default 0.007). That is 23 mV at 3.3 V,
    about 185 counts on ±4.096 V, and 44 % of the nominal closest gap (ENE/E,
    0.0161). A smaller gap means the vane differs markedly from the nominal
    table, or two marks were recorded at the same position;
  - **noise margin:** after excluding up to 37.5% of each position's samples
    furthest from its median (15 of 40, nine of 24, none below 20), retained
    samples may not stray more than a quarter of the gap towards a neighbour.
    All samples still contribute to the median. Exceeding the margin is
    reported even when the transient budget allows calibration to continue;
  - **fault margins:** the short and open thresholds are derived from the
    calibrated table (half the lowest ratio; half way from the highest ratio
    to 1). The lowest-ratio position's retained smallest sample and the highest-ratio
    position's retained largest sample may each move at most half way from
    their median towards that threshold. Every sample, including those
    excluded from the noise bounds, is checked for short or open faults;
    any such fault prevents installation.

  If a check fails, the command reports the problem and offers suggested
  positions to remeasure. Choose `suggested`, enter individual compass points
  or degrees separated by commas (for example `NE` or `N,NE`), or press Enter
  to cancel. In eight-position mode the suggestions are the marks that
  disagreed with the estimate; in `--all-positions` mode a close pair does not
  identify which member is wrong, so remeasure either or both. Each retry
  retains its complete new capture and combines it with earlier samples for
  that heading within one quarter of `--min-separation`, capped at 0.00175
  ratio, of the new capture's median. The command reports excluded conflicting
  samples, which still count in short/open fault checks. A fault from
  any captured window prevents installation. Because fault thresholds depend on
  the provisional table, an incorrectly recorded extreme position can make a
  valid earlier reading look faulty; check the indicated position and wiring
  and retry it in the same session. A genuine past fault may still require
  restarting after the wiring is repaired. All captures remain in memory until
  the process exits, and retries can be repeated.
- **The checks can't catch a mislabelled position.** If you point the vane at
  E when the prompt asks for NE, or the other way round, the table can still
  pass every check, and headings will then be wrong. The checks
  look only at the ratios, not at which mark they belong to. Mark the
  housing clearly, work round in order, and afterwards turn the vane to a few
  known marks and confirm that `misol-vane read --table vane.json` prints
  the expected headings.
- Calibrate with the housing fixed in its installed orientation, using a
  compass to find each heading. Measuring all 16 positions works without
  assuming a particular mounting direction. The eight-mark mode additionally
  relies on the vane having the published resistor ladder.
  The resulting table accounts for that orientation; if the housing is
  rotated afterwards, recalibrate or correct the measured rotation with
  `--offset`.
- Readings outside the table are reported as faults: `open` above the midpoint
  between the highest ratio and 1 (for example a broken cable or switch), and
  `short` below half the lowest ratio (for example a pinched cable).

## Hardware validation

On 16 December 2026, a Raspberry Pi 3 Model B polled A0 with the MISOL vane
connected, using the DFR0553 at `0x48` on I²C bus 1. Direct single-ended A0
reads at ±4.096 V full scale gave:

| Test | Samples | Result |
| --- | ---: | --- |
| Stationary, position 1 | 10, 1 s apart | 3.0700–3.0738 V; 3.8 mV peak-to-peak |
| Stationary, position 2 | 20, 0.2 s apart | 2.96175–2.96275 V; 1.0 mV peak-to-peak |
| Manual rotation, two polls | 131 total (30 at 2 s; 101 over 20 s) | 0.42075–3.172625 V |

The stationary spreads are potential noise contributions at two positions,
not a bound for all headings. The larger spread is 7.2 % of the 53 mV minimum
nominal gap, below the 13.3 mV quarter-gap calibration margin. The rotation
polls show the ADC signal changes across a wide range, but were not tagged to
known headings; the 20-second turn also did not return to its starting voltage.
They do not validate the compass map. No poll was checked against a multimeter.
The recorded evidence does not establish that the installed Python package
was run on the Pi.

On 19 December 2026, a Raspberry Pi 3B+ at address `0x48` was tested with the
installed v0.1.0 console package in a non-login SSH session. `/dev/i2c-1` was
present and the `astro` account was in group `i2c`. Both the system
`/usr/sbin/i2cdetect -y 1` and the package's `scan_i2c_addresses(1)` reported
only `0x48`. The installed `misol-vane table` command ran successfully, and
`misol-vane read --address 0x48 --count 20 --interval 0.05 --json` completed
with no faults. All 20 readings decoded to nominal NNE (22.5°), with measured
A0 voltages from 1.91563 to 1.91800 V (ratio 0.58049–0.58121) while the
non-supply-sense command assumed 3.3 V.

This establishes the pinned package install, console entry point, real
I²C/DFR0553 register path, and repeated live conversion path on the Pi. It does
**not** establish that the vane was physically oriented at NNE, all 16 heading
labels are correct, `--supply-channel` works, or the guided calibration can
complete end to end.

The streamlined v0.1.0 Linux installer was rerun later the same day as a
normal, non-root `astro` user without `--setup`. It completed with exit 0,
preserved the existing I²C-group membership, updated the pinned checkout,
rebuilt and reinstalled v0.1.0, and left an executable
`~/.local/bin/misol-vane` link. A post-install five-sample JSON read again
completed with no faults at 1.91563–1.91600 V. This validates the installer and
post-install CLI path; it still does not validate the interactive guided setup.

An immediate second run of the tagged installer with `--setup` skipped apt,
Git fetch and pip work and entered the custom installer prompt. The test
answered `n` to the first question, so setup exited intentionally before any
hardware calibration. This validates the installed-state fast path and prompt
launch, but not the rest of guided setup.

The code and the simulated tests can't settle three things; only physical
testing can:

- whether **your MISOL vane** has the assumed resistance values;
- whether **your DFR0553 board revision** matches the V1.0 schematic (VDD
  net, 300 Ω input resistors, no extra loads);
- whether **real ADC readings** agree with the calculated divider voltages
  closely enough at all 16 positions.

The test suite runs against a simulated I²C bus and simulated voltages. It
shows that the driver sends the register sequence the TI datasheet describes,
and that the decoding maths is right. It cannot show how the real DFR0553, its
300 Ω input resistors, or a real vane behave. To validate a build:

1. **Board and driver.** Compare the board with the schematic: the regulator,
   R5–R8 marked 300 Ω (code `301` or `3000`), and any LED. Measure its supply
   current at idle (see [Power consumption](#power-consumption)). Then tie A0 to
   GND, then to the `+` pin, then to the middle of two equal resistors (for
   example 4.7 kΩ + 4.7 kΩ) across `+`/GND. Compare
   `misol-vane read --json --count 5` with a multimeter on the A0 signal pin.
   Expect 0, VDD and VDD/2 within a few millivolts.
2. **Divider without the vane.** Replace the vane with known resistors near
   table values (for example 1 kΩ, 3.9 kΩ, 33 kΩ, 120 kΩ). Each should decode to
   its heading, with a ratio within 1 % of `R / (R + 4.7 kΩ)` measured with the
   meter's actual resistor values.
3. **The vane.** Unplugged, measure the vane pair at all 16 positions and
   compare with the table. This is what would confirm or refute the MISOL
   assumption.
4. **Installed.** Run `misol-vane calibrate --output vane.json` and keep the summary line with the
   closest-pair gap. Record the results (board revision, supply, measured
   values) in an issue so the docs can cite a measurement.

The installed-package I²C and 20-sample A0 read paths have now been validated
on a real Pi 3B+ (see above). The highest-priority remaining validation is a
full end-to-end guided `misol-vane setup`, followed by plain
`misol-vane read --json --count 20` to verify that the installed file's
hardware settings are used. The bench sweep also needs a return-to-start
reading, and the SE sweep anomaly (14.08 kΩ where 16 kΩ was expected) should
be repeated and recorded. Guided setup remains unvalidated on the Pi.

## Evidence status

| Claim | Basis | Status |
| --- | --- | --- |
| Resistance table for Argent 80422 / SparkFun SEN-15901 | Datasheets; `test_nominal_table_matches_argent_published_voltages` | Published |
| MISOL WH-SP-WD uses the same resistances | [Bench resistance sweep](#bench-resistance-sweep) | Best clockwise sweep: 7 of 8 readings within 0.7 % of expected values with a 90° offset; heading map provisional |
| A real SparkFun vane resembles the table's voltage pattern | Third-party DFR0553 calibration (rrochati); `test_third_party_field_data_fits_the_nominal_table` | **Resemblance only, not a 16-position validation:** 14 of 16 within 40 mV, wider than the 30 mV closest gap; 4 levels missing; orientation inferred; not MISOL |
| DFR0553 responds at `0x48` and returns live A0 conversions | I²C scan and [10-sample A0 poll](#hardware-validation) on a Raspberry Pi 3 Model B | Confirmed on bus 1; voltage accuracy and heading decoding not verified |
| Pinned v0.1.0 package and console entry point read a real DFR0553 | 19 Dec 2026 Pi 3B+: system and package scans at `0x48`; 20 installed-CLI A0 JSON reads | **Installed-package path confirmed:** 1.91563–1.91800 V, no faults, all decoded to nominal NNE; physical orientation and compass map not checked |
| v0.1.0 Linux installer completes on Pi 3B+ | 19 Dec 2026 rerun as normal `astro` user; pinned checkout update, wheel install and entry-point check; five post-install reads | **Installer path confirmed:** exit 0, executable command installed, five fault-free reads; `--setup` not exercised |
| v0.1.0 installed-state `--setup` fast path launches on Pi 3B+ | 19 Dec 2026 immediate second installer invocation; answered `n` at first setup question | **Prompt launch confirmed:** no apt/fetch/pip work before prompt; remaining calibration flow not exercised |
| ADS1115 VDD = port `+` pin; 300 Ω series resistors | DFR0553 schematic V1.0 | Published, board not inspected |
| Inputs stay within VDD + 0.3 V as wired | Schematic + TI datasheet; `test_claims.py` | Calculated |
| Input loading error about 0.1 % | Simple resistor model of typical TI impedances; ignores the switched-capacitor input stage; `test_claims.py` | Rough estimate, not measured |
| Closest gap 53 mV / 424 counts; 1.35 % tolerance (4.7 kΩ) | `test_claims.py` | Calculated |
| Divider current, ADC conversion current | TI datasheets + schematic; `test_claims.py` | Calculated, not measured |
| Board standby ≈ 12.5 µA | TI typical figures + V1.0 schematic | **Theoretical estimate only** |
| Board operating current 2–3 mA | [DFRobot product page](https://www.dfrobot.com/product-1730.html) | Published; conditions not stated, not reconciled with the estimate |
| Driver register protocol | TI datasheet; `tests/test_ads1115.py` (simulated bus) | Tested in simulation only |
| Calibration median, separation, noise and fault-margin checks | `tests/test_vane.py` | Tested |
| Calibration detects a mislabelled position | — | **Not possible with ratio checks; verify headings by hand** |
| Python package on Python 3.11 / 3.13 | CI (x86-64 runners); [installed-package Pi run](#hardware-validation) | Versions tested in CI; v0.1.0 installed-package reads tested on a Pi, guided setup unverified |
| Anemometer on RJ11 pins 2 and 3 | Argent datasheet (full kit's shared cable) | Published; not applicable to a standalone vane cable |
| Standalone MISOL vane's RJ11 pinout | [Bench resistance sweep](#bench-resistance-sweep) | **Measured on one unit:** black–green varies with rotation; the other five pairs showed no continuity |
| 100 nF capacitor helps on long cables | — | Untested; cutoff about 330 Hz, so it does not filter 50/60 Hz |

## Why the Python driver is not imported directly

The package requires Python 3.11 or newer and installs the pure-Python `smbus2`
dependency on Linux. CI runs on x86-64; an installed package has also been
tested for I²C detection and live reads on a Pi 3B+ (see above).

The driver's default 0.5-second polling timeout includes the initial conversion
wait. A ready status must be read **before** the deadline; a status read that
is checked at or after it raises `ADS1115TimeoutError`, even if it reports ready.
The clock is checked after the I²C read returns; this does not prove when the
conversion finished. The timeout cannot interrupt a blocked I²C operation and
does not bound the subsequent conversion-register read. It must include at least
one conversion period (`1 / data_rate`) plus a 5 ms margin for sleep overshoot
and I²C status reads.

[DFRobot/DFRobot_ADS1115 at `6d3df78d29693bf9e245a223afe0443406bd2980`](https://github.com/DFRobot/DFRobot_ADS1115/tree/6d3df78d29693bf9e245a223afe0443406bd2980)
is the pinned upstream reference. This repo reimplements the driver
(`misol_vane/ads1115.py`), because the upstream `python/raspberrypi` module
(`DFRobot_ADS1115.py`; line numbers refer to that commit):

- opens `smbus.SMBus(1)` when imported (line 16), so importing it fails on a PC
  or in CI, and bus 1 is hard-coded;
- keeps gain, coefficient and address in module globals (lines 106–108), so two
  boards (0x48 and 0x49) can't be used at once;
- sets continuous mode while also requesting a single-shot conversion
  (lines 175–197), then sleeps a fixed 100 ms per read (line 236) instead of
  polling the conversion-ready bit;
- converts negative readings by subtracting 65535 instead of 65536 (line 214);
- returns truncated whole millivolts (line 215). That's enough for the vane, but
  it hides the 16-bit resolution.

The replacement uses the same registers and gain table, with:

- an injectable bus, so it can be tested without hardware;
- per-instance state;
- single-shot conversions that poll the OS bit, with a timeout;
- floating-point volts.
