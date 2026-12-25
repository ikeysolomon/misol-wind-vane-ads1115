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
    CalibrationError,
    DirectionTable,
    MarkEvidence,
    RotationEstimate,
    WindVane,
    compass_point,
    check_calibration_faults,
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
    vote: RotationEstimate | None = None, inferred_from_marks: bool = False,
) -> dict:
    """Record how this table was produced and which hardware settings it assumes.

    The table alone cannot explain whether its values were measured or inferred,
    or which wiring they belong to. Keeping that provenance beside the entries
    lets later reads restore the right settings and lets users assess confidence.
    """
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
        "positions_measured": 8,
        "positions_inferred": 8,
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
            "agreement_history": list(getattr(args, "agreement_history", [])),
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
    samples_recorded: dict[float, int],
    vote: RotationEstimate | None = None,
    inferred_from_marks: bool = False,
) -> str:
    """Serialise the table and its provenance as the installed calibration file.

    Keeping metadata in the same JSON document prevents the electrical values
    from becoming separated from the settings and evidence needed to interpret them.
    """
    metadata = _calibration_metadata(args, nominal_electrical_offset_deg, vote, inferred_from_marks)
    data = json.loads(table.to_json())
    data["metadata"] = metadata
    metadata["samples_recorded_by_heading"] = {f"{h:g}": count for h, count in samples_recorded.items()}
    return json.dumps(data, indent=2) + "\n"


