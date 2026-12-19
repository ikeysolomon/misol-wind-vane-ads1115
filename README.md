# Analogue wind vane driver for Raspberry Pi

Configurable Raspberry Pi driver for analogue wind vanes using ADS1115 ADCs.
The reference hardware is a standalone **MISOL MS-WH-SP-WD** wind vane and a
**DFRobot Gravity ADS1115** board (DFR0553). Other vanes and ADC boards require
electrical verification and appropriate calibration.

## Quick install (Raspberry Pi OS / Debian)

To install the `v0.1.1` release and run the setup wizard:

1. Download and review the installer:

   ```sh
   curl -fsSLo /tmp/misol-vane-install.sh \
     https://raw.githubusercontent.com/ikeysolomon/misol-wind-vane-ads1115/v0.1.1/scripts/install-linux.sh
   cat /tmp/misol-vane-install.sh
   ```

2. Install or update the package:

   ```sh
   bash /tmp/misol-vane-install.sh
   ```

   Run it as your normal user, not with `sudo`; the script elevates only the
   system commands that need privileges.

   The installer installs the system prerequisites, enables I²C, installs the
   package in an isolated virtual environment. If prompted, log out and back
   in to activate group membership, and reboot if `/dev/i2c-1` is unavailable.

3. The installer links `misol-vane` in `~/.local/bin`. Add that directory to
   `PATH` for this shell:

   ```sh
   export PATH="$HOME/.local/bin:$PATH"
   ```

   For future sessions, add the same line to your shell startup file, such as
   `~/.profile`, then open a new shell.

4. Start the guided setup:

   ```sh
   misol-vane setup --bus 1
   ```

   By default, setup measures the eight primary marks and infers eight
   intermediate positions.
   In an interactive terminal (including SSH), setup shows section headings
   and progress indicators with percentages. Redirected output remains plain
   and unchanged.

5. Optionally replace that table with a full 16-position calibration:

   ```sh
   misol-vane setup --bus 1 --all-positions
   ```

6. Verify live readings:

   ```sh
   misol-vane read --json --count 20
   ```

Requirements:

- Reference vane: MISOL MS-WH-SP-WD standalone wind vane with its own RJ11 cable.
- ADS1115 board. The DFRobot Gravity DFR0553 is the only board physically
  tested here; check another board's electrical design before using it.
- 4.7 kΩ pull-up resistor.
- Multimeter to identify the vane's working wire pair and check resistance.
- Jumper wires and access to Raspberry Pi 3.3 V, GND and I²C connections.
- Optional but recommended: jumper A1 signal to A1 `+` for supply sensing.

Read the complete [hardware and wiring instructions](docs/hardware.md) before
connecting anything. If the installer adds your user to the `i2c` group, log
out and back in before running setup.

### Driver-only installation

After downloading and reviewing the installer above, install without starting
the calibration wizard:

```sh
bash /tmp/misol-vane-install.sh --driver-only
```

This installs the same driver and command-line tool, and, if no calibration
file exists, installs an **uncalibrated nominal** 16-heading ratio table for
the reference MISOL vane, a 4.7 kΩ pull-up and a DFR0553 at `0x48` on bus 1.
The vane input is A0; **fit the A1 signal-to-`+` jumper** for supply sensing.
CLI `read`, `setup` and `calibrate` check the selected supply channel, including
every calibration and read sample. For a 3.3 V supply they stop with an error outside
2.9–3.6 V; other configured supply voltages use proportionally scaled limits.
Installation itself does not access the ADC, so the check happens when the
commands run.
A floating input can also fall within this range; the check cannot prove the
jumper is connected. Verify the wiring.
`MISOL_VANE_I2C_BUS` changes the bus used by the installer. Read with
`misol-vane read --json --count 20` after completing the PATH and I²C steps
above. `misol-vane table` displays the expected voltages at 3.3 V.

