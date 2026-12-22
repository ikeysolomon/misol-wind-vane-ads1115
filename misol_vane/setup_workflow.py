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
from typing import Callable, Literal

from . import __version__, setup_display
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
    DEFAULT_MIN_SEPARATION,
    DEFAULT_PULLUP_OHMS,
    NOMINAL_RESISTANCES,
    NOISE_FRACTION,
    OUTER_FRACTION,
    CalibrationError,
    DirectionTable,
    MarkEvidence,
    RotationEstimate,
    WindVane,
    calibration_transient_budget,
    calibrated_table,
    compass_point,
    check_calibration_capture_noise,
    check_calibration_faults,
    divider_ratio,
    full_table_nominal_rotation,
    mark_evidence,
    median,
    rotation_estimate,
    table_from_measured_marks,
)
from .declination import detect_declination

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


def _calibration_metadata(
    args: argparse.Namespace, nominal_electrical_offset_deg: float | None,
    inferred_primary: set[float], vote: RotationEstimate | None = None,
    inferred_from_marks: bool = False,
) -> dict:
    all_positions = args.all_positions
    metadata = {
        "calibration_date": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "bus": args.bus,
        "i2c_address": args.address,
        "vane_channel": args.channel,
        "pullup_resistor_ohms": pullup_ohms(args),
        "supply_sensing_channel": args.supply_channel,
        "full_scale": args.full_scale,
        "supply_voltage": args.supply_voltage,
        "samples_per_position": args.samples,
        "noise_transient_budget_per_position": calibration_transient_budget(args.samples),
        "positions_measured": (16 if all_positions else 8) - len(inferred_primary),
        "positions_inferred": (0 if all_positions else 8) + len(inferred_primary),
        "model_inferred_primary_headings_deg": sorted(inferred_primary),
        "nominal_electrical_offset_deg": nominal_electrical_offset_deg,
        "live_verification": (
            "passed" if args.command == "setup" and getattr(args, "verify", False) else "not_performed"
        ),
    }
    if inferred_from_marks:
        metadata["table_source"] = "measured_marks_inferred_between"
    if vote is not None and vote.rotation is not None:
        metadata["table_source"] = "published_rotated"
        metadata["rotation_estimate"] = {
            "rotation_deg": vote.rotation,
            "standard_error_deg": None if vote.standard_error is None else round(vote.standard_error, 2),
            "marks_spread_deg": None if vote.spread is None else round(vote.spread, 2),
            "agreeing_marks": vote.agreeing,
            "marks": len(vote.marks),
            "disagreeing_headings_deg": list(vote.disagreeing),
            "earlier_samples_used": getattr(args, "earlier_samples_used", 0),
            "marks_detail": [
                {"heading_deg": m.heading, "samples": m.samples,
                 "rotation_deg": None if m.centre is None else round(m.centre, 1)}
                for m in vote.marks
            ],
        }
    declination = getattr(args, "applied_declination", None)
    if declination is not None:
        metadata["declination_deg"] = declination
        metadata["declination_source"] = getattr(args, "declination_source", "user")
    return metadata


def _serialize_calibration(
    args: argparse.Namespace, table: DirectionTable, nominal_electrical_offset_deg: float | None,
    inferred_primary: set[float] | None = None,
    samples_used: dict[float, int] | None = None,
    samples_recorded: dict[float, int] | None = None,
    vote: RotationEstimate | None = None,
    inferred_from_marks: bool = False,
) -> str:
    metadata = _calibration_metadata(
        args, nominal_electrical_offset_deg, inferred_primary or set(), vote, inferred_from_marks,
    )
    data = json.loads(table.to_json())
    data["metadata"] = metadata
    if samples_used is not None and samples_recorded is not None:
        metadata["samples_used_by_heading"] = {f"{h:g}": count for h, count in samples_used.items()}
        metadata["samples_recorded_by_heading"] = {f"{h:g}": count for h, count in samples_recorded.items()}
        metadata["noise_transient_budgets_by_heading"] = {
            f"{h:g}": calibration_transient_budget(count) for h, count in samples_used.items()
        }
    return json.dumps(data, indent=2) + "\n"


