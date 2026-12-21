# Analogue wind vane driver for Raspberry Pi

Read an analogue wind vane with an ADS1115 ADC. The reference build uses a
standalone **MISOL MS-WH-SP-WD** vane and a **DFRobot Gravity DFR0553** board.
The DFR0553 address switch selects **`0x48` (default) or `0x49`**.

The ADS1115 chip itself uses `0x48`–`0x4B`. Other addresses work only with
ADS1115-compatible register devices; see the
[address and compatibility notes](docs/hardware.md#address-and-cascading).

> **Hardware status:** I²C detection and live readings have been checked on a
> Raspberry Pi 3B+. Heading accuracy and the complete guided setup remain
> unverified. A bench sweep suggests the reference vane may be rotated relative
> to the nominal table. See [evidence status](docs/hardware.md#evidence-status).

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

1. Download and review the installer for the current **v0.1.12** release:

   ```sh
   curl -fsSLo /tmp/misol-vane-install.sh \
     https://raw.githubusercontent.com/ikeysolomon/misol-wind-vane-ads1115/v0.1.12/scripts/install-linux.sh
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

3. With the vane fixed in its installed orientation, start guided setup with
   eight measured directions:

   ```sh
   misol-vane setup --bus 1 --eight-positions
   ```

   Follow the prompts to select the ADC, pull-up and supply channel, then
   blow steadily **from** each requested compass direction, or gently hold
   the pointer facing that direction. Setup measures eight directions, taking
   40 readings over five seconds at each; a severely unstable capture is
   sampled once more before moving on. It infers the other eight and, if its
   checks pass, asks to install without repeating the measurements. This is
   also the default if the option is omitted. Add `--verify` to revisit the
   measured directions before installation.

   Inference assumes the vane matches the nominal switch and resistor pattern;
   it can produce incorrect intermediate headings. To measure all 16 directions
   instead, use `misol-vane setup --bus 1 --all-positions`.
   This is preferable if the vane's electrical pattern is uncertain.
   Passing calibration checks does not prove that the marks were labelled
   correctly; check directions independently before relying on the table.

   If calibration rejects a measurement, retry selected positions without
   repeating all the others. Compatible earlier samples are combined with a
   retry; conflicting readings are reported rather than silently mixed.
   In eight-position mode, enter `all` at the retry prompt to measure the
   remaining eight directions without restarting. Conflicting readings can
   still require a retry.

   Setup can also offer an explicitly confirmed model estimate for one
   primary position when the other seven support it.
   The estimate is not a measurement and requires independent verification.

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
   [troubleshooting](docs/hardware.md#troubleshooting).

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
