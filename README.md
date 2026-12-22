# Analogue wind vane driver for Raspberry Pi

[![CI](https://github.com/ikeysolomon/misol-wind-vane-ads1115/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ikeysolomon/misol-wind-vane-ads1115/actions/workflows/ci.yml)

Read an analogue wind vane with an ADS1115 ADC. The reference build uses a
standalone **MISOL MS-WH-SP-WD** vane and a **DFRobot Gravity DFR0553** board.
The DFR0553 address switch selects **`0x48` (default) or `0x49`**.

The ADS1115 chip itself uses `0x48`–`0x4B`. Other addresses work only with
ADS1115-compatible register devices; see the
[address and compatibility notes](docs/hardware.md#address-and-cascading).

> **Hardware status:** guided setup has now been run end to end on a Raspberry
> Pi 3B+ with the reference MISOL vane and DFR0553 board (v0.2, 22 December
> 2026). It detected the ADC, measured the eight compass marks, found that 7 of
> the 8 agreed on one rotation of the published resistor table, offered the
> Pi's local magnetic declination (+11.1° for Brisbane), installed the
> calibration, and `misol-vane read` then gave steady headings. The one mark
> that disagreed (NE) was a vane-placement slip, not a software fault.
>
> What this does **not** show: the headings have not been checked against an
> independent reference, only against the marks set with a compass, and a vane
> with 16 fixed positions can only be right to about ±11°. Treat accuracy as
> unverified until you have turned the vane to a few known marks yourself. See
> [evidence status](docs/hardware.md#evidence-status).

**Already set up? Read the vane from the Pi's shell:**

```sh
misol-vane read --interval 1   # one reading a second; Ctrl+C to stop
misol-vane read --count 1      # a single reading
```

New install? Follow the [quick start](#raspberry-pi-quick-start) first. More
options are under [Quick Linux polling](#quick-linux-polling).

## Documentation

- [Troubleshooting](docs/hardware.md#troubleshooting) — symptoms, causes and fixes.
- [Hardware notes](docs/hardware.md) — electrical calculations, calibration,
  compatibility and evidence.
- [Bill of materials](BOM.md) — parts and tools.
- [Wiring diagrams](docs/wiring/) — schematics and expected voltages.
- [Changelog](CHANGELOG.md) and [upstream driver reference](vendor/README.md).

## What you need

- Raspberry Pi running Raspberry Pi OS or Debian with Python 3.11 or newer.
- Standalone vane with its own RJ11 cable, and an ADS1115 board. Other vanes
  and boards need electrical verification and calibration.
- A **4.7 kΩ resistor**, connecting leads, an A1 jumper and a multimeter.
- A compass and a fan or hair dryer on cold for calibration.

See the [bill of materials](BOM.md) for connectors and tools.

## Wiring

**Disconnect power first.** Find the vane's two wires with a multimeter; do
not assume its RJ11 pinout or wire colours. See
[finding the vane pair](docs/hardware.md#finding-the-vane-pair).

1. Connect the DFR0553 I²C VCC, SDA, SCL and GND to the Pi's 3V3 (pin 1),
   SDA (pin 3), SCL (pin 5) and GND (pin 6), respectively.
2. Connect the 4.7 kΩ resistor between A0 `+` and A0 signal. Connect the vane
   between A0 signal and A0 GND.
3. Jumper A1 signal to A1 `+` for supply sensing. If omitted, select no supply
   sensing during setup and configure the assumed supply voltage.

**Never connect the pull-up to the Pi's 5 V pins.** Match pins by their labels,
not cable colours. **Register compatibility does not make boards electrically
interchangeable:** check another board's supply, pull-ups, series resistors and
input loading before wiring it ([board compatibility](docs/hardware.md#the-dfr0553-board)).
Setup must use the fitted pull-up value; recalibrate if it changes.

![Raspberry Pi wiring](docs/wiring/raspberry-pi-wiring.svg)

## Raspberry Pi quick start

1. Download and review the installer for the current **v0.2.1** release:

   ```sh
   curl -fsSLo /tmp/misol-vane-install.sh \
     https://raw.githubusercontent.com/ikeysolomon/misol-wind-vane-ads1115/v0.2.1/scripts/install-linux.sh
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

3. With the vane fixed in its installed orientation, start guided setup:

   ```sh
   misol-vane setup --bus 1
   ```

   Follow the prompts to select the ADC, pull-up and supply channel, then
   blow steadily **from** each requested compass direction, or gently hold
   the pointer facing that direction. Setup measures eight directions, taking
   40 readings over five seconds at each.

   Most MISOL, Argent 80422, SparkFun and Fine Offset vanes share one resistor
   ladder (the *published* table), so setup only has to find how far yours is
   rotated against your marks. Every sample at a mark that lands on a published
   position implies a rotation; each mark's centre is the typical implied
   rotation, and if at least 6 of the 8 marks agree within 22.5°, setup
   installs the published table rotated by their average (to the nearest 0.5°,
   so it need not be a multiple of 22.5°). It prints each mark's rotation and
   whether it agrees, the estimate and its uncertainty, and asks you to
   confirm. Add `--verify` to revisit the measured directions before
   installation.

   **Poor marks are redone, and the new readings are added.** A mark that does
   not agree with the rest is a poor match. Setup names those marks and offers
   to redo just them; press Enter to redo them, or `n` to stop (or, when at
   least 6 marks already agree, to install anyway). The marks that agreed are
   kept, and each redo's readings are added to the earlier ones for that mark,
   so the evidence only grows. Earlier captures keep counting: a bad capture
   needs a good one with more readings, or two good ones, to outvote it.

   **Evidence also builds up across runs.** If setup does not finish, the
   samples are kept (beside `--output`, as `setup-evidence.json`, for up to 7
   days) and the next `setup` run with the same ADC settings pools its new
   samples with them. They are deleted once a calibration installs. Add
   `--fresh` to start over, for example if you changed the marks.

   **Magnetic declination.** A compass points to magnetic north, which is
   about 11° east of true north in Brisbane. When the Pi's time zone
   (`/etc/timezone`, `/etc/localtime` or `TZ`) names a place, setup looks up
   that place's declination offline (World Magnetic Model 2025, valid
   2025–2030) and offers it: press Enter to apply it, type another value (east
   positive), or `N` to skip. It is saved in the calibration file and `read`
   adds it so headings are relative to true north. Skip it if your marks are
   already on true north. Use `--declination DEGREES` or `--declination none`
   to answer without a prompt. An explicit `--offset` on `read` overrides it.
   Without a recognisable time zone, setup says so and prints nothing else.

   If most marks match no published position, the vane is probably not the
   published type (or the pull-up value or supply-sense jumper is wrong; check
   those first). Setup then also offers `measured`: it builds the table from
   your 8 measured marks and infers the other 8 as each pair of neighbouring
   switches in parallel, which holds for any eight-switch vane whatever its
   resistor values. Those 8 positions are inferred, not measured, so check a
   few headings afterwards. A short or open reading always stops setup.

   Passing does not prove the marks were placed correctly: a consistent error
   in all marks becomes part of the rotation. After setup, point the vane at a
   known mark and check `misol-vane read`.

   One way to keep direction references visible is to mark the compass points
   in chalk around the vane, as shown below. Establish north with a compass
   away from metal, keep the housing fixed, and blow from the requested mark
   toward the vane. See [calibration and mounting](docs/hardware.md#calibration-and-mounting).

   ![Example wind-vane calibration setup with chalk compass marks on the ground](docs/calibration-chalk-marks.png)

4. Confirm the readings:

   ```sh
   misol-vane read --count 20
   ```

   Turn the vane to several known directions and check the displayed compass
   points. Calibration cannot catch every mislabelled position. If the ADC
   is not detected, readings jump, or a fault appears, see
   [troubleshooting](docs/hardware.md#troubleshooting). To keep polling, run
   `misol-vane read --interval 1` (see [Quick Linux polling](#quick-linux-polling)).

Setup saves the calibration and hardware settings for subsequent reads. For
installation options, manual setup, offsets and other commands, see
[installation and command reference](docs/hardware.md#installation-and-command-reference).
Run `misol-vane --help` for command-line help.

### Quick Linux polling

After setup, continuously print the current direction approximately once a
second:

```sh
misol-vane read --interval 1
```

Press Ctrl+C to stop. Use `misol-vane read --count 1` for one reading. The
saved calibration and hardware settings are used automatically; if no
calibration is found, the command warns that the nominal table is uncalibrated.

### Reporting a problem

Run `misol-vane diagnose` and paste the output into your report. It collects the
versions, I²C addresses, ADC configuration, per-channel voltages and raw counts,
measured supply range and calibration details in one place. See
[reporting a hardware issue](docs/hardware.md#installation-and-command-reference).

## Python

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

## Development

```sh
pip install -e .[test]
python -m pytest
python -m ruff check misol_vane tests tools
python tools/make_diagrams.py  # after changing the vane table or diagram code
```

CI tests Python 3.11 and 3.13 on x86-64. Simulated tests do not establish
physical heading accuracy.
CI also builds and inspects the wheel and source distribution, then smoke-tests
the installed wheel. The version tests check the release references in this
README, the installer and the changelog against the package version.

The installed-package version check is skipped when package metadata is
unavailable. The console-script test runs when `MISOL_VANE_TEST_CONSOLE_SCRIPT`
points to an installed `misol-vane` command; CI points it at the wheel install.

## Contributing

[Open an issue](https://github.com/ikeysolomon/misol-wind-vane-ads1115/issues)
for bugs, ideas or hardware measurements, or submit a pull request. Include
reproduction steps or your vane model, wiring and measurements as appropriate.

## Licence

MIT. The linked DFRobot source is © DFRobot, also under the MIT licence.