CALIBRATION_INSTRUCTIONS = """\
Calibrating {positions}, {samples} readings at each.{inferred}

For each point, find the direction with a compass. Blow steady air from that
side, or gently hold the vane's pointer facing that direction without moving
the housing or forcing the mechanism. Press Enter when it is steady. After a
three-second countdown, {samples} samples are taken over five seconds. A very
unstable capture may be sampled once more before moving on.

Keep the housing in its installed orientation and work round in order; the
checks can't detect a position recorded at the wrong mark. If the table is
rejected, you can retry selected positions with steadier, gentler airflow.

"""

SETUP_SPLASH = """\
Custom MISOL weather-vane ADS1115 Raspberry Pi integration driver installer
Version {version}

This tool checks the vane connection, scans the I2C bus, calibrates each wind
direction through the ADS1115 you select, and installs the calibration.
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


def _write_vote(out, vote: RotationEstimate) -> None:
    out.write("\nThe samples at each mark point to a rotation of the published table:\n\n")
    out.write("|   Mark | Point | Samples | Rotation | Agrees |\n")
    out.write("|-------:|:-----:|--------:|---------:|:------:|\n")
    for mark in vote.marks:
        rotation = "no match" if mark.centre is None else f"{mark.centre:.1f} deg"
        out.write(
            f"| {mark.heading:4.0f}   | {compass_point(mark.heading):>3}   | {mark.samples:7d} "
            f"| {rotation:>8} | {'yes' if mark.agrees else 'no':^6} |\n"
        )
    if vote.rotation is not None:
        out.write(
            f"\nRotation {vote.rotation:g} deg (standard error {vote.standard_error:.1f} deg, "
            f"marks spread {vote.spread:.1f} deg): {vote.agreeing} of {len(vote.marks)} marks agree.\n"
        )
        if vote.disagreeing:
            names = ", ".join(f"{compass_point(h)} ({h:g})" for h in vote.disagreeing)
            out.write(f"Disagreeing marks, not used: {names}.\n")
        if vote.scattered:
            out.write(
                f"Warning: the marks are scattered by about {vote.spread:.0f} deg, so headings may be off "
                "by about that much. Setting the compass marks more carefully gives a tighter result.\n"
            )
    else:
        out.write(f"\nBest agreement: {vote.agreeing} of {len(vote.marks)} marks.\n")


EVIDENCE_FILE_NAME = "setup-evidence.json"
EVIDENCE_MAX_AGE_DAYS = 7


def _evidence_key(args: argparse.Namespace) -> dict:
    return {
        "bus": args.bus, "address": args.address, "channel": args.channel,
        "supply_channel": args.supply_channel, "pullup_ohms": pullup_ohms(args),
    }


def _load_evidence(path: Path, args: argparse.Namespace) -> tuple[dict[float, MarkEvidence], str | None]:
    """Evidence kept from earlier attempts, and the date it was last updated, if usable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("version") != 1 or data.get("key") != _evidence_key(args):
            return {}, None
        updated = datetime.fromisoformat(data["updated"])
        if (datetime.now(timezone.utc) - updated).days > EVIDENCE_MAX_AGE_DAYS:
            return {}, None
        evidence = {
            float(heading): MarkEvidence.from_dict(float(heading), item)
            for heading, item in data["marks"].items()
        }
        if sorted(evidence) != list(CARDINAL_HEADINGS):
            return {}, None
        return evidence, updated.date().isoformat()
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, None


def _save_evidence(path: Path, args: argparse.Namespace, evidence: dict[float, MarkEvidence]) -> None:
    data = {
        "version": 1,
        "updated": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "key": _evidence_key(args),
        "marks": {f"{h:g}": item.to_dict() for h, item in sorted(evidence.items())},
    }
    try:
        _write_replacing(path, json.dumps(data, indent=2) + "\n")
    except OSError:
        # Keeping evidence is a convenience; never let it stop setup.
        pass


