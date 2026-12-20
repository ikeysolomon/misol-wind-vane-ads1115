"""Interactive setup, calibration and calibration-file handling."""

from __future__ import annotations

import argparse
import json
import math
import os
import shlex
import stat
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional

from . import setup_display
from .ads1115 import (
    ADS1115Error,
    CONFIG_SANITY_MASK,
    CONFIG_SANITY_VALUE,
    config_sanity_matches,
)
from .cli_config import (
    PULLUP_CHOICES_OHMS, SupplyFaultError, build_parser, make_vane, parse_address, pullup_ohms,
)
from .vane import (
    CARDINAL_HEADINGS,
    DEFAULT_PULLUP_OHMS,
    NOMINAL_RESISTANCES,
    CalibrationError,
    DirectionTable,
    WindVane,
    calibrated_table,
    calibrated_table_from_cardinals_with_rotation,
    compass_point,
    divider_ratio,
    median,
)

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


def _calibration_metadata(args: argparse.Namespace, nominal_electrical_offset_deg: Optional[float]) -> dict:
    all_positions = args.all_positions
    return {
        "calibration_date": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "bus": args.bus,
        "i2c_address": args.address,
        "vane_channel": args.channel,
        "pullup_resistor_ohms": pullup_ohms(args),
        "supply_sensing_channel": args.supply_channel,
        "full_scale": args.full_scale,
        "supply_voltage": args.supply_voltage,
        "samples_per_position": args.samples,
        "positions_measured": 16 if all_positions else 8,
        "positions_inferred": 0 if all_positions else 8,
        "nominal_electrical_offset_deg": nominal_electrical_offset_deg,
    }


def _serialize_calibration(
    args: argparse.Namespace, table: DirectionTable, nominal_electrical_offset_deg: Optional[float]
) -> str:
    metadata = _calibration_metadata(args, nominal_electrical_offset_deg)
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

Keep the housing fixed in its installed orientation throughout calibration.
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


# Chosen from simulations of the original unrotated fit; see docs/hardware.md.
DEVIATION_WARNING = 0.07


def _write_results(
    out, table: DirectionTable, measured: set, pullup: float, rotation: float = 0.0
) -> List[float]:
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
        published = divider_ratio(dict(NOMINAL_RESISTANCES)[(heading + rotation) % 360.0], pullup)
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
CALIBRATION_SUPPLY_RETRIES = 2


def _direction_name(heading: float) -> str:
    return "-".join(_WORDS[letter] for letter in compass_point(heading))


def _sample_ratios(
    vane: WindVane,
    samples: int,
    out,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float] = time.monotonic,
) -> List[float]:
    attempts = 0
    while True:
        try:
            return _record_ratios(vane, samples, out, sleep, monotonic)
        except SupplyFaultError as error:
            if attempts >= CALIBRATION_SUPPLY_RETRIES:
                raise
            attempts += 1
            out.write(
                f"  Warning: {error} Retrying position "
                f"({attempts}/{CALIBRATION_SUPPLY_RETRIES}); keep the vane steady.\n"
            )
            out.flush()


def _record_ratios(
    vane: WindVane,
    samples: int,
    out,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float],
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


def confirm_setup_calibration(
    args: argparse.Namespace,
    adc,
    table: DirectionTable,
    out,
    input_fn: Callable[[str], str],
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Verify live readings at the requested headings before installing a table."""
    vane = make_vane(args, adc, table)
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


def check_setup_connection(
    args: argparse.Namespace, adc, out, err, input_fn: Callable[[str], str]
) -> bool:
    """Check the selected device and vane input before calibration."""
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
    reading = make_vane(args, adc).read()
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
    vane = make_vane(args, adc)
    if args.all_positions:
        headings = [heading for heading, _ in NOMINAL_RESISTANCES]
        intro = dict(positions="all 16 positions", inferred="")
    else:
        headings = list(CARDINAL_HEADINGS)
        intro = dict(
            positions="the 8 main marks (N, NE, E, SE, S, SW, W, NW)",
            inferred="\nThe 8 positions in between are worked out from these."
                     "\nThis assumes the 8 marks are individual-switch positions."
                     "\nIf unsure, measure all 16 with --all-positions.",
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

    rotation = 0.0
    try:
        if args.all_positions:
            table = calibrated_table(measurements, min_separation=args.min_separation)
        else:
            table, rotation = calibrated_table_from_cardinals_with_rotation(
                measurements, min_separation=args.min_separation, pullup_ohms=pullup_ohms(args))
    except ValueError as error:
        problems = error.problems if isinstance(error, CalibrationError) else [str(error)]
        out.write(f"Calibration rejected; {args.output} not written:\n")
        for problem in problems:
            out.write(f"  - {problem}\n")
        if not args.all_positions:
            out.write("Try again with --all-positions to measure every position directly.\n")
        return 1
    if not args.all_positions:
        out.write(
            f"Best-fit nominal electrical pattern offset: {rotation:g} deg "
            "(measured heading plus offset gives nominal heading).\n"
        )
    if confirm_install is not None and not confirm_install(table):
        return 1
    if interactive_setup:
        setup_display.heading(out, 5, "Install calibration")
    fitted_offset = None if args.all_positions else rotation
    _write_replacing(args.output, _serialize_calibration(args, table, fitted_offset))
    far = _write_results(out, table, set(headings), pullup_ohms(args), rotation)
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
    out.write(
        "DFR0553 address switch: 0x48 (default) or 0x49.\n"
        "ADS1115 addresses are 0x48-0x4B; other addresses require an "
        "ADS1115-compatible register device. An I2C scan does not identify devices.\n"
    )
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
        selected = parse_address(selected_text)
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


