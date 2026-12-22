# Validation history

This page records what has been tested, the evidence behind each claim, and what remains unverified. It distinguishes automated tests and calculations from measurements on physical hardware. For wiring, electrical design and operating instructions, see [Hardware notes](hardware.md). The physical resistance measurements remain in [Bench resistance sweep](hardware.md#bench-resistance-sweep).

## Hardware validation

### Earlier read-path and installer tests (16 to 19 December 2026)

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
labels are correct, or `--supply-channel` works. These early tests covered the
read path and installer only; end-to-end guided setup was demonstrated
separately on 22 December (below).

The streamlined v0.1.0 Linux installer was rerun later the same day as a
normal, non-root `astro` user without `--setup`. It completed with exit 0,
preserved the existing I²C-group membership, updated the pinned checkout,
rebuilt and reinstalled v0.1.0, and left an executable
`~/.local/bin/misol-vane` link. A post-install five-sample JSON read again
completed with no faults at 1.91563–1.91600 V. This validates the installer and
post-install CLI path.

An immediate second run of the tagged installer with `--setup` skipped apt,
Git fetch and pip work and entered the custom installer prompt. The test
answered `n` to the first question, so setup exited intentionally before any
hardware calibration. This validates the installed-state fast path and prompt
launch.

### End-to-end guided setup (22 December 2026)

Guided `misol-vane setup --bus 1` was run to completion four times on a
Raspberry Pi 3B+ with the reference MISOL vane and DFR0553 at `0x48`, A1 supply
sensing, the default 4.7 kΩ pull-up and a Brisbane time zone (declination
+11.1°, accepted each time); one further run (v0.2.7) was left unfinished. Each
completed run was followed by `misol-vane read`, which used the saved file and
declination and printed steady headings.

| Run | Version | Rotation (std. error) | Marks agreeing | What happened |
| --- | --- | ---: | --- | --- |
| 1 | v0.2.x | 279.5° (4.2°) | 7 of 8 | NE disagreed: its capture (0.8748) equalled E's (0.8749) and its redo (0.7723) equalled NW's, so the vane was not moved. Installed on 7 of 8. |
| 2 | v0.2.3 | 290° (5.2°) | 6, then 8 of 8 after redoing N and SE | The saved file is the [example calibration](examples/calibration.example.json). |
| 3 | v0.2.6 | 305.5° (3.6°, spread 10.3°) | 8 of 8 first pass, high confidence | The unmoved-vane guard fired four times (below). Installed. |
| 4 | v0.2.7 | 304.5° (3.9°, spread 9.4°) | 6 of 8, unchanged after two redos | SW and NW disagreed and stayed so: SW read 0.3187, 0.3188, 0.3188 and NW read 0.7723, 0.8749, 0.8748, each time from the same wrong position, so the extra samples could not change the vote. The NW redo equalled NE's reading (0.8747), which the guard missed because it compared only with the previous mark. The log ends at the third redo prompt. Fixed in v0.2.8. |
| 5 | v0.2.8 | 289° (4.1°, spread 11.6°) | 7 of 8, then 8 of 8 after five NE captures, high confidence | Setup combined 480 samples from the unfinished v0.2.7 run. NE disagreed (0.8749 vs the expected 0.9325 or 0.8232); the prompt printed those expected values. Its redo read 0.7725, equal to NW, and the check fired: answering `redo` discarded and redid NW (0.7496). NE then read 0.7498 (kept), 0.8749 twice, and finally 0.9316 (sample range 0.8218–0.9332, the expected pair), which brought agreement to 8 of 8. Installed. |

What runs 3 to 5 show:

- **The unmoved-vane check works on hardware.** In run 3 it caught E equal to NE
  (0.8749 vs 0.8747) and W equal to SW (0.4545 vs 0.4546). It also fired twice
  at SW, where the vane read 0.3188 both times: the S capture before it (0.3185,
  sample range 0.1276–0.3192) spans two positions and was probably taken while
  the vane was still moving, so it blamed the wrong mark. Setup now accepts
  `redo` at that prompt to discard and redo the earlier mark, and in run 5 that
  corrected NW.
- **Expected readings and pooled evidence worked in run 5.** The prompt's
  expected values matched what NE finally read, and evidence from the unfinished
  run was combined automatically. Four wrong-position redos in a row still did
  not change the vote; the vane had to be placed where the expected values said.
- **The v0.2.8 calibration completed successfully.** All eight marks
  agreed after redoing NE. The updated unmoved-vane guard compares each new
  capture with the other recorded positions, so two compass positions cannot
  silently be accepted with the same reading. The previously reported rotation
  spread came from earlier versions, before this guard was in place.
- **Accuracy is not confirmed.** The vane has 16 fixed positions, so each
  reading is only good to about ±11°, and the marks were set by compass with no
  independent reference. The bench sweep also still needs a return-to-start
  reading, and the SE sweep anomaly (14.08 kΩ where 16 kΩ was expected) should
  be repeated and recorded.

### What still needs physical testing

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
   current at idle (see [Power consumption](hardware.md#power-consumption)). Then tie A0 to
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

## Evidence status

| Claim | Basis | Status |
| --- | --- | --- |
| Resistance table for Argent 80422 / SparkFun SEN-15901 | Datasheets; `test_nominal_table_matches_argent_published_voltages` | Published |
| MISOL WH-SP-WD uses the same resistances | [bench resistance sweep](hardware.md#bench-resistance-sweep) | Best clockwise sweep: 7 of 8 readings within 0.7 % of expected values with a 90° offset; heading map provisional |
| A real SparkFun vane resembles the table's voltage pattern | Third-party DFR0553 calibration (rrochati); `test_third_party_field_data_fits_the_nominal_table` | **Resemblance only, not a 16-position validation:** 14 of 16 within 40 mV, wider than the 30 mV closest gap; 4 levels missing; orientation inferred; not MISOL |
| DFR0553 responds at `0x48` and returns live A0 conversions | I²C scan and [10-sample A0 poll](#earlier-read-path-and-installer-tests-16-to-19-december-2026) on a Raspberry Pi 3 Model B | Confirmed on bus 1; voltage accuracy and heading decoding not verified |
| Pinned v0.1.0 package and console entry point read a real DFR0553 | 19 Dec 2026 Pi 3B+: system and package scans at `0x48`; 20 installed-CLI A0 JSON reads | **Installed-package path confirmed:** 1.91563–1.91800 V, no faults, all decoded to nominal NNE; physical orientation and compass map not checked |
| v0.1.0 Linux installer completes on Pi 3B+ | 19 Dec 2026 rerun as normal `astro` user; pinned checkout update, wheel install and entry-point check; five post-install reads | **Installer path confirmed:** exit 0, executable command installed, five fault-free reads; `--setup` not exercised in that run (see the 22 Dec end-to-end row) |
| v0.1.0 installed-state `--setup` fast path launches on Pi 3B+ | 19 Dec 2026 immediate second installer invocation; answered `n` at first setup question | **Prompt launch confirmed:** no apt/fetch/pip work before prompt; calibration flow exercised in the later end-to-end run |
| Guided `setup` completes end to end on Pi 3B+ | Four completed 22 Dec 2026 operator logs (v0.2.x, v0.2.3, v0.2.6, v0.2.8) plus one unfinished (v0.2.7); declination +11.1°; install, then installed-CLI reads | **End-to-end path demonstrated four times.** The v0.2.8 run completed with 8 of 8 marks agreeing after redoing NE; expected readings, the updated unmoved-vane guard and pooled evidence were exercised. Earlier rotation results predate that guard. Heading accuracy against an independent reference has not been checked |
| ADS1115 VDD = port `+` pin; 300 Ω series resistors | DFR0553 schematic V1.0 | Published, board not inspected |
| Inputs stay within VDD + 0.3 V as wired | Schematic + TI datasheet; `test_claims.py` | Calculated |
| Input loading error about 0.1 % | Simple resistor model of typical TI impedances; ignores the switched-capacitor input stage; `test_claims.py` | Rough estimate, not measured |
| Closest gap 53 mV / 424 counts; 1.35 % tolerance (4.7 kΩ) | `test_claims.py` | Calculated |
| Divider current, ADC conversion current | TI datasheets + schematic; `test_claims.py` | Calculated, not measured |
| Board standby ≈ 12.5 µA | TI typical figures + V1.0 schematic | **Theoretical estimate only** |
| Board operating current 2–3 mA | [DFRobot product page](https://www.dfrobot.com/product-1730.html) | Published; conditions not stated, not reconciled with the estimate |
| Driver register protocol | TI datasheet; `tests/test_ads1115.py` (simulated bus) | Tested in simulation only |
| Calibration rotation estimate, redo of poor marks, separation and fault checks | `tests/test_vane.py`, `tests/test_rotation_estimate.py`, `tests/test_evidence.py`; [end-to-end run](#end-to-end-guided-setup-22-december-2026) | Tested; run once on a Pi |
| Calibration detects a mislabelled position | — | **Not possible with ratio checks; verify headings by hand** |
| Python package on Python 3.11 / 3.13 | CI (x86-64 runners); [installed-package Pi run](#earlier-read-path-and-installer-tests-16-to-19-december-2026) | Versions tested in CI; v0.1.0 installed-package reads and v0.2 guided setup tested on a Pi 3B+ |
| Anemometer on RJ11 pins 2 and 3 | Argent datasheet (full kit's shared cable) | Published; not applicable to a standalone vane cable |
| Standalone MISOL vane's RJ11 pinout | [bench resistance sweep](hardware.md#bench-resistance-sweep) | **Measured on one unit:** black–green varies with rotation; the other five pairs showed no continuity |
| 100 nF capacitor helps on long cables | — | Untested; cutoff about 330 Hz, so it does not filter 50/60 Hz |