def _forget_evidence(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _write_results(
    out, table: DirectionTable, measured: set, pullup: float, rotation: float | None = 0.0
) -> list[float]:
    """Compare each calibrated ratio with the published (nominal) one for this pull-up.

    Returns the measured headings that deviate by more than ``DEVIATION_WARNING``.
    """
    far = []
    out.write(
        f"\nCalibration results (published values: Argent 80422 / SparkFun SEN-15901 "
        f"resistances with a {pullup:g} ohm pull-up"
        f"{'; unrotated reference' if rotation is None else ''}):\n\n"
        "|   Heading | Point | Source   | Published | Yours  | Deviation        |\n"
        "|----------:|:-----:|:---------|----------:|-------:|-----------------:|\n"
    )
    for heading, ratio in sorted(table.entries):
        published = divider_ratio(dict(NOMINAL_RESISTANCES)[(heading + (rotation or 0)) % 360.0], pullup)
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


def _warn_calibration_transients(
    measurements: list[tuple[float, list[float]]], table: DirectionTable, out,
) -> None:
    ordered = sorted(table.entries, key=lambda entry: entry[1])
    indices = {heading: index for index, (heading, _) in enumerate(ordered)}
    for heading, samples in measurements:
        index = indices[heading]
        mid = ordered[index][1]
        lower = (mid - NOISE_FRACTION * (mid - ordered[index - 1][1]) if index
                 else mid - OUTER_FRACTION * (mid - table.short_threshold))
        upper = (mid + NOISE_FRACTION * (ordered[index + 1][1] - mid)
                 if index + 1 < len(ordered)
                 else mid + OUTER_FRACTION * (table.open_threshold - mid))
        count = sum(sample < lower or sample > upper for sample in samples)
        if count:
            out.write(
                f"Warning: {compass_point(heading)} ({heading:g}): {count} of {len(samples)} "
                "readings exceeded the noise margin; check movement and wiring.\n"
            )


def _retry_selection(
    error: ValueError, headings: list[float], input_fn: Callable[[str], str], out,
    model_suggestions: set[float] | None = None,
    inference: tuple[float, float, float] | None = None,
    allow_keep: bool = False,
    model_errors: dict[float, float] | None = None,
    allow_measured: bool = False,
) -> list[float] | Literal["infer", "keep", "all", "measured"]:
    available = set(headings)
    can_complete_all = available == set(CARDINAL_HEADINGS)
    suggested = set()
    if isinstance(error, CalibrationError):
        def measured_sources(heading: float) -> set[float]:
            heading %= 360.0
            if heading in available:
                return {heading}
            if len(headings) == len(CARDINAL_HEADINGS):
                lower = (heading // 45.0) * 45.0
                return {lower, (lower + 45.0) % 360.0}
            return set()

        model_narrowed = False
        if error.separation_pairs:
            for first, second in error.separation_pairs:
                sources = measured_sources(first) | measured_sources(second)
                if inference is not None and inference[0] in sources:
                    suggested.add(inference[0])
                    model_narrowed = True
                elif inference is not None and model_errors and len(sources) > 1:
                    ranked = sorted(sources, key=lambda h: model_errors[h], reverse=True)
                    if (model_errors[ranked[0]] >= 0.01
                            and model_errors[ranked[0]] >= 2 * model_errors[ranked[1]]):
                        suggested.add(ranked[0])
                        model_narrowed = True
                    else:
                        suggested.update(sources)
                else:
                    suggested.update(sources)
        else:
            for heading in error.headings:
                suggested.update(measured_sources(heading))
        if model_narrowed:
            out.write("The nominal model narrows a close pair; this is not proof of error.\n")
    if not suggested and model_suggestions:
        suggested.update(model_suggestions)
        out.write("The nominal model suggests checking these positions; this is not proof of error.\n")
    if suggested:
        labels = ", ".join(f"{compass_point(h)} ({h:g})" for h in headings if h in suggested)
        out.write(f"Suggested positions to remeasure: {labels}.\n")
    else:
        out.write("The checks could not identify specific positions; choose which to remeasure.\n")
    out.write("Other measurements remain in memory. You can retry repeatedly.\n")
    out.write("Enter compass points or degrees separated by commas.\n")
    if inference is not None:
        heading, ratio, rotation = inference
        out.write(
            f"Model inference available for {compass_point(heading)} ({heading:g}): "
            f"estimated ratio {ratio:.4f}, nominal offset {rotation:g} deg.\n"
            "This is not a measurement; its noise and actual direction are unknown. "
            "Independently verify all 16 headings before relying on the table.\n"
        )
    if allow_keep:
        out.write("The measured table passes the checks; enter 'keep' to use it without inference.\n")
    if can_complete_all:
        out.write(
            "Enter 'all' to measure the eight remaining directions without repeating these eight. "
            "Conflicting readings may still need a retry.\n"
        )
    if allow_measured:
        out.write(
            "Most marks match no published position, so this vane is probably not the published type. "
            "Enter 'measured' to build the table from your 8 measured marks; the other 8 positions are "
            "inferred from them (each is its two neighbouring switches in parallel), not measured.\n"
        )
    while True:
        choices = ["'suggested'"]
        if can_complete_all:
            choices.append("'all'")
        if allow_measured:
            choices.append("'measured'")
        if inference:
            choices.append("'infer'")
        if allow_keep:
            choices.append("'keep'")
        choices.append("Enter to cancel")
        answer = input_fn(f"Positions to retry ({', '.join(choices)}): ").strip()
        if not answer:
            return []
        if answer.lower() == "infer" and inference is not None:
            return "infer"
        if answer.lower() == "keep" and allow_keep:
            return "keep"
        if answer.lower() == "all" and can_complete_all:
            return "all"
        if answer.lower() == "measured" and allow_measured:
            return "measured"
        if answer.lower() == "suggested" and suggested:
            return [heading for heading in headings if heading in suggested]
        selected = set()
        names = {compass_point(heading): heading for heading in headings}
        for part in answer.split(","):
            token = part.strip().upper()
            if token in names:
                selected.add(names[token])
                continue
            try:
                heading = float(token)
            except ValueError:
                break
            if heading not in available:
                break
            selected.add(heading)
        else:
            if selected:
                return [heading for heading in headings if heading in selected]
        out.write("Choose measured positions, for example N,NE or 0,45.\n")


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
) -> list[float]:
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
) -> list[float]:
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
    span = 5.0
    ratios = []
    for index in range(samples):
        target = window_start + (span * index / (samples - 1) if samples > 1 else 0.0)
        delay = target - monotonic()
        if delay > 0:
            sleep(delay)
        ratios.append(vane.read_ratio()[0])
    out.write(f"  Recorded {samples} samples over {span:g} seconds.\n")
    return ratios


