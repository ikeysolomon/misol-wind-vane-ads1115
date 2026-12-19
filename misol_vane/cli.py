"""Custom MISOL weather-vane ADS1115 Raspberry Pi integration driver.

Use ``setup`` to detect I2C, select the ADS1115, calibrate every wind direction
and install the calibration used by this driver's ``read`` command.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shlex
import stat
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional, Sequence

from . import setup_display
from .ads1115 import (
    ADS1115,
    GAINS,
    CONFIG_SANITY_MASK,
    CONFIG_SANITY_VALUE,
    MAX_I2C_ADDRESS,
    MIN_I2C_ADDRESS,
    ADS1115Error,
    config_sanity_matches,
    scan_i2c_addresses,
)
from .vane import (
    CARDINAL_HEADINGS,
    DEFAULT_CALIBRATION_SAMPLES,
    DEFAULT_MIN_SEPARATION,
    DEFAULT_PULLUP_OHMS,
    MIN_CALIBRATION_SAMPLES,
    NOMINAL_RESISTANCES,
    CalibrationError,
    DirectionTable,
    WindVane,
    calibrated_table,
    calibrated_table_from_cardinals,
    compass_point,
    divider_ratio,
    median,
)

PULLUP_CHOICES_OHMS = (2_200.0, 4_700.0, 10_000.0, 22_000.0)


def _address(value: str) -> int:
    text = value.strip().lower()
    # i2cdetect displays two-hex-digit addresses without a 0x prefix.
    base = 16 if len(text) == 2 and not text.startswith("0x") else 0
    try:
        address = int(text, base)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value} is not a 7-bit I2C address") from error
    if not MIN_I2C_ADDRESS <= address <= MAX_I2C_ADDRESS:
        raise argparse.ArgumentTypeError(
            f"{value} is not a normal 7-bit I2C address "
            f"(0x{MIN_I2C_ADDRESS:02x}-0x{MAX_I2C_ADDRESS:02x})"
        )
    return address


def _calibration_samples(value: str) -> int:
    count = int(value)
    if count < MIN_CALIBRATION_SAMPLES:
        raise argparse.ArgumentTypeError(
            f"{count} is too few: the noise checks need at least {MIN_CALIBRATION_SAMPLES} "
            f"readings per position to see any spread "
            f"({DEFAULT_CALIBRATION_SAMPLES} is the recommended setting)")
    return count


def _setup_samples(value: str) -> int:
    count = _calibration_samples(value)
    if count < 3:
        raise argparse.ArgumentTypeError(
            f"{count} is too few for setup verification; use at least 3 readings "
            f"per position ({DEFAULT_CALIBRATION_SAMPLES} recommended)"
        )
    return count


def _positive_ratio(value: str) -> float:
    number = float(value)
    if not (math.isfinite(number) and number > 0):
        raise argparse.ArgumentTypeError(
            f"{value} would disable the check; give a finite ratio greater than 0 "
            f"(default {DEFAULT_MIN_SEPARATION:g})")
    return number


def _finite(convert: Callable[[str], float], minimum: float, inclusive: bool, what: str):
    def parse(value: str):
        number = convert(value)
        # Python ints never overflow, but math.isfinite() converts to float and can.
        finite = isinstance(number, int) or math.isfinite(number)
        ok = number >= minimum if inclusive else number > minimum
        if not (finite and ok):
            raise argparse.ArgumentTypeError(f"{value} is not {what}")
        return number
    return parse


_finite_float = _finite(float, -math.inf, False, "a finite number")

_positive_float = _finite(float, 0, False, "a finite number greater than 0")
_non_negative_float = _finite(float, 0, True, "a finite number of seconds, 0 or more")
_non_negative_int = _finite(int, 0, True, "0 (forever) or a positive whole number")


def default_calibration_path() -> Path:
    configured = os.environ.get("MISOL_VANE_CALIBRATION")
    if configured:
        return Path(configured).expanduser()
    config_home = os.environ.get("XDG_CONFIG_HOME")
    root = Path(config_home).expanduser() if config_home else Path.home() / ".config"
    return root / "misol-vane" / "calibration.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="misol-vane", description=__doc__, allow_abbrev=False
    )
    sub = parser.add_subparsers(dest="command", required=True)

    hw = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    hw.add_argument("--bus", type=int, default=1, help="I2C bus number (default 1)")
    hw.add_argument(
        "--address",
        type=_address,
        default=0x48,
        help=f"7-bit I2C address (0x{MIN_I2C_ADDRESS:02x}-0x{MAX_I2C_ADDRESS:02x}; default 0x48)",
    )
    hw.add_argument("--channel", type=int, default=0, choices=range(4), help="vane input (default A0)")
    hw.add_argument("--full-scale", type=float, default=4.096, choices=sorted(GAINS),
                    help="ADC range in volts; must exceed --supply-voltage (default 4.096 for the Pi's 3.3 V)")
    hw.add_argument("--supply-channel", type=int, choices=range(4),
                    help="input tied to the divider supply, measured on every read")

    divider = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    divider.add_argument("--supply-voltage", type=_positive_float, default=3.3,
                         help="divider supply when --supply-channel isn't used (default 3.3)")
    divider.add_argument("--pullup", type=_positive_float,
                         help=f"pull-up resistor in ohms (default {DEFAULT_PULLUP_OHMS:g})")

    read = sub.add_parser(
        "read", parents=[hw, divider], help="print vane readings", allow_abbrev=False
    )
    read.add_argument("--offset", type=_finite_float, default=0.0,
                      help="degrees added to every heading to correct the mounting")
    read.add_argument("--table", type=Path, help="calibration JSON from 'misol-vane calibrate'")
    read.add_argument("--nominal", action="store_true",
                      help="ignore the installed calibration and use the nominal table")
    read.add_argument("--interval", type=_non_negative_float, default=1.0,
                      help="seconds between readings")
    read.add_argument("--count", type=_non_negative_int, default=0,
                      help="number of readings (0 = forever)")
    read.add_argument("--json", action="store_true", help="print one JSON object per reading")

    sub.add_parser(
        "table",
        parents=[divider],
        help="print expected voltages for the nominal table",
        allow_abbrev=False,
    )

    cal = sub.add_parser(
        "calibrate",
        parents=[hw, divider],
        help="record a table for your vane",
        allow_abbrev=False,
    )
    cal.add_argument("--output", type=Path, required=True, help="where to write the JSON table")
    cal.add_argument("--samples", type=_calibration_samples, default=DEFAULT_CALIBRATION_SAMPLES,
                     help=f"readings per position; at least {MIN_CALIBRATION_SAMPLES}, "
                          f"{DEFAULT_CALIBRATION_SAMPLES} recommended (default {DEFAULT_CALIBRATION_SAMPLES})")
    cal.add_argument("--min-separation", type=_positive_ratio, default=DEFAULT_MIN_SEPARATION,
                     help=f"smallest ratio gap allowed between neighbouring positions "
                          f"(default {DEFAULT_MIN_SEPARATION:g})")
    cal.add_argument("--all-positions", action="store_true",
                     help="measure all 16 positions; by default the 8 main marks are measured "
                          "and the 8 in-between positions are inferred")

    setup = sub.add_parser(
        "setup", parents=[divider],
        help="detect the ADS1115, calibrate it, and install the driver calibration",
        allow_abbrev=False,
    )
    setup.add_argument("--bus", type=int, default=1, help="I2C bus number (default 1)")
    setup.add_argument("--channel", type=int, default=0, choices=range(4),
                       help="vane input (default A0)")
    setup.add_argument("--full-scale", type=float, default=4.096, choices=sorted(GAINS),
                       help="ADC range in volts; must exceed --supply-voltage (default 4.096)")
    setup.add_argument("--supply-channel", type=int, choices=range(4),
                       help="input tied to the divider supply, measured on every read")
    setup.add_argument("--output", type=Path, default=default_calibration_path(),
                       help=f"installed calibration file (default {default_calibration_path()})")
    setup.add_argument("--samples", type=_setup_samples, default=DEFAULT_CALIBRATION_SAMPLES,
                       help=f"readings per position; at least 3 "
                            f"(default {DEFAULT_CALIBRATION_SAMPLES})")
    setup.add_argument("--min-separation", type=_positive_ratio, default=DEFAULT_MIN_SEPARATION,
                       help=f"smallest allowed ratio gap (default {DEFAULT_MIN_SEPARATION:g})")
    setup.add_argument(
        "--all-positions",
        action="store_true",
        help="measure and verify all 16 positions instead of inferring the 8 in-between positions",
    )

    return parser


def _make_adc(args: argparse.Namespace) -> ADS1115:
    return ADS1115(bus=args.bus, address=args.address, full_scale=args.full_scale)


def _pullup(args: argparse.Namespace) -> float:
    # --pullup defaults to None so cmd_read can tell whether it was given.
    return DEFAULT_PULLUP_OHMS if args.pullup is None else args.pullup


def _make_vane(args: argparse.Namespace, adc, table: Optional[DirectionTable] = None) -> WindVane:
    return WindVane(
        adc,
        channel=args.channel,
        supply_voltage=args.supply_voltage,
        supply_channel=args.supply_channel,
        table=table or DirectionTable.from_resistances(pullup_ohms=_pullup(args)),
        offset_deg=getattr(args, "offset", 0.0),
    )


def cmd_table(args: argparse.Namespace, out) -> int:
    pullup = _pullup(args)
    out.write(f"Pull-up {pullup:g} ohm, supply {args.supply_voltage:g} V\n\n")
    out.write("|   Heading | Point | Vane resistance |  Ratio | Voltage |\n")
    out.write("|----------:|:-----:|----------------:|-------:|--------:|\n")
    for heading, ohms in NOMINAL_RESISTANCES:
        ratio = divider_ratio(ohms, pullup)
        out.write(
            f"| {heading:5.1f} deg | {compass_point(heading):>3} | {ohms:>9,.0f} ohm "
            f"| {ratio:.4f} | {ratio * args.supply_voltage:.3f} V |\n"
        )
    table = DirectionTable.from_resistances(pullup_ohms=pullup)
    out.write(
        f"\nClosest pair is {table.min_separation * args.supply_voltage * 1000:.1f} mV apart; "
        f"open circuit above {table.open_threshold * args.supply_voltage:.3f} V, "
        f"short below {table.short_threshold * args.supply_voltage:.3f} V.\n"
        f"Without --supply-channel the real supply must be within "
        f"{table.supply_tolerance * 100:.2f}% of --supply-voltage.\n"
    )
    return 0


def _option_supplied(argv: Sequence[str], option: str) -> bool:
    return any(value == option or value.startswith(option + "=") for value in argv)


def prepare_read(args: argparse.Namespace, argv: Sequence[str], err) -> bool:
    table_path = args.table
    installed = default_calibration_path()
    if table_path is None and not args.nominal and installed.is_file():
        table_path = installed
    try:
        if table_path is None:
            args._loaded_table = None
            args._table_path = None
            return True
        data = json.loads(table_path.read_text())
        table = DirectionTable.from_json(json.dumps(data))
        metadata = data.get("metadata", {}) if isinstance(data, dict) else {}
        if not isinstance(metadata, dict):
            raise ValueError("metadata must be an object")
    except (OSError, ValueError, KeyError, TypeError) as error:
        err.write(f"Can't use table {table_path}: {error!r}\n")
        return False

    settings = (
        ("bus", "bus", int),
        ("address", "i2c_address", int),
        ("channel", "vane_channel", int),
        ("supply_channel", "supply_sensing_channel", lambda value: value),
        ("full_scale", "full_scale", float),
        ("supply_voltage", "supply_voltage", float),
    )
    for attribute, key, convert in settings:
        if key in metadata and not _option_supplied(argv, "--" + attribute.replace("_", "-")):
            try:
                setattr(args, attribute, convert(metadata[key]))
            except (TypeError, ValueError) as error:
                err.write(f"Can't use table {table_path}: invalid {key}: {error}\n")
                return False
    if args.bus < 0:
        err.write(f"Can't use table {table_path}: bus must be 0 or greater\n")
        return False
    if not MIN_I2C_ADDRESS <= args.address <= MAX_I2C_ADDRESS:
        err.write(
            f"Can't use table {table_path}: i2c_address is outside "
            f"0x{MIN_I2C_ADDRESS:02x}-0x{MAX_I2C_ADDRESS:02x}\n"
        )
        return False
    if args.channel not in range(4):
        err.write(f"Can't use table {table_path}: vane_channel must be A0-A3\n")
        return False
    if args.supply_channel is not None and args.supply_channel not in range(4):
        err.write(f"Can't use table {table_path}: supply_sensing_channel must be A0-A3 or null\n")
        return False
    if args.full_scale not in GAINS:
        err.write(f"Can't use table {table_path}: full_scale is not supported\n")
        return False
    if not math.isfinite(args.supply_voltage) or args.supply_voltage <= 0:
        err.write(f"Can't use table {table_path}: supply_voltage must be finite and positive\n")
        return False
    args._loaded_table = table
    args._table_path = table_path
    if table_path == installed:
        err.write(f"Using installed calibration {table_path}\n")
    if args.pullup is not None:
        err.write("Warning: --pullup is ignored with --table; the table already reflects the fitted resistor.\n")
    return True


def cmd_read(args, adc, out, sleep: Callable[[float], None], err) -> int:
    table = args._loaded_table
    vane = _make_vane(args, adc, table)
    if args.supply_channel is None:
        tolerance = vane.table.supply_tolerance
        err.write(
            f"Warning: assuming a {args.supply_voltage:g} V supply; an error over "
            f"{tolerance * 100:.2f}% (±{tolerance * args.supply_voltage * 1000:.0f} mV) "
            "misreads headings. Jumper A1 and use --supply-channel 1.\n"
        )
    index = 0
    while args.count == 0 or index < args.count:
        reading = vane.read()
        if args.json:
            out.write(json.dumps(reading.as_dict()) + "\n")
        elif reading.fault:
            out.write(f"FAULT {reading.fault:5}  ratio {reading.ratio:.4f}  {reading.voltage:.3f} V\n")
        else:
            out.write(
                f"{reading.heading_deg:6.1f} deg {reading.compass:>3}  "
                f"ratio {reading.ratio:.4f}  {reading.voltage:.3f} V\n"
            )
        out.flush()
        index += 1
        if args.count == 0 or index < args.count:
            sleep(args.interval)
    return 0


def _write_replacing(path: Path, text: str) -> None:
    """Write via a temp file in the same directory, so a failure never leaves a partial file.

    A symlink at ``path`` is followed, so the file it points to is updated.
    """
    path = Path(os.path.realpath(path))
    tmp_name = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        ) as tmp:
            tmp_name = tmp.name
            tmp.write(text)
            tmp.flush()
            os.fsync(tmp.fileno())
        # Close the temp file before replacing it; Windows won't rename an open file.
        # mkstemp creates 0600; keep the existing file's mode, else the umask default.
        try:
            mode = stat.S_IMODE(os.stat(path).st_mode)
        except FileNotFoundError:
            umask = os.umask(0)
            os.umask(umask)
            mode = 0o666 & ~umask
        os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except BaseException:
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def _calibration_metadata(args: argparse.Namespace) -> dict:
    all_positions = args.all_positions
    return {
        "calibration_date": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "bus": args.bus,
        "i2c_address": args.address,
        "vane_channel": args.channel,
        "pullup_resistor_ohms": _pullup(args),
        "supply_sensing_channel": args.supply_channel,
        "full_scale": args.full_scale,
        "supply_voltage": args.supply_voltage,
        "samples_per_position": args.samples,
        "positions_measured": 16 if all_positions else 8,
        "positions_inferred": 0 if all_positions else 8,
    }


def _serialize_calibration(args: argparse.Namespace, table: DirectionTable) -> str:
    metadata = _calibration_metadata(args)
    data = json.loads(table.to_json())
    data["metadata"] = metadata
    return json.dumps(data, indent=2) + "\n"


CALIBRATION_INSTRUCTIONS = """\
Calibrating {positions}, {samples} readings at each.{inferred}