The nominal ratios come from published compatible-vane values, not measurements
of this MISOL vane; a rotated housing or differing resistors can produce wrong
headings. A bench sweep of the reference unit suggests a 90° offset and found
an anomalous SE reading; its heading map is not yet verified. Nominal readings
on that unit are therefore likely rotated until calibrated. Verify headings
against a compass, and run `misol-vane setup --all-positions` to measure all
16 positions. Existing calibration files are never overwritten by
`--driver-only`; the calibration tool remains installed.
New files use the process umask. If table creation fails after the file is
created, the command reports that it may be incomplete. Subsequent installs
reject an invalid file without overwriting it; inspect and restore or remove
that file before retrying.

Upgrades preserve existing calibration files, including their supply-sensing
settings. If an existing table does not enable A1, rerun setup and select A1
after fitting the jumper. Calibrated tables use the settings selected during
setup; configure the expected supply voltage when it differs from 3.3 V.

> **Status: installed-package I²C detection and live A0 conversions confirmed on
> a Raspberry Pi 3B+.** Heading-to-compass mapping and the full calibration
> workflow remain unvalidated. See the
> [evidence table](docs/hardware.md#evidence-status).

**Board compatibility:**

- **Software:** the driver supports devices compatible with the ADS1115
  register/I²C protocol across the normal 7-bit address range.
- **Physical validation:** the DFRobot Gravity DFR0553 is the only board tested
  here. I²C detection and live A0 reads were confirmed; heading accuracy and
  the complete setup workflow have not yet been validated.
- **Other boards:** verify each board's schematic and electrical limits before
  using this project's wiring. VDD, analogue-port positive pins, regulators and
  series resistors may differ from the DFR0553 reference design.

Setup reads the config register before its first config write and performs a
six-bit mode/comparator sanity check. This is not proof of device identity. It
warns and asks for confirmation on a mismatch; for example, another component
may have left the chip in continuous-conversion mode. The read sends a register
pointer but writes no config or conversion data.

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
  supply. The global **1.35 %** tolerance is limited by N/WNW; separately, a
  3.25 V assumed-3.3 V rail makes SW read as WSW.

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

Before you start:

- Identify the vane's changing-resistance pair with a multimeter; do not assume
  wire colours or RJ11 pin positions.
- Connect the vane, 4.7 kΩ pull-up, ADS1115 I²C/GND/3V3 wiring and A0 exactly as
  shown in [Wiring](#wiring). Keep a compatible ADS1115 board's own schematic
  checked against the DFR0553 reference assumptions.
- Recommended: fit the A1 signal-to-`+` jumper for supply sensing. If you omit
  it, choose `N` at the supply-sense prompt and configure the assumed supply.
- Power the assembly and enable I²C; the installer performs the enable step.

The installer defaults to the `v0.1.1` tag. Set
`MISOL_VANE_REPOSITORY_REF` to select another tag or branch.
Download the current installer again when upgrading: an older installer may
still select its previous tag and reuse the older installation.

To start setup through the installer, use `--setup`. If `/dev/i2c-1` is not
available yet, the installer leaves the completed installation intact, does
not reboot automatically, and prints the command to run after reboot. It refuses to update
an existing checkout at the source destination unless its `origin` points to
the configured MISOL wind-vane repository.
The installer updates a verified existing checkout rather than blindly using
an unrelated Git repository. It links the installed command into
`~/.local/bin`; add that directory to your shell profile if needed.

To install the prerequisites explicitly and perform each step yourself:

```sh
sudo apt-get update
sudo apt-get install -y git curl python3 python3-venv python3-pip i2c-tools

sudo raspi-config nonint do_i2c 0      # or: raspi-config → Interface Options → I2C
sudo reboot
/usr/sbin/i2cdetect -y 1                # should show 48 (or 49 if ADDR is switched)

git clone https://github.com/ikeysolomon/misol-wind-vane-ads1115.git
cd misol-wind-vane-ads1115
python3 -m venv .venv && . .venv/bin/activate
pip install .

misol-vane table                       # expected voltages, no hardware needed
misol-vane setup --supply-channel 1    # measure 8 primary marks; infer the other 8
misol-vane read                         # uses all installed hardware and calibration settings
misol-vane read --json --count 20
```

After a real Pi run, follow [Hardware validation](docs/hardware.md#hardware-validation)
and report the Pi model/OS, ADS1115 board revision, I²C address, pull-up value,
supply-sensing setup, calibration mode, observed voltages and any wrong
headings. Include the `misol-vane read --json --count 20` output and any
deviations in a [hardware issue](https://github.com/ikeysolomon/misol-wind-vane-ads1115/issues/new?template=hardware-report.yml).
Use `misol-vane --version` to report the installed version. For an installer
installation, also include the recorded source commit:

```sh
cat "${MISOL_VANE_VENV_DIR:-$HOME/.local/share/misol-wind-vane-venv}/.misol-vane-source-commit"
```

The commit file is not present for manual installations; report the checkout
commit instead when available. The `v0.1.0` tag was temporarily moved, so
version `0.1.0` alone cannot distinguish every historical installation.

The guided setup first asks whether the vane is connected through the ADS1115,
then performs a live ADC reading and rejects an open or short fault. It scans
the selected I²C bus, displays every responding 7-bit address and
asks which ADS1115 address to use. The selected address must be one of
the detected normal 7-bit addresses (`0x03`–`0x77`), so compatible boards from
different manufacturers are supported. It then presents a numbered
pull-up resistor list (2.2, 4.7, 10 or 22 kΩ, plus a custom value) and uses the
selected value for calibration inference. It asks which A0–A3 channel carries
the supply-sense jumper, or the operator can choose `N` to skip supply sensing
and use the configured supply voltage. A1 remains the recommended default.
Setup writes the JSON calibration as
`~/.config/misol-vane/calibration.json` (or `$XDG_CONFIG_HOME/misol-vane/calibration.json`);
future `read` commands load it automatically. Set `MISOL_VANE_CALIBRATION` to
override that path, pass `--table` for another file, or use `--nominal` to
temporarily ignore it.

Setup measures the eight primary marks (N, S, E, W, NE, NW, SE and SW) and
infers the eight intermediate positions from the resistor network. Before
writing the installed file, it asks you to check those same eight measured
marks. At each mark, the configured number of readings is collected and the
median ratio is compared in code with the requested heading; a fault or
mismatch aborts installation. One transient sample may be rejected, but two
or more samples that do not decode to the requested heading fail the check.
This avoids ignoring persistent intermittent wiring faults. The eight correct checks are shown
before an explicit install confirmation.
Declining leaves any existing calibration untouched.
Use `misol-vane setup --all-positions` to measure and verify all 16 marks
without relying on inferred intermediate positions.
The eight-mark fit tries each 45° rotation of the nominal electrical pattern
and reports the best-fit offset, not a measured physical mounting angle. It
assumes each measured mark is an individual-switch position. If the fit is
poor, setup rejects it and recommends `--all-positions`. A good fit does not
prove that inferred positions are correct; measure all 16 if uncertain.
Python callers can use `calibrated_table_from_cardinals_with_rotation` to
receive both the table and the best-fit electrical offset in degrees.

The file records the UTC calibration date, I²C bus and address, vane and
supply-sensing channels, pull-up value, sample count and measured/inferred
position counts, ADC full-scale range and assumed supply voltage. Plain `read`
commands use those saved hardware settings. Its
`metadata.nominal_electrical_offset_deg` records the best-fit electrical
offset for eight-mark calibration; it is `null` when all 16 positions were
measured. This diagnostic offset is not a mounting correction and should not
be passed to `read --offset`. Older calibration files without this field remain usable.

The DFR0553 has a physical **ADDR** switch: `0x48` is the default, and
`0x49` is optional (for example, to avoid an address conflict). To change it,
power off the board, move the switch, then power it back on and rerun
`i2cdetect -y 1`. If the scan shows `49`, pass `--address 0x49` to both
`read` and `calibrate`, for example `misol-vane read --address 0x49 --supply-channel 1`.

The housing can be installed in any orientation. When using the nominal table,
`--offset` corrects the decoded heading for the installed orientation (in
degrees, added to the reading). For a directly measured table at any
orientation, use `--all-positions` with the housing in its installed orientation:

```sh
misol-vane calibrate --output vane.json --all-positions
misol-vane read --table vane.json
```

`misol-vane setup` performs the same calibration after checking the connection
and I²C address, then installs the result for the driver. The default
calibration measures the eight primary marks and infers the
in-between positions; use `--all-positions` to measure all 16. Calibration
checks separation, noise and fault margins, but cannot detect a mislabelled
position. See [Calibration and mounting](docs/hardware.md#calibration-and-mounting)
for the modes, method, checks and mounting procedure.

For a circular average of eight samples per result:

```sh
misol-vane read --average 8 --sample-interval 0.1 --interval 1 --json --count 20
```

`--sample-interval` is the delay between samples; `--interval` is the delay
between results, and `--count` counts results. Averaged JSON contains
`heading_deg`, `compass`, `good_samples` and `total_samples`. Fault samples are
excluded; `heading_deg` and `compass` are null if all samples fault or the
good headings cancel out. Without `--average`, the existing output is unchanged.

For long-running reads, `--retries 3` allows up to three retries per result
for supply faults and, separately, I²C errors or conversion timeouts. The
default is zero. `--supply-fault-retries` and `--io-fault-retries` override
the shortcut for their respective fault types, regardless of option order.
Retries wait 0.1 seconds and warn on stderr; each repeats the whole reading
or discards and restarts an incomplete average batch. The same I²C connection
is reused, so retries may not recover a wedged bus. Exhausted retries and
other ADC errors terminate the command. For systemd services, also configure
`Restart=on-failure`.

During calibration and setup verification, a supply fault automatically
restarts the current position's countdown and sampling window up to twice;
keep the vane steady. A persistent fault aborts without replacing the existing
calibration. The initial supply check is not retried.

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

The package needs Python 3.11 or newer and `smbus2`, which is installed
automatically on Linux. The installer checks an existing Python version before
running apt, and checks again after installing prerequisites. Both are pure Python (smbus2 ships only a
`py2.py3-none-any` wheel), so nothing is compiled and there is no NumPy. It
should therefore install on 32-bit and 64-bit Raspberry Pi OS alike; CI runs it
on x86-64 only. The installed package has been verified on a Pi 3B+ for I²C
detection and repeated A0 reads; the physical compass map and guided setup are
not yet validated there.

The driver's `timeout` (default 0.5 seconds) includes the initial conversion
wait and subsequent polling. A ready conversion at or after the deadline
raises `ADS1115Error`. The constructor raises `ValueError` unless the timeout
is at least one conversion period (`1 / data_rate` seconds) plus a 5 ms margin
for sleep overshoot and I2C status reads; a shorter timeout would make reads
fail on real hardware.

## Repository layout

| Path | Contents |
| --- | --- |
| `vendor/` | Link to the pinned DFRobot upstream source used as the register-map reference |
| `misol_vane/` | Python ADS1115 driver, vane decoder and the `misol-vane` CLI |
| `docs/wiring/` | SVG diagrams, generated by `python tools/make_diagrams.py` |
| `docs/hardware.md` | Electrical notes, finding the vane pair, calibration |
| `scripts/install-linux.sh` | Raspberry Pi OS/Debian prerequisite and driver installer |
| `BOM.md` | Parts and tools list |
| `tests/` | pytest suite against simulated hardware; `test_claims.py` recomputes every number in the docs |

## Development

```sh
pip install -e .[test]
python -m pytest
python -m ruff check misol_vane tests tools
python tools/make_diagrams.py   # after changing the vane table or the diagram code
```

CI runs the tests on Python 3.11 and 3.13 and checks that the committed
SVGs match the generator. Ruff checks Pyflakes rules, critical syntax errors,
mutable function defaults and useless expressions. The tests use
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

MIT. The linked DFRobot source is © DFRobot, also under the MIT licence.