def _heading_distance(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _is_requested(table_heading: float | None, requested: float) -> bool:
    """Whether a decoded table heading is the position for the requested direction.

    A table rotated by a fraction of a step has no entry exactly at the
    requested heading, so any entry within half a 22.5 degree step counts.
    """
    return table_heading is not None and _heading_distance(table_heading, requested) <= 11.25 + 1e-9


def confirm_setup_installation(out, input_fn: Callable[[str], str]) -> bool:
    out.write(
        "Calibration checks passed. Headings are not independently verified; "
        "check them before relying on the table.\n"
    )
    if input_fn("Install the calibration? [y/N]: ").strip().lower() in ("y", "yes"):
        return True
    out.write("Calibration not installed.\n")
    return False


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
    budget = args.samples // 4
    out.write(
        f"Verification permits up to {budget} of {args.samples} readings "
        "to decode differently; the median must match and no reading may report a fault.\n"
        "Use the same marked wind direction as calibration; keep the housing fixed.\n"
    )
    setup_display.progress(out, "Verification", 0, len(headings))
    for index, heading in enumerate(headings, 1):
        nearest_heading, expected_ratio = min(
            table.entries, key=lambda entry: _heading_distance(entry[0], heading)
        )
        while True:
            input_fn(
                f"Verification: point the vane into wind from the {_direction_name(heading)} ({heading:g} deg), "
                "then press Enter: "
            )
            ratios = _sample_ratios(vane, args.samples, out, sleep)
            matches = [table.match(ratio) for ratio in ratios]
            bad_samples = sum(not _is_requested(raw, heading) for raw, _ in matches)
            fault_samples = sum(fault is not None for _, fault in matches)
            ratio = median(ratios)
            raw_heading, fault = table.match(ratio)
            if bad_samples > budget or fault_samples:
                out.write(
                    f"Verification failed: {bad_samples} of {args.samples} readings did not "
                    f"decode as {_direction_name(heading)} ({heading:g} deg).\n"
                )
                if fault_samples:
                    out.write(f"  {fault_samples} of these readings reported a short or open fault.\n")
                if fault is None and raw_heading is not None:
                    out.write(
                        f"  Verification median: {raw_heading:g} deg {compass_point(raw_heading)}, "
                        f"ratio {ratio:.4f}.\n"
                    )
                else:
                    out.write(f"  Verification median: ratio {ratio:.4f}, fault {fault}.\n")
            elif fault or raw_heading is None:
                out.write(f"Verification failed: median ratio {ratio:.4f} has fault {fault}.\n")
            else:
                out.write(
                    f"Verification median: {raw_heading:.1f} deg "
                    f"{compass_point(raw_heading)}, ratio {ratio:.4f} "
                    f"({args.samples} readings)\n"
                )
                if _is_requested(raw_heading, heading):
                    if bad_samples:
                        out.write(
                            f"  Warning: {bad_samples} of {args.samples} readings decoded differently; "
                            "check for vane movement or wiring noise.\n"
                        )
                    break
                out.write(f"Expected {_direction_name(heading)} ({heading:g} deg).\n")
            out.write(
                f"  {compass_point(heading)} calibration ratio {expected_ratio:.4f} "
                f"(position at {nearest_heading:g} deg); "
                f"verification sample range {min(ratios):.4f} to {max(ratios):.4f}.\n"
            )
            answer = input_fn("Retry this verification position? [y/N]: ").strip().lower()
            if answer not in ("y", "yes"):
                out.write("Calibration was not installed because verification failed.\n")
                return False
        setup_display.progress(out, "Verification", index, len(headings))
    answer = input_fn(
        f"All {len(headings)} verification medians matched. Install the calibration? [y/N]: "
    ).strip().lower()
    if answer in ("y", "yes"):
        setup_display.status(out, "Verification complete")
        return True
    out.write("Calibration not installed. Check the vane marks and run setup again.\n")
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
            err.write("Setup stopped; the device was not written to.\n")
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
    confirm_install: Callable[[DirectionTable], bool] | None = None,
) -> int:
    vane = make_vane(args, adc)
    if args.all_positions:
        headings = [heading for heading, _ in NOMINAL_RESISTANCES]
        intro = dict(positions="all 16 positions", inferred="")
    else:
        headings = list(CARDINAL_HEADINGS)
        intro = dict(
            positions="the 8 main marks (N, NE, E, SE, S, SW, W, NW)",
            inferred="\nFrom these, setup finds how far this vane's resistor ladder is rotated"
                     "\nfrom the published one and installs the published table rotated to match."
                     "\nEvery reading counts, including from earlier attempts, so a mark that sits"
                     "\nbetween two positions still points to the right rotation."
                     "\nIf your vane is not the published type, setup offers to build the table from"
                     "\nthese 8 marks instead, or you can measure all 16 with --all-positions.",
        )
    interactive_setup = args.command == "setup"
    if interactive_setup:
        setup_display.heading(out, 3, "Measure directions", 5 if args.verify else 4)
        setup_display.progress(out, "Calibration", 0, len(headings))
    else:
        out.write(f"misol-vane {__version__}\n")
    out.write(CALIBRATION_INSTRUCTIONS.format(samples=args.samples, **intro))
    budget = calibration_transient_budget(args.samples)
    if budget and args.all_positions:
        out.write(
            f"Noise bounds allow up to {budget} transient sample(s) per position "
            "(37.5% maximum). Each capture's samples count toward its median; "
            "all captures count toward fault checks.\n"
        )
        out.write("\n")
    out.flush()
    measurements: dict[float, list[float]] = {}
    captures: dict[float, list[list[float]]] = {}
    inferred_primary: set[float] = set()

    def measure(heading: float) -> bool:
        input_fn(f"Point the vane into wind from the {_direction_name(heading)} ({heading:g} deg). "
            "Keep it steady and press Enter: ")
        first_mid = None
        automatic = False
        while True:
            ratios = _sample_ratios(vane, args.samples, out, sleep)
            mid = median(ratios)
            expected, fault = vane.table.match(mid)
            note = "" if expected == heading else f"  (unrotated nominal reference: {'fault' if fault else expected})"
            out.write(f"  {heading:5.1f} deg ratio {mid:.4f}{note}\n")
            out.write(f"  Sample range: {min(ratios):.4f} to {max(ratios):.4f}.\n")
            if max(ratios) - min(ratios) > 0.02:
                out.write(
                    "  Warning: readings varied substantially. Check that the pointer is steady "
                    "and the wiring is secure.\n"
                )
            previous = captures.setdefault(heading, [])
            if previous:
                tolerance = min(DEFAULT_MIN_SEPARATION, args.min_separation) / 4
                earlier = [sample for capture in previous for sample in capture]
                compatible = [sample for sample in earlier if abs(sample - mid) <= tolerance]
                excluded = len(earlier) - len(compatible)
                if args.all_positions:
                    out.write(
                        f"  Combined {len(compatible)} compatible earlier sample(s) with this capture; "
                        f"{excluded} earlier sample(s) differ and are excluded from the median and noise bounds. "
                        "All captures are still checked for short/open faults.\n"
                    )
            else:
                compatible = []
            previous.append(ratios)
            measurements[heading] = ratios + compatible
            retained = sorted(ratios, key=lambda value: abs(value - mid))[:len(ratios) - budget]
            # Eight-position mode keeps every sample: a pointer hunting between two
            # positions is information about the rotation, not something to retake.
            if (args.all_positions and not automatic and args.samples >= 20
                    and max(retained) - min(retained) > 0.02):
                out.write(
                    "  Readings remain unstable after the transient allowance. "
                    "Taking one more capture now; keep this position steady.\n"
                )
                out.flush()
                first_mid = mid
                automatic = True
                continue
            if automatic and first_mid is not None and abs(mid - first_mid) > args.min_separation:
                while True:
                    answer = input_fn(
                        f"  Captures disagree at {compass_point(heading)} ({heading:g}): "
                        f"{first_mid:.4f} then {mid:.4f}. Re-align and hold the pointer steady. "
                        "Press Enter to remeasure now, type 'keep' to keep the latest, "
                        "or 'cancel' to stop: "
                    ).strip().lower()
                    if not answer or answer == "r":
                        automatic = False
                        break
                    if answer == "keep":
                        out.write("  Keeping the latest capture; verify this heading carefully.\n")
                        return True
                    if answer == "cancel":
                        out.write("Calibration cancelled; no file was written.\n")
                        return False
                    out.write("Press Enter to remeasure, or enter 'keep' or 'cancel'.\n")
                continue
            return True

    def check_capture_faults(table: DirectionTable) -> None:
        all_samples = [(heading, samples) for heading, windows in captures.items() for samples in windows]
        try:
            check_calibration_faults(all_samples, table)
        except CalibrationError as error:
            if not any(len(windows) > 1 for windows in captures.values()):
                raise
            raise CalibrationError(
                [*error.problems, "All captured windows are checked for faults. "
                 "Fault thresholds depend on the provisional table; a wrong position "
                 "can also cause an earlier reading to appear faulty. Recheck the "
                 "indicated position and wiring, then retry; restart if a wiring fault persists."],
                error.headings,
            ) from None

    def check_captures(table: DirectionTable, modelled: float | None = None) -> None:
        if any(len(windows) > 1 for windows in captures.values()):
            check_capture_faults(table)
            latest = [
                (heading, windows[-1]) for heading, windows in captures.items() if heading != modelled
            ]
            check_calibration_capture_noise(latest, table, args.min_separation)

    for index, heading in enumerate(headings, 1):
        if not measure(heading):
            return 1
        if interactive_setup:
            setup_display.progress(out, "Calibration", index, len(headings))

    evidence_path = Path(args.output).parent / EVIDENCE_FILE_NAME
    earlier_evidence: dict[float, MarkEvidence] = {}
    args.earlier_samples_used = 0
    if interactive_setup and not args.all_positions:
        if not getattr(args, "fresh", False):
            earlier_evidence, last_attempt = _load_evidence(evidence_path, args)
            if earlier_evidence:
                args.earlier_samples_used = sum(e.total for e in earlier_evidence.values())
                out.write(
                    f"\nCombining {args.earlier_samples_used} samples from your earlier attempt(s) "
                    f"(last on {last_attempt}) with these. Run setup with --fresh to start over.\n"
                )

    while True:
        vote: RotationEstimate | None = None
        inferred_from_marks = False
        try:
            recorded = [(heading, measurements[heading]) for heading in headings]
            if args.all_positions:
                table = calibrated_table(recorded, min_separation=args.min_separation)
                rotation = full_table_nominal_rotation(table, pullup_ohms(args))
                check_captures(table)
            else:
                pooled = {}
                for heading in headings:
                    current = mark_evidence(
                        heading, [s for window in captures[heading] for s in window], pullup_ohms(args),
                    )
                    pooled[heading] = (
                        earlier_evidence[heading].merged(current) if heading in earlier_evidence else current
                    )
                if interactive_setup:
                    _save_evidence(evidence_path, args, pooled)
                vote = rotation_estimate(pooled.values(), pullup_ohms(args))
                _write_vote(out, vote)
                if vote.table is None or vote.rotation is None:
                    raise CalibrationError(list(vote.problems), vote.disagreeing)
                table, rotation = vote.table, vote.rotation
                check_capture_faults(table)
            break
        except ValueError as error:
            problems = error.problems if isinstance(error, CalibrationError) else [str(error)]
            out.write(f"Calibration rejected; {args.output} not written:\n")
            for problem in problems:
                out.write(f"  - {problem}\n")
            retry = _retry_selection(
                error, headings, input_fn, out,
                allow_measured=(
                    vote is not None and vote.rotation is None and vote.unmatched_count >= 4
                ),
            )
            if not retry:
                return 1
            if retry == "measured":
                try:
                    table = table_from_measured_marks(recorded, args.min_separation)
                    check_capture_faults(table)
                except ValueError as build_error:
                    out.write(f"Cannot build a table from these marks: {build_error}\n"
                              "Remeasure the marks named above.\n")
                    continue
                rotation = None
                inferred_from_marks = True
                out.write(
                    "Installing a table from your 8 measured marks. The other 8 positions are inferred "
                    "(two neighbouring switches in parallel), not measured; check a few headings after setup.\n"
                )
                break
            if retry == "all":
                all_headings = [heading for heading, _ in NOMINAL_RESISTANCES]
                remaining = [heading for heading in all_headings if heading not in measurements]
                out.write(
                    "Keeping the eight measurements and recording the remaining directions. "
                    "All 16 will be checked before installation.\n"
                )
                for index, heading in enumerate(remaining, 1):
                    if not measure(heading):
                        return 1
                    if interactive_setup:
                        setup_display.progress(out, "Additional directions", index, len(remaining))
                args.all_positions = True
                headings = all_headings
                continue
            assert isinstance(retry, list)
            for heading in retry:
                if not measure(heading):
                    return 1
    if rotation is not None and args.all_positions:
        out.write(
            f"Best-fit nominal electrical pattern offset: {rotation:g} deg "
            "(measured heading plus offset gives nominal heading). "
            "The calibrated table already accounts for this; do not apply it again.\n"
        )
    elif rotation is None:
        out.write("No reliable nominal electrical pattern fit; published comparisons are unrotated.\n")
    elif vote is not None:
        out.write(
            f"Installing the published table rotated by {rotation:g} deg "
            "(a heading plus this offset gives the published position). "
            "The table already accounts for this; do not apply it again.\n"
        )
    if args.all_positions:
        _warn_calibration_transients(
            [(heading, samples) for heading, samples in recorded if heading not in inferred_primary],
            table, out,
        )
    if interactive_setup and not args.verify:
        setup_display.heading(out, 4, "Install calibration", 4)
    if confirm_install is not None and not confirm_install(table):
        return 1
    if interactive_setup and args.verify:
        setup_display.heading(out, 5, "Install calibration")
    samples_used = {
        heading: 0 if heading in inferred_primary else len(measurements[heading])
        for heading in headings
    }
    samples_recorded = {
        heading: sum(len(window) for window in captures[heading]) for heading in headings
    }
    _write_replacing(
        args.output,
        _serialize_calibration(
            args, table, rotation, inferred_primary, samples_used, samples_recorded, vote,
            inferred_from_marks,
        ),
    )
    if interactive_setup:
        _forget_evidence(evidence_path)
    if vote is None:
        _write_results(out, table, set(headings) - inferred_primary, pullup_ohms(args), rotation)
    out.write(
        f"Wrote {args.output}. Closest pair is {table.min_separation:.4f} apart in ratio.\n"
        f"Read headings with it:\n  {_read_command(args)}\n"
        "Turn the vane to a few known marks and check the headings.\n"
    )
    return 0


