# MISOL wind vane → DFRobot Gravity ADS1115

Read a standalone **MISOL MS-WH-SP-WD** wind vane on a Raspberry Pi using a
**DFRobot Gravity ADS1115 (DFR0553)** and Python.

> **Proposed design:** neither the wiring nor the MISOL resistance table has
> been verified on real hardware. The table comes from similar vanes; measure
> your vane before relying on it. See [evidence status](docs/hardware.md#evidence-status).

## What you need

- Raspberry Pi running Raspberry Pi OS, with Python 3.9 or newer.
- Standalone MISOL MS-WH-SP-WD vane with its RJ11 cable, and a DFR0553 ADC.
- A **4.7 kΩ resistor**, an A1 jumper, connecting leads, and a multimeter.
- A compass and a fan or hair dryer on cold for calibration.

See the [bill of materials](BOM.md) for connectors and tools.

## Wiring

**Disconnect power first.** Find the vane's two wires with a multimeter; do
not assume its RJ11 pinout. See [finding the vane pair](docs/hardware.md#finding-the-vane-pair).

1. Connect the ADC's I²C VCC, SDA, SCL and GND to the Pi's 3V3 (pin 1), SDA
   (pin 3), SCL (pin 5) and GND (pin 6), respectively.
2. Connect the 4.7 kΩ resistor between A0 `+` and A0 signal. Connect the vane
   between A0 signal and A0 GND.
3. Jumper A1 signal to A1 `+` so the software can measure the supply.

**Never connect the pull-up to the Pi's 5 V pins.** Match pins by their
labels, not cable colours. The software defaults to a 4.7 kΩ pull-up; a
different value must be specified when calibrating or using the nominal table.
Recalibrate if the physical resistor changes.

![Raspberry Pi wiring](docs/wiring/raspberry-pi-wiring.svg)

The A1 jumper is recommended and is assumed in the commands below. If you
omit it, omit `--supply-channel 1` from both calibration and read commands;
the software then assumes a 3.3 V supply, so measure it carefully
([supply tolerance](docs/hardware.md#supply-tolerance)).

## Raspberry Pi quick start

1. Enable I²C and reboot:

   ```sh
   sudo raspi-config nonint do_i2c 0
   sudo reboot
   ```

2. After reconnecting, install the prerequisites and the package:

   ```sh
   sudo apt update
   sudo apt install -y git python3 python3-venv i2c-tools
   git clone https://github.com/ikeysolomon/misol-wind-vane-ads1115.git
   cd misol-wind-vane-ads1115
   python3 -m venv .venv
   . .venv/bin/activate
   pip install .
   ```

   In a new shell, run `cd misol-wind-vane-ads1115 && . .venv/bin/activate`
   before using `misol-vane`.

3. Check that the ADC appears on the bus:

   ```sh
   i2cdetect -y 1
   ```

   Look for `48`, or `49` if the board's address switch is set to 0x49. For
   0x49, add `--address 0x49` to both commands in the next step.

4. Align the vane's N mark with north, then start setup:

   ```sh
   misol-vane calibrate --output vane.json --supply-channel 1 --all-positions
   ```

   Follow the prompts, blowing steadily **from** each requested direction.
   Measuring all 16 positions avoids assuming your MISOL matches the published
   table. For another pull-up value, add `--pullup` with its resistance in
   ohms. Calibration prints the read command for your settings.

5. Confirm it works:

   ```sh
   misol-vane read --table vane.json --supply-channel 1
   ```

   Turn the vane to several known directions and check the displayed compass
   points. For example, north should show `0.0 deg N` when aligned north.
   Press Ctrl+C to stop. If headings are wrong or a fault appears, see
   [troubleshooting](docs/hardware.md#troubleshooting). Calibration cannot
   detect a position labelled incorrectly, so this check matters.

For eight-mark calibration, mounting offsets, custom wiring and fault
thresholds, see [calibration and mounting](docs/hardware.md#calibration-and-mounting).
Run `misol-vane --help` for all commands.

## Python

```python
from pathlib import Path
from misol_vane import ADS1115, DirectionTable, WindVane

table = DirectionTable.from_json(Path("vane.json").read_text())
with ADS1115(bus=1, address=0x48) as adc:
    vane = WindVane(adc, supply_channel=1, table=table)  # omit supply_channel without A1 jumper
    print(vane.read())
    print(vane.read_average_with_counts(samples=8))
```

Omit `table` to use the unverified nominal table. Channels must be integers 0–3
and the supply channel must differ from the vane channel, including with a
custom ADC. Faults are excluded from averages; the result includes good and
total sample counts. ADC errors raise an exception rather than becoming headings.

## Documentation

- [Troubleshooting](docs/hardware.md#troubleshooting) — symptoms, causes and fixes.
- [Hardware notes](docs/hardware.md) — electrical calculations, compatibility,
  calibration details and evidence.
- [Bill of materials](BOM.md) — parts and tools.
- [Wiring diagrams](docs/wiring/) — generated schematics and expected voltages.
- [`vendor/DFRobot_ADS1115/`](vendor/DFRobot_ADS1115/) — upstream reference code.

## Development

```sh
pip install -e .[test]
python -m pytest
python tools/make_diagrams.py  # after changing the vane table or diagram code
```

CI tests Python 3.9, 3.11 and 3.13 on x86-64. The tests simulate the hardware;
they do not verify a physical Pi or vane.

## Releases

The project is continuing on the **0.1.x** line. Version 0.1.1 is the latest
published GitHub release; the next release will be 0.1.2. Earlier 0.2.x labels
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

MIT. `vendor/DFRobot_ADS1115` is © DFRobot, also under the MIT licence.