CALIBRATION_INSTRUCTIONS = """\
Calibrating the 8 main marks (N, NE, E, SE, S, SW, W, NW), {samples} readings at each.

From these, setup finds how far this vane's resistor ladder is rotated from the
published one and installs the published table rotated to match. Every reading
counts, including from earlier attempts, so a mark that sits between two
positions still points to the right rotation.

For each point, find the direction with a compass. Blow steady air from that
side, or gently hold the vane's pointer facing that direction without moving
the housing or forcing the mechanism. Press Enter when it is steady. After a
three-second countdown, {samples} samples are taken over five seconds.

Keep the housing in its installed orientation and work round in order. Marks
that do not agree with the rest can be redone on their own; the new readings
are added to the old ones. If the vane is not the published type, setup offers
to build the table from these 8 marks instead.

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


def _confidence(vote: RotationEstimate) -> str:
    """Describe how many measured marks support the proposed table rotation."""
    total = len(vote.marks)
    if vote.agreeing >= total:
        return f"high, all {total} marks agree"
    if vote.agreeing == total - 1:
        return f"good, {vote.agreeing} of {total} agree; one mark is out"
    return (
        f"low, only {vote.agreeing} of {total} agree, which is the least that can pass; "
        "check headings against a known mark after setup"
    )


def _write_vote(
    out, vote: RotationEstimate, previous_agreeing: int | None = None, redone: list[float] | None = None,
) -> None:
    """Print the current rotation estimate, agreement, and marks that need another capture."""
    out.write("\nThe samples at each mark point to a rotation of the published table:\n\n")
    out.write("|   Mark | Point | Samples | Rotation | Agrees |\n")
    out.write("|-------:|:-----:|--------:|---------:|:------:|\n")
    for mark in vote.marks:
        rotation = "no match" if mark.centre is None else f"{mark.centre:.1f} deg"
        out.write(
            f"| {mark.heading:4.0f}   | {compass_point(mark.heading):>3}   | {mark.samples:7d} "
            f"| {rotation:>8} | {'yes' if mark.agrees else 'no':^6} |\n"
        )
    if previous_agreeing is not None and redone:
        names = ", ".join(compass_point(h) for h in redone)
        change = (
            "improved" if vote.agreeing > previous_agreeing
            else "did not change" if vote.agreeing == previous_agreeing else "got worse"
        )
        out.write(
            f"\nAfter redoing {names}, agreement {change}: from {previous_agreeing} to "
            f"{vote.agreeing} of {len(vote.marks)} marks.\n"
        )
    if vote.rotation is not None:
        out.write(
            f"\nRotation {vote.rotation:g} deg (standard error {vote.standard_error:.1f} deg, "
            f"marks spread {vote.spread:.1f} deg): {vote.agreeing} of {len(vote.marks)} marks agree.\n"
        )
        out.write(f"Confidence: {_confidence(vote)}.\n")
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
    """Return the hardware and calibration settings that make saved evidence reusable."""
    # A sensed supply is measured on every sample, so the assumed voltage only matters without sensing.
    return {
        "bus": args.bus, "address": args.address, "channel": args.channel,
        "supply_channel": args.supply_channel, "pullup_ohms": pullup_ohms(args),
        "supply_voltage": args.supply_voltage if args.supply_channel is None else None,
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
    """Persist per-mark evidence so an interrupted calibration can resume safely."""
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
    """Remove saved calibration evidence after it is no longer applicable."""
    try:
        path.unlink()
    except OSError:
        pass


def _write_expected_readings(
    out, vote: RotationEstimate, marks: list[float], captures: dict[float, list[list[float]]],
    pullup: float,
) -> None:
    """Compare each poor mark's latest sample with the value predicted by the estimate.

    Showing the expected value helps the user tell a missed position from a
    wiring or resistor problem before spending time repeating every mark.
    """
    if vote.rotation is None:
        return
    published = dict(DirectionTable.from_resistances(pullup_ohms=pullup).entries)
    out.write(f"At the estimated rotation of {vote.rotation:g} deg, a poor mark should read about:\n")
    for heading in marks:
        windows = captures.get(heading)
        seen = f"{median(windows[-1]):.4f}" if windows and windows[-1] else "nothing yet"
        electrical = (heading + vote.rotation) % 360.0
        lower = (electrical // 22.5) * 22.5 % 360.0
        upper = (lower + 22.5) % 360.0
        if electrical - (electrical // 22.5) * 22.5 < 0.25:
            options = [lower]
        elif (electrical // 22.5 + 1) * 22.5 - electrical < 0.25:
            options = [upper]
        else:
            options = [lower, upper]
        expected = " or ".join(f"{published[o]:.4f}" for o in options)
        out.write(f"  {compass_point(heading)} ({heading:g}): last read {seen}; expect {expected}.\n")
    out.write("A vane resting between two positions reads either one.\n")


def _ask_redo(
    marks: list[float], out, input_fn: Callable[[str], str], allow_measured: bool,
) -> list[float] | Literal["measured"]:
    """Offer to redo just the poor marks; an empty list means stop."""
    labels = ", ".join(f"{compass_point(h)} ({h:g})" for h in marks)
    out.write(f"Marks to redo: {labels}. The other marks are kept and the new readings are added to the old.\n")
    if allow_measured:
        out.write(
            "Most marks match no published position, so this vane is probably not the published type. "
            "Enter 'measured' to build the table from your 8 measured marks; the other 8 positions are "
            "inferred from them (each is its two neighbouring switches in parallel), not measured.\n"
        )
    choices = "Enter to redo them, 'measured', 'cancel'" if allow_measured else "Enter to redo them, 'cancel'"
    while True:
        answer = input_fn(f"Redo the poor marks ({choices}): ").strip().lower()
        if not answer or answer in ("y", "yes", "redo"):
            return marks
        if answer in ("cancel", "n", "no", "q"):
            return []
        if answer == "measured" and allow_measured:
            return "measured"
        out.write(f"Press Enter to redo {labels}, or enter 'cancel'.\n")


def _offer_redo_of_dissenters(vote: RotationEstimate, out, input_fn: Callable[[str], str]) -> list[float]:
    """When enough marks agree to install, offer to firm up the estimate by redoing the rest."""
    labels = ", ".join(f"{compass_point(h)} ({h:g})" for h in vote.disagreeing)
    answer = input_fn(
        f"{len(vote.disagreeing)} mark(s) disagree: {labels}. "
        "Redo just those to firm up the estimate? [Y/n]: "
    ).strip().lower()
    return [] if answer in ("n", "no") else list(vote.disagreeing)
_WORDS = {"N": "north", "E": "east", "S": "south", "W": "west"}
VERIFICATION_HEADINGS = (0.0, 180.0, 90.0, 270.0, 45.0, 315.0, 135.0, 225.0)
CALIBRATION_SUPPLY_RETRIES = 2
# Two marks 45 degrees apart can't give the same reading, and ratio noise is about 0.001.
SAME_READING_TOLERANCE = 0.003


def _direction_name(heading: float) -> str:
    """Turn a heading into words that are easy to follow while positioning the vane.

    Setup is performed beside the hardware, so prompts should say north-east
    rather than ask the user to interpret a numeric angle.
    """
    return "-".join(_WORDS[letter] for letter in compass_point(heading))


def _sample_ratios(
    vane: WindVane,
    samples: int,
    out,
    sleep: Callable[[float], None],
    monotonic: Callable[[], float] = time.monotonic,
) -> list[float]:
    """Capture a complete sample batch, retrying transient read failures when possible.

    A calibration mark needs a consistent set of samples; returning a partial
    batch would make its median look more reliable than the evidence supports.
    """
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
    """Take the requested readings while giving the user time to steady the vane.

    The delay separates the prompt from the measurement, reducing the chance
    that movement during positioning is included in the calibration samples.
    """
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
    """Measure the smaller gap between two compass headings, including wraparound.

    For example, 359 degrees is one degree from north, not 359 degrees away.
    """
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _is_requested(table_heading: float | None, requested: float) -> bool:
    """Whether a decoded table heading is the position for the requested direction.

    A table rotated by a fraction of a step has no entry exactly at the
    requested heading, so any entry within half a 22.5 degree step counts.
    """
    return table_heading is not None and _heading_distance(table_heading, requested) <= 11.25 + 1e-9


def confirm_setup_installation(out, input_fn: Callable[[str], str]) -> bool:
    """Require an explicit choice before installing an electrically checked, unverified table.

    Electrical checks can show that the vane and divider behave plausibly, but
    they cannot prove that the displayed headings match real compass directions.
    """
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
    headings = VERIFICATION_HEADINGS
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
            f"Connection check failed: ADS1115 A{args.channel} reports {'an' if reading.fault == 'open' else 'a'} {reading.fault} "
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
    """Guide the user through eight cardinal marks and create the resulting direction table.
    
    When the readings match the published resistance ladder, the workflow estimates
    its rotational offset. Otherwise it can build a table from the measured marks.
    """
    vane = make_vane(args, adc)
    headings = list(CARDINAL_HEADINGS)
    interactive_setup = args.command == "setup"
    if interactive_setup:
        setup_display.heading(out, 3, "Measure directions", 5 if args.verify else 4)
        setup_display.progress(out, "Calibration", 0, len(headings))
    else:
        out.write(f"misol-vane {__version__}\n")
    out.write(CALIBRATION_INSTRUCTIONS.format(samples=args.samples))
    out.flush()
    captures: dict[float, list[list[float]]] = {}
    previous_mark: list[float] = []

    def same_reading_as(heading: float, mid: float) -> float | None:
        """The earlier mark whose latest reading equals ``mid``, if any (closest, then most recent)."""
        found = [
            (abs(median(windows[-1]) - mid), other) for other, windows in captures.items()
            if other != heading and windows and windows[-1]
            and abs(median(windows[-1]) - mid) <= SAME_READING_TOLERANCE
        ]
        if not found:
            return None
        best = min(found)[0]
        close = [other for gap, other in found if gap <= best + 1e-9]
        return previous_mark[0] if previous_mark and previous_mark[0] in close else close[0]

    def measure(heading: float) -> None:
        while True:
            input_fn(f"Point the vane into wind from the {_direction_name(heading)} ({heading:g} deg). "
                "Keep it steady and press Enter: ")
            ratios = _sample_ratios(vane, args.samples, out, sleep)
            mid = median(ratios)
            _, fault = vane.table.match(mid)
            note = f"  ({fault} fault)" if fault else ""
            out.write(f"  {heading:5.1f} deg ratio {mid:.4f}{note}\n")
            out.write(f"  Sample range: {min(ratios):.4f} to {max(ratios):.4f}.\n")
            # Two marks at least 45 degrees apart sit on different switch positions, so an
            # equal reading means the vane was not moved, or an earlier reading was wrong.
            other = None if fault else same_reading_as(heading, mid)
            if other is not None:
                which = (
                    f"the previous mark, {compass_point(other)}"
                    if previous_mark and previous_mark[0] == other else f"the {compass_point(other)} mark"
                )
                answer = input_fn(
                    f"  This reading matches {which}: the vane may not have moved. Move it to the "
                    f"{_direction_name(heading)} mark and press Enter to record again, type 'redo' if the "
                    f"{compass_point(other)} reading was the wrong one (it is discarded and redone first), "
                    "or type 'keep' to keep this reading: "
                ).strip().lower()
                if answer in ("redo", "previous"):
                    earlier = captures[other]
                    earlier.pop()
                    if not earlier:
                        del captures[other]
                    previous_mark.clear()
                    out.write(f"  Discarded the last {compass_point(other)} reading; recording it again.\n")
                    measure(other)
                    continue
                if answer != "keep":
                    continue
            windows = captures.setdefault(heading, [])
            # A recording with no faults supersedes the faulty samples of earlier ones at this
            # mark. Their good samples still count towards the rotation.
            if all(vane.table.match(ratio)[1] is None for ratio in ratios):
                windows[:] = [
                    [ratio for ratio in window if vane.table.match(ratio)[1] is None]
                    for window in windows
                ]
                windows[:] = [window for window in windows if window]
            windows.append(ratios)
            previous_mark[:] = [heading]
            return

    def check_capture_faults(table: DirectionTable) -> None:
        all_samples = [(heading, samples) for heading, windows in captures.items() for samples in windows]
        try:
            check_calibration_faults(all_samples, table)
        except CalibrationError as error:
            if not any(len(windows) > 1 for windows in captures.values()):
                raise
            raise CalibrationError(
                [*error.problems, "Faults stay recorded until the mark is redone without any. "
                 "Fault thresholds depend on the provisional table; a wrong position "
                 "can also cause an earlier reading to appear faulty. Recheck the "
                 "indicated position and wiring, then retry; restart if a wiring fault persists."],
                error.headings,
            ) from None

    for index, heading in enumerate(headings, 1):
        measure(heading)
        if interactive_setup:
            setup_display.progress(out, "Calibration", index, len(headings))

    evidence_path = Path(args.output).parent / EVIDENCE_FILE_NAME
    earlier_evidence: dict[float, MarkEvidence] = {}
    args.earlier_samples_used = 0
    if interactive_setup and not getattr(args, "fresh", False):
        earlier_evidence, last_attempt = _load_evidence(evidence_path, args)
        if earlier_evidence:
            args.earlier_samples_used = sum(e.total for e in earlier_evidence.values())
            out.write(
                f"\nCombining {args.earlier_samples_used} samples from your earlier attempt(s) "
                f"(last on {last_attempt}) with these. Run setup with --fresh to start over.\n"
            )

    redone_marks: list[float] = []
    agreement_history: list[int] = []

    def redo(marks: list[float]) -> None:
        redone_marks[:] = marks
        for index, heading in enumerate(marks, 1):
            measure(heading)
            if interactive_setup:
                setup_display.progress(out, "Redo", index, len(marks))

    while True:
        pooled = {}
        for heading in headings:
            current: MarkEvidence | None = None
            for window in captures[heading]:
                item = mark_evidence(heading, window, pullup_ohms(args))
                current = item if current is None else current.merged(item)
            assert current is not None
            pooled[heading] = (
                earlier_evidence[heading].merged(current) if heading in earlier_evidence else current
            )
        if interactive_setup:
            _save_evidence(evidence_path, args, pooled)
        vote = rotation_estimate(pooled.values(), pullup_ohms(args))
        _write_vote(out, vote, agreement_history[-1] if agreement_history else None, redone_marks)
        agreement_history.append(vote.agreeing)
        args.agreement_history = agreement_history
        inferred_from_marks = False
        saved_vote: RotationEstimate | None = vote
        try:
            if vote.table is None or vote.rotation is None:
                raise CalibrationError(list(vote.problems), vote.disagreeing)
            table, rotation = vote.table, vote.rotation
            check_capture_faults(table)
        except CalibrationError as error:
            out.write(f"Calibration rejected; {args.output} not written:\n")
            for problem in error.problems:
                out.write(f"  - {problem}\n")
            redo_marks = sorted(error.headings) or list(headings)
            _write_expected_readings(out, vote, redo_marks, captures, pullup_ohms(args))
            choice = _ask_redo(
                redo_marks, out, input_fn,
                allow_measured=vote.rotation is None and vote.unmatched_count >= 4,
            )
            if not choice:
                out.write("Calibration cancelled; no file was written.\n")
                return 1
            if choice == "measured":
                # Latest recording only: a median pooled with the one being redone is neither.
                recorded = [(h, captures[h][-1]) for h in headings]
                try:
                    table = table_from_measured_marks(recorded, args.min_separation)
                    check_capture_faults(table)
                except ValueError as build_error:
                    out.write(f"Cannot build a table from these marks: {build_error}\n"
                              "Redo the marks named above.\n")
                    continue
                rotation = None
                inferred_from_marks = True
                saved_vote = None
                out.write(
                    "Installing a table from your 8 measured marks. The other 8 positions are inferred "
                    "(two neighbouring switches in parallel), not measured; check a few headings after setup.\n"
                )
                break
            redo(choice)
            continue
        if vote.disagreeing:
            _write_expected_readings(out, vote, list(vote.disagreeing), captures, pullup_ohms(args))
            marks = _offer_redo_of_dissenters(vote, out, input_fn)
            if marks:
                redo(marks)
                continue
        out.write(
            f"Installing the published table rotated by {rotation:g} deg "
            "(a heading plus this offset gives the published position). "
            "The table already accounts for this; do not apply it again.\n"
        )
        break
    if interactive_setup and not args.verify:
        setup_display.heading(out, 4, "Install calibration", 4)
    if confirm_install is not None and not confirm_install(table):
        return 1
    if interactive_setup and args.verify:
        setup_display.heading(out, 5, "Install calibration")
    samples_recorded = {
        heading: sum(len(window) for window in captures[heading][-1 if inferred_from_marks else 0:])
        for heading in headings
    }
    _write_replacing(
        args.output,
        _serialize_calibration(args, table, rotation, samples_recorded, saved_vote, inferred_from_marks),
    )
    if interactive_setup:
        _forget_evidence(evidence_path)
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
    """Run the guided hardware setup, choose wiring options, then calibrate and install."""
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
    """Choose the resistor value used to interpret the vane's voltage divider.

    The value must match the resistor actually fitted to the circuit; choosing
    a convenient default instead would shift every calculated ratio and corrupt
    the calibration even if all compass marks were positioned correctly.
    """
    out.write("\nSelect the pull-up resistor fitted to the vane input:\n")
    # --pullup, when given, is what pressing Enter selects.
    preferred = pullup_ohms(args)
    for number, ohms in enumerate(PULLUP_CHOICES_OHMS, 1):
        default = " (default)" if ohms == preferred else ""
        out.write(f"  {number}. {ohms / 1000:g} kOhm{default}\n")
    custom_choice = len(PULLUP_CHOICES_OHMS) + 1
    if preferred in PULLUP_CHOICES_OHMS:
        default_choice = PULLUP_CHOICES_OHMS.index(preferred) + 1
        out.write(f"  {custom_choice}. Custom value\n")
    else:
        default_choice = custom_choice
        out.write(f"  {custom_choice}. Custom value (default {preferred / 1000:g} kOhm)\n")
    while True:
        selection = input_fn(f"Pull-up resistor number [{default_choice}]: ").strip()
        if not selection:
            if default_choice == custom_choice:
                args.pullup = preferred
                out.write(f"Using pull-up {preferred / 1000:g} kOhm in calibration calculations.\n")
                break
            choice = default_choice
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
    """Select the ADC channel used to measure the divider supply, or disable sensing."""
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