def cmd_setup(
    args: argparse.Namespace,
    out,
    input_fn: Callable[[str], str],
    address_scanner: Callable[[int], list[int]],
    err,
) -> bool:
    out.write(SETUP_SPLASH.format(version=__version__) + "\n")
    setup_display.heading(out, 1, "Connect and configure", 5 if args.verify else 4)
    answer = input_fn(
        "Is the vane connected to the ADS1115 and powered? [y/N]: "
    ).strip().lower()
    if answer not in ("y", "yes"):
        err.write("Setup stopped. Wire and power the ADS1115, then run setup again.\n")
        return False

    try:
        addresses = address_scanner(args.bus)
    except (ADS1115Error, OSError) as error:
        err.write(f"Can't scan I2C bus {args.bus}: {error}. Check that I2C is enabled.\n")
        return False
    out.write(f"Available I2C addresses on bus {args.bus}: ")
    out.write(", ".join(f"0x{address:02x}" for address in addresses) if addresses else "none")
    out.write("\n")
    if not addresses:
        err.write("No I2C devices answered; check power, wiring, and that I2C is enabled.\n")
        return False
    out.write(
        "DFR0553 address switch: 0x48 (default) or 0x49. ADS1115 chips use "
        "0x48-0x4B; other addresses need an ADS1115-compatible register device. "
        "An I2C scan does not identify devices.\n"
    )
    setup_display.status(out, "I2C scan complete")

    suggested_address = addresses[0] if len(addresses) == 1 else None
    prompt = (
        f"ADS1115 I2C address [0x{suggested_address:02x}]: "
        if suggested_address is not None
        else "ADS1115 I2C address: "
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
            f"0x{selected:02x} did not answer on bus {args.bus}. Choose a detected address.\n"
        )
        return False
    args.address = selected

    _select_setup_pullup(args, out, input_fn)
    _select_setup_supply_channel(args, out, input_fn)
    _select_declination(args, out, input_fn)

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


