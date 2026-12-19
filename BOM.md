# Bill of materials

Parts for connecting one MISOL wind vane to a Raspberry Pi, wired as in the
[README](README.md#wiring) and [docs/hardware.md](docs/hardware.md).

## Parts

| Qty | Part | Used for |
| --: | --- | --- |
| 1 | [MI·SOL wind direction sensor](https://www.aliexpress.com/item/1005006457447794.html) | Reference wind vane with its own RJ11 cable. Identify the changing-resistance pair before wiring. |
| 1 | [DFRobot Gravity ADS1115 16-bit ADC (DFR0553)](https://www.aliexpress.com/item/1005005143533462.html) | Reads the vane divider on A0 and, with the jumper, the supply on A1. Connect it to the Pi with the Gravity I²C cable. |
| 1 | 4.7 kΩ resistor (¼ W through-hole) | Pull-up from A0's `+` pin to A0's signal pin. |
| 1 | [2.54 mm shunt jumper](https://www.ebay.com.au/itm/133535086076) | Links A1's signal pin to A1's `+` pin so the code measures the supply (`--supply-channel 1`). |
| As needed | Dupont connectors and leads | At least one lead each for A0's `+`, signal and GND (`−`) pins; quantities depend on the wiring. |
| As needed | Heat-shrink solder joiners (solder-seal splice connectors) | Join the wiring, including the resistor's free end, signal lead and vane wire a. |
| As needed | Heat-shrink tubing | Covers the resistor and its joint to the `+` lead, and the GND lead's joint to vane wire b. |
| As needed | Solder and rosin flux | The resistor-to-`+`-lead joint, the GND-lead-to-vane-wire-b joint and the splice. |

The three-way splice on the signal lead replaces a wire splitter. If you'd
rather not join three wires in one splice, a Y splitter on the signal lead
does the same job.

## Also needed

- Raspberry Pi with I²C enabled ([quick start](README.md#raspberry-pi-quick-start)).
- An RJ11 breakout if not connecting directly to the vane cable. Find the vane
  pair with a multimeter first ([Finding the vane pair](docs/hardware.md#finding-the-vane-pair)).

## Tools

- Multimeter: identifies the vane pair and checks the resistor value.
- Soldering iron and heat gun for the joints, the splice and heat shrink.
- Compass and a means of blowing air (fan or hair dryer on cold) for
  `misol-vane calibrate` ([calibration](docs/hardware.md#calibration-and-mounting)).
