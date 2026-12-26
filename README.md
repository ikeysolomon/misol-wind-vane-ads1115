# Analogue wind vane driver for Raspberry Pi

[![CI](https://github.com/ikeysolomon/misol-wind-vane-ads1115/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ikeysolomon/misol-wind-vane-ads1115/actions/workflows/ci.yml)

Read an analogue wind vane with an ADS1115 ADC. The reference build uses a
standalone **MISOL MS-WH-SP-WD** vane and a **DFRobot Gravity DFR0553** board.

**Calibrate the vane before relying on its wind-direction data.** Calibration
aligns its resistance readings with compass directions and compensates for its
installed rotation. Without it, headings can be consistently offset—or
unreliable if the vane's resistor ladder differs—corrupting logged data and
downstream analysis.

New install? Start with the [Raspberry Pi quick start](#raspberry-pi-quick-start).
If the hardware is already set up, go straight to
[using the vane](#using-the-vane).

## Raspberry Pi quick start

1. Download and review the installer for the current **v0.2.11** release:

   ```sh
   curl -fsSLo /tmp/misol-vane-install.sh \
     https://raw.githubusercontent.com/ikeysolomon/misol-wind-vane-ads1115/v0.2.11/scripts/install-linux.sh
   cat /tmp/misol-vane-install.sh
   ```

2. Install as your normal user, not with `sudo`:

   ```sh
   bash /tmp/misol-vane-install.sh
   export PATH="$HOME/.local/bin:$PATH"
   ```

   The installer enables I²C and installs system prerequisites and the driver.
   If prompted, log out and back in for I²C group membership; reboot if
   `/dev/i2c-1` is unavailable. Add the `export` line to `~/.profile` for
   future shells.

3. Wire the hardware as described in
   [Hardware setup](#hardware-setup), then fix the vane in its installed
   orientation and start guided setup:

   ```sh
   misol-vane setup --bus 1
   ```

   Follow the prompts to select the ADC, pull-up and supply channel, then
   complete the eight-point calibration. The
   [calibration process](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/calibration-process.md) explains the physical
   marking procedure, prompts and verification. For the optional live check,
   add `--verify` to the setup command.

4. Confirm the readings:

   ```sh
   misol-vane read --count 20
   ```

   Turn the vane to several known directions and check the displayed compass
   points. Calibration cannot catch every mislabelled position; see
   [Calibration and verification](#calibration-and-verification).

Setup saves the calibration and hardware settings for subsequent reads. For
installation options, manual setup, offsets and other commands, see the
[installation and command reference](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#installation-and-command-reference).

## Contents

- [Raspberry Pi quick start](#raspberry-pi-quick-start)
- [Hardware setup](#hardware-setup)
  - [What you need](#what-you-need)
  - [Wiring](#wiring)
  - [Bill of materials](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/BOM.md)
  - [Wiring diagrams](https://github.com/ikeysolomon/misol-wind-vane-ads1115/tree/main/docs/wiring/)
- [Calibration and verification](#calibration-and-verification)
  - [Calibration process](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/calibration-process.md)
  - [Example calibration file](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/examples/calibration.example.json)
  - [Validation history and evidence](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/validation-history.md)
- [Using the vane](#using-the-vane)
  - [Continuous readings](#continuous-readings)
  - [Single and counted readings](#single-and-counted-readings)
  - [Diagnostics and reporting](#diagnostics-and-reporting)
- [Python API](#python-api)
- [Hardware reference](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md)
  - [Troubleshooting](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#troubleshooting)
  - [Installation and command reference](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#installation-and-command-reference)
  - [Finding the vane pair](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#finding-the-vane-pair)
  - [DFR0553 board](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#the-dfr0553-board)
  - [Divider and input limits](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#divider-and-input-limits)
  - [Address and cascading](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#address-and-cascading)
  - [Calibration and mounting](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#calibration-and-mounting)
  - [Bench resistance measurements](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#bench-resistance-sweep)
  - [Power consumption](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#power-consumption)
- [Development and contributing](#development-and-contributing)
- [Changelog](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/CHANGELOG.md)
- [Upstream driver reference](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/vendor/README.md)
- [Licence](#licence)

## Hardware setup

### What you need

- Raspberry Pi running Raspberry Pi OS or Debian with Python 3.11 or newer.
- Standalone vane with its own RJ11 cable, and an ADS1115 board. Other vanes
  and boards need electrical verification and calibration.
- The reference build uses the ADS1115 on a DFRobot Gravity DFR0553 board.
  Its address switch selects `0x48` (default) or `0x49`. The ADS1115 chip
  supports addresses `0x48`–`0x4B`; other addresses work only with
  ADS1115-compatible register devices. See the
  [address and compatibility notes](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#address-and-cascading).
- A **4.7 kΩ resistor**, connecting leads, an A1 jumper and a multimeter.
- A compass and a fan or hair dryer on cold for calibration.

See the [bill of materials](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/BOM.md) for connectors and tools.

### Wiring

**Disconnect power first.** Find the vane's two wires with a multimeter; do
not assume its RJ11 pinout or wire colours. See
[finding the vane pair](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#finding-the-vane-pair).

1. Connect the DFR0553 I²C VCC, SDA, SCL and GND to the Pi's 3V3 (pin 1),
   SDA (pin 3), SCL (pin 5) and GND (pin 6), respectively.
2. Connect the 4.7 kΩ resistor between A0 `+` and A0 signal. Connect the vane
   between A0 signal and A0 GND.
3. Jumper A1 signal to A1 `+` for supply sensing. If omitted, select no supply
   sensing during setup and configure the assumed supply voltage.

**Never connect the pull-up to the Pi's 5 V pins.** Match pins by their labels,
not cable colours. **Register compatibility does not make boards electrically
interchangeable:** check another board's supply, pull-ups, series resistors and
input loading before wiring it
([board compatibility](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#the-dfr0553-board)).
Setup must use the fitted pull-up value; recalibrate if it changes.

![Raspberry Pi wiring](https://raw.githubusercontent.com/ikeysolomon/misol-wind-vane-ads1115/main/docs/wiring/raspberry-pi-wiring.svg)

## Calibration and verification

**What calibration does and why it matters:** For a vane matching the
published resistor ladder, calibration measures eight compass directions,
estimates the rotational offset and rotates the published table to match the
vane's installed orientation. This lets the vane report the correct compass
direction regardless of its mounting rotation, without fitting a new resistance
curve. If calibration is skipped, the reported directions may be consistently
offset from true compass directions, affecting logged data, displays and
downstream analysis.

If the vane uses a different resistor ladder, setup can instead build a table
from eight measured directions. Skipping this step risks incorrect or
unreliable readings because the published resistance values may not match the
vane. Calibration is strongly recommended before relying on wind-direction
data.

Follow the [illustrated calibration process](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/calibration-process.md) for
the physical marking procedure, guided setup and verification. After setup,
turn the vane to several known directions and confirm that the reported
compass points agree. Calibration does not independently prove heading
accuracy, so check the result against a known reference before relying on it.

> **Hardware evidence status:** guided setup has been run end to end four
> times on a Raspberry Pi 3B+ with the reference MISOL vane and DFR0553 board
> (22 December 2026, up to v0.2.8). Each run detected the ADC, measured the
> eight compass marks, found a rotation of the published resistor table (8 of
> 8 marks agreed on the latest, after redoing one mark with the expected
> readings shown), offered the Pi's local magnetic declination (+11.1° for
> Brisbane), installed the calibration, and `misol-vane read` then gave steady
> headings. The unmoved-vane check has fired on real runs and corrected a bad
> capture.
>
> The v0.2.8 run completed successfully with all eight marks agreeing.
> Its unmoved-vane guard checks each capture against the other recorded
> positions and prompts for a redo when two positions produce the same reading.
> The previously reported rotation spread came from runs on earlier versions,
> before this guard was in place. Heading accuracy has not yet been checked
> against an independent reference. See
> [detailed validation history](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/validation-history.md#evidence-status).

## Using the vane

The saved calibration and hardware settings are used automatically. If no
calibration is found, the command warns that it is using the uncalibrated
nominal table.

### Continuous readings

Read continuously, approximately once a second:

```sh
misol-vane read --interval 1
```

Press Ctrl+C to stop.

### Single and counted readings

For one reading:

```sh
misol-vane read --count 1
```

For a fixed number of readings, set `--count` to the number you need.

### Diagnostics and reporting

Run `misol-vane diagnose` and include its output when reporting a problem. It
collects the versions, I²C addresses, ADC configuration, per-channel voltages
and raw counts, measured supply range and calibration details in one place.
For symptoms, causes and fixes, see
[troubleshooting](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#troubleshooting) and
[reporting a hardware issue](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#installation-and-command-reference).

## Python API

### Application integration

Applications can use `load_vane()` to open the ADC and load the installed
calibration using the same configuration as `misol-vane read`. With the
default settings, it reads the calibration file written by `misol-vane setup`
(`~/.config/misol-vane/calibration.json`). Both commands honour
`XDG_CONFIG_HOME` and `MISOL_VANE_CALIBRATION`, so run them as the same user
with the same environment if they need to share a calibration file.

```python
from misol_vane.integration import load_vane

vane, adc = load_vane()
try:
    print(vane.read())
finally:
    adc.close()
```

The returned vane is ready to read. Close the ADC in a `finally` block so the
I²C resources are released even if a read fails. Hardware settings saved by
setup are loaded automatically; pass arguments to `load_vane()` only when you
need to supply defaults or select a different calibration file with
`table_path`.

`load_vane()` also accepts `bus`, `full_scale`, `supply_voltage` and `pullup`
(ohms). Saved settings replace the first three. `pullup` only affects the
built-in nominal table, because a saved table already reflects the resistor.

Use `calibration_is_nominal()` to warn users who have not calibrated. It returns
`True` when the nominal reference table is in use, including when no calibration
file is installed. Pass the same `table_path` you give `load_vane()`, if any.

```python
from misol_vane.integration import calibration_is_nominal

if calibration_is_nominal():
    print("Vane is uncalibrated; run misol-vane setup")
```

### Low-level API

```python
from pathlib import Path
from misol_vane import ADS1115, DirectionTable, WindVane

table = DirectionTable.from_json(Path("vane.json").read_text())  # or the setup output path
with ADS1115(bus=1, address=0x48) as adc:
    vane = WindVane(adc, supply_channel=1, table=table)
    print(vane.read())
    print(vane.read_average_with_counts(samples=8))
```

Omit `supply_channel` without the A1 jumper, or omit `table` to use the
nominal (uncalibrated) table.

Channels are integers 0–3. The supply channel must differ from the vane
channel, including with a custom ADC. Faults are excluded from averages;
ADC errors raise an exception.

## Documentation

- [Calibration process](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/calibration-process.md) — illustrated physical
  marking, guided setup and verification, with an
  [example calibration file](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/examples/calibration.example.json).
- [Troubleshooting](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md#troubleshooting) — symptoms, causes and fixes.
- [Hardware notes](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/hardware.md) — electrical calculations, calibration,
  compatibility and evidence.
- [Validation history](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/docs/validation-history.md) — dated test results,
  hardware evidence and outstanding checks.
- [Bill of materials](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/BOM.md) — parts and tools.
- [Wiring diagrams](https://github.com/ikeysolomon/misol-wind-vane-ads1115/tree/main/docs/wiring/) — schematics and expected voltages.
- [Changelog](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/CHANGELOG.md) and [upstream driver reference](https://github.com/ikeysolomon/misol-wind-vane-ads1115/blob/main/vendor/README.md).

## Development and contributing

```sh
pip install -e .[test]
python -m pytest
python -m ruff check misol_vane tests tools
python tools/make_diagrams.py  # after changing the vane table or diagram code
```

CI tests Python 3.11, 3.12, 3.13 and 3.14 on x86-64. Simulated tests do not establish
physical heading accuracy. CI also builds and inspects the wheel and source
distribution, then smoke-tests the installed wheel. The version tests check
the release references in this README, the installer and the changelog
against the package version.

The installed-package version check is skipped when package metadata is
unavailable. The console-script test runs when
`MISOL_VANE_TEST_CONSOLE_SCRIPT` points to an installed `misol-vane` command;
CI points it at the wheel install.

For bugs, ideas or hardware measurements, [open an issue](https://github.com/ikeysolomon/misol-wind-vane-ads1115/issues)
or submit a pull request. Include reproduction steps or your vane model,
wiring and measurements as appropriate.

## Licence

MIT. The linked DFRobot source is © DFRobot, also under the MIT licence.