def _select_declination(args: argparse.Namespace, out, input_fn: Callable[[str], str]) -> None:
    """Offer the magnetic declination for the Pi's time zone; skippable, at most one prompt."""
    args.applied_declination = None
    args.declination_source = None
    requested = getattr(args, "declination", None)
    if requested is not None:
        if requested != 0.0:
            args.applied_declination = requested
            args.declination_source = "user"
        return
    found = detect_declination()
    if found is None:
        out.write(
            "\nMagnetic declination not applied (no location found from the time zone). "
            "To make headings relative to true north, run setup with --declination DEGREES "
            "(east of true north positive).\n"
        )
        return
    direction = "east" if found.degrees >= 0 else "west"
    out.write(
        f"\nMagnetic declination for time zone {found.zone} ({found.place}): "
        f"{abs(found.degrees):.1f} deg {direction}.\n"
        "A magnetic compass points that far from true north, so marks set with one are off by the same "
        "amount. Applying it makes headings relative to true north.\n"
    )
    if found.outside_model_years:
        out.write("Note: this magnetic model covers 2025 to 2030, so the value is less certain.\n")
    answer = input_fn(
        "Press Enter to apply it, type another value in degrees (east positive), or N to skip: "
    ).strip().lower()
    if answer in ("", "y", "yes"):
        args.applied_declination = round(found.degrees, 1)
        args.declination_source = f"time zone {found.zone} (World Magnetic Model)"
    elif answer in ("n", "no", "skip", "s"):
        out.write("Declination skipped; headings stay relative to your compass marks.\n")
    else:
        try:
            value = float(answer)
        except ValueError:
            value = math.nan
        if math.isfinite(value) and abs(value) <= 180.0:
            if value != 0.0:
                args.applied_declination = value
                args.declination_source = "user"
        else:
            out.write("That is not a number of degrees; declination skipped.\n")


def _select_setup_supply_channel(
    args: argparse.Namespace, out, input_fn: Callable[[str], str]
) -> None:
    out.write(f"\nWhich ADS1115 channel has the supply-sense jumper? "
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


