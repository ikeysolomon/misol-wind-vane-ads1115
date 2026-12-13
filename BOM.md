# Bill of materials

Parts for connecting one MISOL wind vane to a Raspberry Pi, wired as in the
[README](README.md#wiring) and [docs/hardware.md](docs/hardware.md).

## Parts

| Qty | Part | Used for |
| --: | --- | --- |
| 1 | DFRobot Gravity ADS1115 16-bit ADC (DFR0553) | Reads the vane divider on A0 and, with the jumper, the supply on A1. Connect it to the Pi with the Gravity I²C cable. |
| 1 | 4.7 kΩ resistor (¼ W through-hole) | Pull-up from A0's `+` pin to A0's signal pin. If you fit a different value, pass `--pullup` ([why](README.md#wiring)). |
| 1 | 2.54 mm jumper | Links A1's signal pin to A1's `+` pin so the code measures the supply (`--supply-channel 1`). |
| 2 | Dupont leads | Connect the vane wires to the A0 signal and GND pins. |
| 2 | Solder-seal splice connectors (solder sleeve with heat shrink) | Join the two vane wires to the Dupont leads. |
| As needed | Heat-shrink tubing | Insulates the pull-up resistor and its joints. |
| As needed | Solder and rosin flux | Resistor and wire joints. |
| As needed | Wire splitters | Share A0's signal pin between the pull-up resistor and one vane wire. |

## Also needed

- Raspberry Pi with I²C enabled ([quick start](README.md#raspberry-pi-quick-start)).
- MISOL wind vane with its RJ11 cable or a breakout. Find the vane pair with a
  multimeter first ([Finding the vane pair](docs/hardware.md#finding-the-vane-pair)).

## Tools

- Multimeter: identifies the vane pair and checks the resistor value.
- Soldering iron and heat gun for the splices and heat shrink.
- Compass and a means of blowing air (fan or hair dryer on cold) for
  `misol-vane calibrate` ([calibration](docs/hardware.md#calibration-and-mounting)).
