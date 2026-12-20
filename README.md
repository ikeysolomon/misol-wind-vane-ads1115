# Analogue wind vane driver for Raspberry Pi

Read an analogue wind vane with an ADS1115 ADC. The reference build uses a
standalone **MISOL MS-WH-SP-WD** vane and a **DFRobot Gravity DFR0553** board.
The DFR0553 address switch selects **`0x48` (default) or `0x49`**. The ADS1115
chip supports `0x48`–`0x4B`; other addresses are supported only for
ADS1115-compatible register devices
([address and compatibility notes](docs/hardware.md#address-and-cascading)).

> **Hardware status:** I²C detection and live readings have been checked on a
> Raspberry Pi 3B+. Heading accuracy and the complete guided setup remain
> unverified. A bench sweep suggests the reference vane may be rotated relative
> to the nominal table. See [evidence status](docs/hardware.md#evidence-status).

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
not cable colours. **Register compatibility does not mean boards are electrically
interchangeable:** check another board's supply, pull-ups, series resistors and
input loading before wiring it ([board compatibility](docs/hardware.md#the-dfr0553-board)).
The software must use the fitted pull-up value; recalibrate if it changes.

![Raspberry Pi wiring](docs/wiring/raspberry-pi-wiring.svg)

## Raspberry Pi quick start

1. Download and review the installer for the current **v0.1.3** release:

   ```sh
   curl -fsSLo /tmp/misol-vane-install.sh \
     https://raw.githubusercontent.com/ikeysolomon/misol-wind-vane-ads1115/v0.1.3/scripts/install-linux.sh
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
   misol-vane setup --bus 1 --all-positions
   ```

   Follow the prompts to select the detected ADC, fitted pull-up and supply
   channel. Use the compass and blow steadily **from** each requested direction.
   This command measures all 16 positions; without `--all-positions`, setup
   measures eight and infers the rest. Setup verifies the recorded headings
   before asking permission to install the calibration.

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
uncalibrated nominal table. Channels must be integers 0–3 and the supply
channel must differ from the vane channel, including with a custom ADC.
Faults are excluded from averages; ADC errors raise an exception.

## Documentation

- [Troubleshooting](docs/hardware.md#troubleshooting) — symptoms, causes and fixes.
- [Hardware notes](docs/hardware.md) — electrical calculations, calibration,
  compatibility and evidence.
- [Bill of materials](BOM.md) — parts and tools.
- [Wiring diagrams](docs/wiring/) — schematics and expected voltages.
- [Changelog](CHANGELOG.md) and [upstream driver reference](vendor/README.md).

## Development

```sh
pip install -e .[test]
python -m pytest
python -m ruff check misol_vane tests tools
python tools/make_diagrams.py  # after changing the vane table or diagram code
```

CI tests Python 3.11 and 3.13 on x86-64. Simulated tests do not establish
physical heading accuracy.
When running tests directly from an uninstalled checkout, the installed-package
version check is skipped; install the package to run that check.

## Releases

The project is continuing on the **0.1.x** line. Version 0.1.3 is the latest
published GitHub release; the next release will be 0.1.4. Earlier 0.2.x labels
were superseded by the 0.1.x release line, but some work from that period is
included in 0.1.x. A lower version number therefore does not imply fewer features.
Package managers consider 0.2.x newer than 0.1.x: someone with an older 0.2.x
installation must explicitly select a 0.1.x version rather than rely on an upgrade.

For each release, increment the 0.1.x patch number, update `__version__` in
`misol_vane/__init__.py` (package metadata derives from it), run the tests, and
create a matching `v`-prefixed tag and GitHub release with notes describing the
changes and any compatibility impact. Do not move or reuse published tags; fix
release mistakes in a new version.

## Contributing

[Open an issue](https://github.com/ikeysolomon/misol-wind-vane-ads1115/issues)
for bugs, ideas or hardware measurements, or submit a pull request. Include
reproduction steps or your vane model, wiring and measurements as appropriate.

## Licence

MIT. The linked DFRobot source is © DFRobot, also under the MIT licence.
