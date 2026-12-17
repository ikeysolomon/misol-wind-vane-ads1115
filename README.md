# MISOL wind vane → DFRobot Gravity ADS1115

Read the wind direction from a standalone **MISOL MS-WH-SP-WD** wind vane (the
vane on its own, with its own RJ11 cable) with a **DFRobot Gravity I2C ADS1115
16-bit ADC** (DFR0553) on a **Raspberry Pi**, in Python.

> **Status: I²C detection and live A0 conversions confirmed.**
> A Raspberry Pi 3 Model B made direct A0 reads of the connected vane through
> the DFR0553 at `0x48` on bus 1. Running the installed package on a Pi,
> voltage accuracy and end-to-end heading decoding remain unverified.
> [Hardware validation](docs/hardware.md#hardware-validation).
> The direction table uses the resistances published for the Argent 80422 and SparkFun
> SEN-15901 vanes. Other projects associate the same table with the MISOL
> WH-SP-WD, and the housing looks the same, but MISOL publishes no electrical
> data. **That the MISOL vane has identical internals is an assumption** until a
> physical vane has been measured; [docs/hardware.md](docs/hardware.md#where-the-table-comes-from)
> lists the sources and the check to run. The board wiring follows the DFR0553
> schematic. Before you power anything, find the vane's RJ11 pair with a
> multimeter. [What is and isn't verified](docs/hardware.md#evidence-status).

## How it works

The vane is a ring of reed switches and resistors. A magnet on the shaft closes
one or two switches, so the resistance between the two vane wires changes from
about 0.7 kΩ to 120 kΩ across 16 positions. With a **4.7 kΩ pull-up**, that
resistance becomes a voltage on ADS1115 input A0. The decoder then picks the
nearest expected ratio.

![Divider schematic](docs/wiring/vane-divider-schematic.svg)

## Wiring

Parts are listed in [BOM.md](BOM.md).

![Raspberry Pi wiring](docs/wiring/raspberry-pi-wiring.svg)

On the DFR0553 the ADS1115's VDD, the analogue ports' `+` pins and the I²C
port's VCC are one net (the on-board 3.3 V regulator only feeds the I²C
pull-ups), so the ADS1115 runs from whatever powers the board
([details](docs/hardware.md#the-dfr0553-board)).

- Power the board from the Pi's **3V3** (pin 1). The code uses the ±4.096 V
  range, which covers 0–3.3 V. `--full-scale` must exceed `--supply-voltage`
  and is rejected otherwise. A reading at full scale (code 32767) raises an
  error instead of decoding a clipped, wrong heading.
- Wire the pull-up to A0's `+` pin. The divider then can't exceed the chip's
  VDD + 0.3 V input limit. **Never take the pull-up from the Pi's 5 V pins**
  (2 and 4): at W the divider would put 4.81 V on A0, above the 3.6 V limit.
- **Recommended:** jumper A1's signal pin to its `+` pin so the code measures
  the actual supply voltage on every reading (`--supply-channel 1`). The
  diagrams and examples assume this wiring. Without it the code assumes the
  supply, and an error of more than about **1.35 %** can make SW read as WSW.

The code and diagrams default to 4.7 kΩ: it increases the smallest separation
between positions to 53 mV at 3.3 V. The trade-offs are higher divider current
and tighter supply tolerance ([details](docs/hardware.md#divider-and-input-limits)).

**The pull-up value in software must match the resistor fitted.** Check the
resistor on your board (colour bands or a meter). If you fit 10 kΩ, pass
`--pullup 10000` (or `WindVane(adc, pullup_ohms=10_000)` in Python). A mismatch raises no
fault; it just decodes the wrong headings. Simulated on the nominal table, a
10 kΩ resistor decoded as 4.7 kΩ gets 1 of 16 headings right, and the reverse
gets 0 of 16. A calibrated table avoids the problem because it stores measured
ratios. If changing an existing build's pull-up, regenerate its calibration
table; saved ratios depend on the physical resistor.

![Expected voltages](docs/wiring/direction-voltages.svg)

## Raspberry Pi quick start

```sh
sudo raspi-config nonint do_i2c 0      # or: raspi-config → Interface Options → I2C
sudo reboot
i2cdetect -y 1                         # should show 48 (or 49 if ADDR is switched)

git clone https://github.com/ikeysolomon/misol-wind-vane-ads1115.git
cd misol-wind-vane-ads1115
python3 -m venv .venv && . .venv/bin/activate
pip install .

misol-vane table                       # expected voltages, no hardware needed
misol-vane read --supply-channel 1     # needs the A1 jumper; without it, omit the flag (assumes 3.3 V)
misol-vane read --json --count 10
```

The DFR0553 has a physical **ADDR** switch: `0x48` is the default, and
`0x49` is optional (for example, to avoid an address conflict). To change it,
power off the board, move the switch, then power it back on and rerun
`i2cdetect -y 1`. If the scan shows `49`, pass `--address 0x49` to both
`read` and `calibrate`, for example `misol-vane read --address 0x49 --supply-channel 1`.

The housing can be installed in any orientation. When using the nominal table,
`--offset` corrects the decoded heading for the installed orientation (in
degrees, added to the reading). Alternatively, record a table with the housing
in its installed orientation and use it:

```sh
misol-vane calibrate --output vane.json   # prompts you to turn the vane to N, NE, E, ... NW
misol-vane read --table vane.json
```

Calibration has two modes. Both write a table with all 16 headings:

| Mode | Command | Measured | Inferred | Use when |
| --- | --- | --- | --- | --- |
| Default | `misol-vane calibrate --output vane.json` | 8: N, NE, E, SE, S, SW, W, NW | 8: NNE, ENE, ESE, SSE, SSW, WSW, WNW, NNW | Your vane is close to the published values (no deviation warning) |
| All positions | `misol-vane calibrate --output vane.json --all-positions` | All 16 | None | The deviation warning appears, or you can hold the vane steady at every in-between position |

In the default mode, calibration asks for only the 8 main marks.
Between two marks the magnet closes both neighbouring switches, so the
in-between positions (NNE, ENE, …) are those two resistors in parallel.
Calibration calculates them from the 8 measured marks and labels them
`inferred` in the results table. Before inferring, it estimates any scale error in the readings,
for example from an assumed supply voltage that is slightly off, by fitting the
8 marks to the nominal table. This assumes your vane's resistors are within a
few percent of nominal. With `--all-positions` nothing is inferred: it asks for
all 16 marks in order and stores the measured ratio for each.

After a successful calibration it prints a results table: for each of the 16
headings, whether it was measured or inferred, the published ratio (nominal
resistance with your pull-up), your ratio, and the deviation in ratio and
percent. If any measured mark is more than 7 % from its published ratio, it
warns that the inferred positions may be wrong and suggests recalibrating with
`--all-positions`.

Calibration needs a compass to find each heading and a means of blowing air
(a fan, or a hair dryer on cold) to set it. Keep the housing fixed in its
installed orientation; no particular mounting direction is required. A vane
points into the wind, so each prompt asks you to simulate a gust of wind
from a direction (for example the south); blow from that side, press Enter,
and the median reading is saved as that point's calibration value. The
calibrated table already accounts for the installed orientation, so omit
`--offset` unless correcting for a later rotation. When the table is
written, it prints the `misol-vane read --table …` command to use, including
any non-default wiring options such as `--supply-channel`.

If `--output` is a symlink, calibration checks that it can create a file in
the target directory before prompting for any positions.

Calibration refuses to write a table in which two neighbouring positions are
too close together, or too noisy, to tell apart reliably, or in which the
outermost positions drift towards the short or open fault thresholds. It
**can't detect a mislabelled position** (for example recording E when asked for
NE), so check a few known marks with `misol-vane read --table vane.json`
afterwards ([details](docs/hardware.md#calibration-and-mounting)).

From Python:

```python
from misol_vane import ADS1115, WindVane

with ADS1115(bus=1, address=0x48) as adc:
    vane = WindVane(adc, channel=0, supply_channel=1)   # supply_channel=None if you skip the A1 jumper
    reading = vane.read()
    print(reading.heading_deg, reading.compass, reading.fault)
    average = vane.read_average_with_counts(samples=8)
    print(average.heading_deg, average.good_samples, average.total_samples)
```

The average excludes fault readings; `good_samples` distinguishes 1 good
sample out of 8 from 8 out of 8. `heading_deg` is `None` if every sample
faulted or the good headings cancel out. The existing `read_average(samples=8)`
method still returns only the heading (or `None`) for compatibility.

`reading.fault` reports an open or shorted vane. A reading the ADC itself gets
wrong is different: a NaN or infinite voltage, or a supply channel at 0.1 V or
below, raises `RuntimeError`. It is never decoded as a direction.

The package needs Python 3.9 or newer and `smbus2`, which is installed
automatically on Linux. Both are pure Python (smbus2 ships only a
`py2.py3-none-any` wheel), so nothing is compiled and there is no NumPy. It
should therefore install on 32-bit and 64-bit Raspberry Pi OS alike; CI runs it
on x86-64 only. The installed package has not been verified on a Pi; the Pi
test above confirmed direct A0 reads only.

The driver's `timeout` (default 0.5 seconds) includes the initial conversion
wait and subsequent polling. A ready conversion at or after the deadline
raises `ADS1115Error`. The constructor raises `ValueError` unless the timeout
is at least one conversion period (`1 / data_rate` seconds) plus a 5 ms margin
for sleep overshoot and I2C status reads; a shorter timeout would make reads
fail on real hardware.

## Repository layout

| Path | Contents |
| --- | --- |
| `vendor/DFRobot_ADS1115/` | DFRobot's upstream library, unmodified: the starting point of this repo, kept for reference |
| `misol_vane/` | Python ADS1115 driver, vane decoder and the `misol-vane` CLI |
| `docs/wiring/` | SVG diagrams, generated by `python tools/make_diagrams.py` |
| `docs/hardware.md` | Electrical notes, finding the vane pair, calibration |
| `BOM.md` | Parts and tools list |
| `tests/` | pytest suite against simulated hardware; `test_claims.py` recomputes every number in the docs |

## Development

```sh
pip install -e .[test]
python -m pytest
python tools/make_diagrams.py   # after changing the vane table or the diagram code
```

CI runs the tests on Python 3.9, 3.11 and 3.13 and checks that the committed
SVGs match the generator. The tests use
a simulated I²C bus and simulated voltages: they check the register protocol and
the decoding maths, not the real board's analogue behaviour. See
[Hardware validation](docs/hardware.md#hardware-validation).

## Contributing

Contributions are welcome and appreciated! Bug reports, documentation
improvements, and measurements from real hardware are especially helpful.

- Open an [issue](https://github.com/ikeysolomon/misol-wind-vane-ads1115/issues)
  to report a bug or suggest an improvement. For bugs, include steps to
  reproduce the problem and what you expected to happen. For hardware reports,
  include your vane model, wiring, pull-up resistor value, and any measured
  resistances or voltages.
- To submit a change, fork the repository, create a branch, and open a pull
  request. Describe what changed and why, link any related issue, and note how
  you verified the change. For code changes, run the tests listed above.

Thanks for helping improve the project!

## Licence

MIT. `vendor/DFRobot_ADS1115` is © DFRobot, also under the MIT licence.