For each point I will ask you to simulate a gust of wind from that direction.
Use a compass to find the direction, then blow air (a fan, or a hair dryer on
cold) at the vane from that side. Keep the air steady, then press Enter: I
read the vane. After a three-second countdown, it records {samples} samples
evenly across a three-second window and saves the median for that point.

Keep the housing fixed in its installed orientation throughout calibration;
no particular mounting direction is required.
Work round in order: the checks can't detect a position recorded at the
wrong mark. If the table is rejected as too noisy, use a steadier, gentler
airflow and calibrate again.

"""

SETUP_SPLASH = """\
Custom MISOL weather-vane ADS1115 Raspberry Pi integration driver installer

This tool checks the vane's I2C connection, scans the Raspberry Pi bus,
uses your selected ADS1115 address to calibrate each wind direction, and
installs the resulting calibration for the bespoke Python driver.
"""


def _read_command(args: argparse.Namespace) -> str:
    """The ``misol-vane read`` command that uses the table just written with the same wiring."""
    defaults = build_parser().parse_args(["calibrate", "--output", str(args.output)])
    words = ["misol-vane", "read", "--table", str(args.output)]
    for option in ("bus", "address", "channel", "full_scale", "supply_channel", "supply_voltage"):
        value = getattr(args, option)
        if value != getattr(defaults, option):
            if option == "address":
                value = hex(value)
            words += ["--" + option.replace("_", "-"), f"{value:g}" if isinstance(value, float) else str(value)]
    return " ".join(shlex.quote(word) for word in words)


# Simulated: warns on ~1 % of in-tolerance builds and catches all but 3 of 122
# passing 8-mark calibrations that misdecode with +/-25 % resistor error.
DEVIATION_WARNING = 0.07


def _write_results(out, table: DirectionTable, measured: set, pullup: float) -> List[float]:
    """Compare each calibrated ratio with the published (nominal) one for this pull-up.

    Returns the measured headings that deviate by more than ``DEVIATION_WARNING``.
    """
    far = []
    out.write(
        f"\nCalibration results (published values: Argent 80422 / SparkFun SEN-15901 "
        f"resistances with a {pullup:g} ohm pull-up):\n\n"
        "|   Heading | Point | Source   | Published | Yours  | Deviation        |\n"
        "|----------:|:-----:|:---------|----------:|-------:|-----------------:|\n"
    )
    for heading, ratio in sorted(table.entries):
        published = divider_ratio(dict(NOMINAL_RESISTANCES)[heading], pullup)
        deviation = ratio - published
        source = "measured" if heading in measured else "inferred"
        if heading in measured and abs(deviation / published) > DEVIATION_WARNING:
            far.append(heading)
        change = f"{deviation:+.4f} ({deviation / published:+.1%})"
        out.write(
            f"| {heading:5.1f} deg | {compass_point(heading):>3} | {source} "
            f"|    {published:.4f} | {ratio:.4f} | {change:>16} |\n"
        )
    out.write(
        "\nRatios are the vane's share of the supply. Deviations include resistor "
        "tolerance and, without --supply-channel, any supply voltage error.\n\n"
    )
    return far


_WORDS = {"N": "north", "E": "east", "S": "south", "W": "west"}
VERIFICATION_HEADINGS = (0.0, 180.0, 90.0, 270.0, 45.0, 315.0, 135.0, 225.0)


def _direction_name(heading: float) -> str:
    return "-".join(_WORDS[letter] for letter in compass_point(heading))


def _sample_ratios(
    vane: WindVane,
    samples: int,
    out,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float] = time.monotonic,
) -> List[float]:
    out.write("  Recording in 3...")
    out.flush()
    sleep(1.0)
    out.write(" 2...")
    out.flush()
    sleep(1.0)
    out.write(" 1...\n")
    out.flush()
    sleep(1.0)
    window_start = monotonic()
    span = 3.0
    ratios = []
    for index in range(samples):
        target = window_start + (span * index / (samples - 1) if samples > 1 else 0.0)
        delay = target - monotonic()
        if delay > 0:
            sleep(delay)
        ratios.append(vane.read_ratio()[0])
    out.write(f"  Recorded {samples} samples over 3 seconds.\n")
    return ratios


def _confirm_setup_calibration(
    args: argparse.Namespace,
    adc,
    table: DirectionTable,
    out,
    input_fn: Callable[[str], str],
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    vane = _make_vane(args, adc, table)
    headings = (
        [heading for heading, _ in NOMINAL_RESISTANCES]
        if args.all_positions
        else VERIFICATION_HEADINGS
    )
    setup_display.heading(out, 4, "Verify directions")
    setup_display.progress(out, "Verification", 0, len(headings))
    for index, heading in enumerate(headings, 1):
        input_fn(
            f"Verification: rotate the vane to {_direction_name(heading)} ({heading:g} deg), "
            "then press Enter: "
        )
        ratios = _sample_ratios(vane, args.samples, out, sleep)
        bad_samples = sum(
            table.match(ratio)[0] != heading for ratio in ratios
        )
        if bad_samples > 1:
            out.write(
                f"Verification failed: Expected {_direction_name(heading)} "
                f"({heading:g} deg), so calibration was not installed; "
                f"{bad_samples} of {args.samples} readings did not decode as "
                "that heading.\n"
            )
            return False
        ratio = median(ratios)
        raw_heading, fault = table.match(ratio)
        if fault:
            out.write(
                f"Verification median: FAULT {fault}, ratio {ratio:.4f} "
                f"({args.samples} readings)\n"
            )
            out.write("Calibration was not installed because the verification failed.\n")
            return False
        if raw_heading is None:
            out.write(
                f"Verification failed: the median ratio {ratio:.4f} did not produce "
                "a heading, so calibration was not installed.\n"
            )
            return False
        out.write(
            f"Verification median: {raw_heading:.1f} deg "
            f"{compass_point(raw_heading)}, ratio {ratio:.4f} "
            f"({args.samples} readings)\n"
        )
        if raw_heading != heading:
            out.write(
                f"Expected {_direction_name(heading)} ({heading:g} deg), so calibration was "
                "not installed.\n"
            )
            return False
        setup_display.progress(out, "Verification", index, len(headings))
    answer = input_fn(
        f"All {len(headings)} verification readings matched. Install the calibration? [y/N]: "
    ).strip().lower()
    if answer in ("y", "yes"):
        setup_display.status(out, "Verification complete")
        return True
    out.write("Calibration was not installed. Recheck the vane marks and run setup again.\n")
    return False


def _check_setup_connection(
    args: argparse.Namespace, adc, out, err, input_fn: Callable[[str], str]
) -> bool:
    config = adc.read_config_register()
    if not config_sanity_matches(config):
        err.write(
            f"Warning: ADS1115 config sanity check at 0x{args.address:02x}: "
            f"0x{config:04x} does not contain 0x{CONFIG_SANITY_VALUE:04x} "
            f"under mask 0x{CONFIG_SANITY_MASK:04x}.\n"
        )
        answer = input_fn(
            "Continue with this register-compatible device anyway? [y/N]: "
        ).strip().lower()
        if answer not in ("y", "yes"):
            err.write("Setup stopped before writing the selected device.\n")
            return False
    reading = _make_vane(args, adc).read()
    if reading.fault:
        err.write(
            f"Connection check failed: ADS1115 A{args.channel} reports a {reading.fault} "
            f"fault (ratio {reading.ratio:.4f}). Check the vane wiring before calibration.\n"
        )
        return False
    out.write(
        f"Connection check passed on bus {args.bus}, 0x{args.address:02x}, "
        f"A{args.channel} (ratio {reading.ratio:.4f}).\n"
    )
    return True


def cmd_calibrate(
    args,
    adc,
    out,
    input_fn: Callable[[str], str],
    sleep: Callable[[float], None] = time.sleep,
    confirm_install: Optional[Callable[[DirectionTable], bool]] = None,
) -> int:
    # Ratios are captured against the real hardware, so the pull-up value only
    # matters for the out-of-range warning below.
    vane = _make_vane(args, adc)
    if args.all_positions:
        headings = [heading for heading, _ in NOMINAL_RESISTANCES]
        intro = dict(positions="all 16 positions", inferred="")
    else:
        headings = list(CARDINAL_HEADINGS)
        intro = dict(
            positions="the 8 main marks (N, NE, E, SE, S, SW, W, NW)",
            inferred="\nThe 8 positions in between are worked out from these."
                     "\nTo measure all 16 instead, use --all-positions.",
        )
    interactive_setup = args.command == "setup"
    if interactive_setup:
        setup_display.heading(out, 3, "Measure directions")
        setup_display.progress(out, "Calibration", 0, len(headings))
    out.write(CALIBRATION_INSTRUCTIONS.format(samples=args.samples, **intro))
    out.flush()
    measurements = []
    for index, heading in enumerate(headings, 1):
        input_fn(f"Simulate a gust of wind from the {_direction_name(heading)} ({heading:g} deg). "
            "Keep it steady and press Enter: ")
        ratios = _sample_ratios(vane, args.samples, out, sleep)
        mid = median(ratios)
        expected, fault = vane.table.match(mid)
        note = "" if expected == heading else f"  (nominal table says {'fault' if fault else expected})"
        out.write(f"  {heading:5.1f} deg ratio {mid:.4f}{note}\n")
        measurements.append((heading, ratios))
        if interactive_setup:
            setup_display.progress(out, "Calibration", index, len(headings))

    try:
        if args.all_positions:
            table = calibrated_table(measurements, min_separation=args.min_separation)
        else:
            table = calibrated_table_from_cardinals(
                measurements, min_separation=args.min_separation, pullup_ohms=_pullup(args))
    except ValueError as error:
        # Includes CalibrationError; a plain ValueError means a ratio outside 0-1
        # (an open circuit or short during calibration).
        problems = error.problems if isinstance(error, CalibrationError) else [str(error)]
        out.write(f"Calibration rejected; {args.output} not written:\n")
        for problem in problems:
            out.write(f"  - {problem}\n")
        return 1
    if confirm_install is not None and not confirm_install(table):
        return 1
    if interactive_setup:
        setup_display.heading(out, 5, "Install calibration")
    _write_replacing(args.output, _serialize_calibration(args, table))
    far = _write_results(out, table, set(headings), _pullup(args))
    if far and not args.all_positions:
        marks = ", ".join(f"{compass_point(h)} ({h:g})" for h in far)
        out.write(
            f"WARNING: {marks} differ from the published values by more than "
            f"{DEVIATION_WARNING:.0%}. The in-between positions are inferred assuming your\n"
            "vane is close to the published table, so they may be wrong. Recalibrate with\n"
            "--all-positions to measure all 16 positions.\n\n"
        )
    out.write(
        f"Wrote {args.output}. Closest pair is {table.min_separation:.4f} apart in ratio.\n"
        f"Read headings with it:\n  {_read_command(args)}\n"
        "Turn the vane to a few known marks and check the headings it prints.\n"
    )
    return 0


def cmd_setup(
    args: argparse.Namespace,
    out,
    input_fn: Callable[[str], str],
    address_scanner: Callable[[int], List[int]],
    err,
) -> bool:
    out.write(SETUP_SPLASH + "\n")
    setup_display.heading(out, 1, "Connect and configure")
    answer = input_fn(
        "Have you connected the weather vane through the ADS1115 on the I2C bus? [y/N]: "
    ).strip().lower()
    if answer not in ("y", "yes"):
        err.write("Setup stopped. Connect and power the ADS1115, then run this command again.\n")
        return False

    try:
        addresses = address_scanner(args.bus)
    except (ADS1115Error, OSError) as error:
        err.write(f"Can't scan I2C bus {args.bus}: {error}\n")
        return False
    out.write(f"Available I2C addresses on bus {args.bus}: ")
    out.write(", ".join(f"0x{address:02x}" for address in addresses) if addresses else "none")
    out.write("\n")
    if not addresses:
        err.write("No I2C devices answered; check power, wiring, and that I2C is enabled.\n")
        return False
    setup_display.status(out, "I2C scan complete")

    suggested_address = addresses[0] if len(addresses) == 1 else None
    prompt = (
        f"What is the ADS1115 I2C address [0x{suggested_address:02x}]? "
        if suggested_address is not None
        else "What is the ADS1115 I2C address? "
    )
    selected_text = input_fn(prompt).strip()
    if not selected_text and suggested_address is not None:
        selected_text = f"0x{suggested_address:02x}"
    try:
        selected = _address(selected_text)
    except (ValueError, argparse.ArgumentTypeError) as error:
        err.write(f"Invalid I2C address: {error}\n")
        return False
    if selected not in addresses:
        err.write(
            f"0x{selected:02x} did not answer on bus {args.bus}; choose one of the detected addresses.\n"
        )
        return False
    args.address = selected

    _select_setup_pullup(args, out, input_fn)
    _select_setup_supply_channel(args, out, input_fn)

    try:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        if args.output.is_dir():
            raise IsADirectoryError(f"{args.output} is a directory")
        with tempfile.TemporaryFile(dir=Path(os.path.realpath(args.output)).parent):
            pass
    except OSError as error:
        err.write(f"Can't install calibration at {args.output}: {error}\n")
        return False
    return True


def _select_setup_pullup(args: argparse.Namespace, out, input_fn: Callable[[str], str]) -> None:
    out.write("\nSelect the pull-up resistor fitted to the vane input:\n")
    for number, ohms in enumerate(PULLUP_CHOICES_OHMS, 1):
        default = " (default)" if ohms == DEFAULT_PULLUP_OHMS else ""
        out.write(f"  {number}. {ohms / 1000:g} kOhm{default}\n")
    custom_choice = len(PULLUP_CHOICES_OHMS) + 1
    out.write(f"  {custom_choice}. Custom value\n")
    while True:
        selection = input_fn("Pull-up resistor number [2]: ").strip()
        if not selection:
            choice = 2
        else:
            try:
                choice = int(selection)
            except ValueError:
                choice = 0
        if 1 <= choice <= len(PULLUP_CHOICES_OHMS):
            args.pullup = PULLUP_CHOICES_OHMS[choice - 1]
            out.write(f"Using pull-up {args.pullup / 1000:g} kOhm in calibration calculations.\n")
            break
        if choice == custom_choice:
            custom = input_fn("Pull-up resistor value in kOhm: ").strip()
            try:
                kohms = float(custom)
            except ValueError:
                kohms = 0.0
            if math.isfinite(kohms) and kohms > 0:
                args.pullup = kohms * 1000.0
                out.write(
                    f"Using pull-up {args.pullup / 1000:g} kOhm in calibration calculations.\n"
                )
                break
            out.write("Enter a finite pull-up value greater than 0 kOhm.\n")
            continue
        out.write(f"Choose a number from 1 to {custom_choice}.\n")


def _select_setup_supply_channel(
    args: argparse.Namespace, out, input_fn: Callable[[str], str]
) -> None:
    out.write(f"\nWhich ADS1115 channel carries the supply-sense jumper? "
              f"(A{args.channel} is the vane input)\n")
    for channel in range(4):
        status = " (vane input; unavailable)" if channel == args.channel else ""
        out.write(f"  {channel}. A{channel}{status}\n")
    out.write("  N. None / skip (assume --supply-voltage)\n")
    available = [channel for channel in range(4) if channel != args.channel]
    suggested = args.supply_channel if args.supply_channel in available else (
        1 if 1 in available else available[0]
    )
    while True:
        selection = input_fn(
            f"Supply-sense jumper channel [A{suggested}, or N to skip]: "
        ).strip().upper()
        if not selection:
            channel = suggested
        elif selection in ("N", "NONE", "NO", "SKIP", "-"):
            args.supply_channel = None
            out.write(
                f"Supply sensing disabled; assuming {args.supply_voltage:g} V for calibration "
                "and subsequent reads.\n"
            )
            break
        else:
            selection = selection.removeprefix("A")
            try:
                channel = int(selection)
            except ValueError:
                channel = -1
        if channel in available:
            args.supply_channel = channel
            out.write(f"Using A{channel} to measure the divider supply.\n")
            break
        out.write(f"Choose one of {', '.join(f'A{value}' for value in available)}.\n")


def main(
    argv: Optional[Sequence[str]] = None,
    adc_factory: Callable[[argparse.Namespace], object] = _make_adc,
    out=None,
    input_fn: Callable[[str], str] = input,
    sleep: Callable[[float], None] = time.sleep,
    err=None,
    address_scanner: Callable[[int], List[int]] = scan_i2c_addresses,
) -> int:
    out = out or sys.stdout
    err = err or sys.stderr
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if args.command == "table":
        return cmd_table(args, out)
    if args.command == "read" and not prepare_read(args, raw_argv, err):
        return 2
    if args.supply_channel == args.channel:
        parser.error("--supply-channel must differ from --channel")
    if args.full_scale <= args.supply_voltage:
        parser.error(
            f"--full-scale {args.full_scale:g} must exceed --supply-voltage {args.supply_voltage:g}; "
            "otherwise the ADC clips"
        )

    if args.command == "setup":
        try:
            if not cmd_setup(args, out, input_fn, address_scanner, err):
                return 1
        except KeyboardInterrupt:
            return 130
        except EOFError:
            err.write("Input closed before setup finished; nothing written.\n")
            return 1

    if args.command == "calibrate":
        # Fail now rather than after the whole 16-position procedure. Probe the
        # real target directory with an anonymous temp file, leaving the output untouched.
        try:
            if args.output.is_dir():
                raise IsADirectoryError(f"{args.output} is a directory")
            with tempfile.TemporaryFile(dir=Path(os.path.realpath(args.output)).parent):
                pass
        except OSError as error:
            err.write(f"Can't write {args.output}: {error}\n")
            return 1

    try:
        adc = adc_factory(args)
    except (ADS1115Error, OSError) as error:
        err.write(f"Can't open the ADC: {error}\n")
        if args.command == "setup":
            setup_display.error_hint(
                out, err,
                "Check the selected bus and address, I2C permissions, power and wiring.",
            )
        return 1
    try:
        if args.command == "read":
            return cmd_read(args, adc, out, sleep, err)
        if args.command == "setup":
            setup_display.heading(out, 2, "Check connection")
        if args.command == "setup" and not _check_setup_connection(
            args, adc, out, err, input_fn
        ):
            return 1
        if args.command == "setup":
            setup_display.status(out, "Vane connection checked")
        confirm_install = (
            (lambda table: _confirm_setup_calibration(args, adc, table, out, input_fn, sleep))
            if args.command == "setup"
            else None
        )
        result = cmd_calibrate(args, adc, out, input_fn, sleep, confirm_install)
        if result == 0 and args.command == "setup":
            out.write(f"Installed calibration for the driver at {args.output}\n")
            setup_display.status(out, "Setup complete")
        return result
    except KeyboardInterrupt:
        return 130
    except RecursionError:
        raise
    except EOFError:
        err.write("Input closed before calibration finished; nothing written.\n")
        return 1
    except BrokenPipeError:
        # The reader of our output (e.g. `| head`) went away; that's a normal stop.
        # Point stdout at /dev/null so the flush at interpreter exit can't fail again.
        if out is sys.stdout:
            try:
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            except (OSError, ValueError):
                pass
        return 0
    except (ADS1115Error, OSError, RuntimeError) as error:
        err.write(f"Error: {error}\n")
        return 1
    finally:
        close = getattr(adc, "close", None)
        if close is not None:
            close()


if __name__ == "__main__":
    sys.exit(main())
