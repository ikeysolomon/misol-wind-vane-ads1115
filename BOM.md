# Bill of materials

Parts for connecting one MISOL wind vane to a Raspberry Pi, wired as in the
[README](README.md#wiring) and [docs/hardware.md](docs/hardware.md).

## Parts

| Qty | Part | Used for |
| --: | --- | --- |
| 1 | DFRobot Gravity ADS1115 16-bit ADC (DFR0553) | Reads the vane divider on A0 and, with the jumper, the supply on A1. Connect it to the Pi with the Gravity I²C cable. |
| 1 | 4.7 kΩ resistor (¼ W through-hole) | Pull-up from A0's `+` pin to A0's signal pin. Check the colour bands before fitting it ([below](#checking-the-resistor)). |
| 1 | 2.54 mm jumper | Links A1's signal pin to A1's `+` pin so the code measures the supply (`--supply-channel 1`). |
| 3 | Dupont leads | One each for A0's `+`, signal and GND (`−`) pins. |
| 1 | Solder-seal splice connector (solder sleeve with heat shrink) | Joins the resistor's free end, the signal lead and vane wire a. |
| As needed | Heat-shrink tubing | Covers the resistor and its joint to the `+` lead, and the GND lead's joint to vane wire b. |
| As needed | Solder and rosin flux | The resistor-to-`+`-lead joint, the GND-lead-to-vane-wire-b joint and the splice. |

The three-way splice on the signal lead replaces a wire splitter. If you'd
rather not join three wires in one splice, a Y splitter on the signal lead
does the same job.

## Wiring summary

| A0 pin | Dupont lead goes to |
| --- | --- |
| `+` | One end of the 4.7 kΩ resistor (soldered, under heat shrink) |
| signal | The splice, with the resistor's other end and vane wire a |
| GND (`−`) | Vane wire b, soldered directly and covered with heat shrink |

The vane's polarity doesn't matter. See the [wiring diagram](docs/wiring/raspberry-pi-wiring.svg).

## Checking the resistor

The code assumes 4.7 kΩ. Confirm the resistor before soldering it:

| Value | 4-band colours | 5-band colours |
| --- | --- | --- |
| 4.7 kΩ | yellow, violet, red | yellow, violet, black, brown |
| 47 kΩ | yellow, violet, orange | yellow, violet, black, red |

Or measure it with a multimeter. Don't use 47 kΩ: the closest two positions
would be only 7.4 mV apart at 3.3 V, below the 23 mV that calibration accepts.
If you fit another usable value such as 10 kΩ, pass `--pullup 10000`
([why](README.md#wiring)).

## Also needed

- Raspberry Pi with I²C enabled ([quick start](README.md#raspberry-pi-quick-start)).
- MISOL wind vane with its RJ11 cable or a breakout. Find the vane pair with a
  multimeter first ([Finding the vane pair](docs/hardware.md#finding-the-vane-pair)).

## Tools

- Multimeter: identifies the vane pair and checks the resistor value.
- Soldering iron and heat gun for the joints, the splice and heat shrink.
- Compass and a means of blowing air (fan or hair dryer on cold) for
  `misol-vane calibrate` ([calibration](docs/hardware.md#calibration-and-mounting)).
