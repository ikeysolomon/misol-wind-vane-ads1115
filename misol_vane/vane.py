"""Decode a MISOL MS-WH-SP-WD wind vane read through a voltage divider.

The vane is a ring of eight reed switches, each in series with a resistor. A
magnet on the shaft closes one switch, or two adjacent switches between
positions, giving 16 distinct resistances. With a pull-up resistor to the same
supply that powers the ADC, the measured voltage is::

    V = Vsupply * Rvane / (Rvane + Rpullup)

Decoding uses the ratio ``V / Vsupply`` rather than the raw voltage, so the
result doesn't depend on the exact supply voltage.
"""

from __future__ import annotations

import json
import math
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Protocol

from .validation import validate_channel

DEFAULT_PULLUP_OHMS = 4_700.0

# Nominal heading (degrees) -> vane resistance (ohms), as published for the
# Argent 80422 and SparkFun SEN-15901 vanes. The MISOL WH-SP-WD is assumed to be
# the same Fine Offset part; that isn't confirmed by MISOL or by measurement.
# Sources are in docs/hardware.md. Calibrate to replace it with measured ratios.
NOMINAL_RESISTANCES: tuple[tuple[float, float], ...] = (
    (0.0, 33_000),
    (22.5, 6_570),
    (45.0, 8_200),
    (67.5, 891),
    (90.0, 1_000),
    (112.5, 688),
    (135.0, 2_200),
    (157.5, 1_410),
    (180.0, 3_900),
    (202.5, 3_140),
    (225.0, 16_000),
    (247.5, 14_120),
    (270.0, 120_000),
    (292.5, 42_120),
    (315.0, 64_900),
    (337.5, 21_880),
)

COMPASS_POINTS = (
    "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
    "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
)

FAULT_OPEN = "open"
FAULT_SHORT = "short"


class VoltageSource(Protocol):
    """Minimal ADC interface required by the vane reader."""
    def read_voltage(self, channel: int) -> float: ...


def finite_number(value: float, name: str, positive: bool = False) -> float:
    """Return ``value`` as a float, or raise ValueError if it isn't finite (or positive).

    NaN is rejected explicitly rather than relying on how a later comparison
    happens to treat it (every ordered comparison with NaN is false).
    ``bool`` is rejected even though it is an ``int`` subclass, and an int too
    large for a float raises ValueError rather than OverflowError.
    """
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number, not {value!r}")
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        number = math.nan
    if not math.isfinite(number) or (positive and number <= 0):
        kind = "a finite positive number" if positive else "a finite number"
        raise ValueError(f"{name} must be {kind}, not {value!r:.40}")
    return number


def divider_ratio(resistance_ohms: float, pullup_ohms: float) -> float:
    """Fraction of the supply across the vane: R / (R + pull-up).

    0 ohms (a short) is allowed and gives 0; the pull-up must be positive.
    """
    resistance_ohms = finite_number(resistance_ohms, "resistance_ohms")
    if resistance_ohms < 0:
        raise ValueError(f"resistance_ohms must not be negative, not {resistance_ohms!r}")
    pullup_ohms = finite_number(pullup_ohms, "pullup_ohms", positive=True)
    if resistance_ohms == 0:
        return 0.0
    # 1 / (1 + p/R) equals R / (R + p) but cannot overflow when R + p would.
    return 1.0 / (1.0 + pullup_ohms / resistance_ohms)


def compass_point(heading_deg: float) -> str:
    """Name the nearest 16-point compass sector for a heading.

    The sector labels are used in prompts and reports, where a familiar
    direction is easier to act on than a decimal angle.
    """
    heading_deg = finite_number(heading_deg, "heading_deg")
    return COMPASS_POINTS[int(((heading_deg % 360.0) + 11.25) // 22.5) % 16]


def circular_mean(headings_deg: Iterable[float]) -> float | None:
    """Return the mean direction, or None when the headings cancel out.

    Non-finite and Boolean headings raise ValueError.
    """
    x = y = 0.0
    count = 0
    for heading in headings_deg:
        rad = math.radians(finite_number(heading, "heading_deg"))
        x += math.cos(rad)
        y += math.sin(rad)
        count += 1
    if count == 0 or math.hypot(x, y) / count < 1e-6:
        return None
    return round(math.degrees(math.atan2(y, x)), 9) % 360.0


@dataclass(frozen=True)
class VaneReading:
    """One decoded reading, with raw and offset headings and any detected fault."""

    ratio: float
    heading_deg: float | None
    compass: str | None
    raw_heading_deg: float | None
    fault: str | None = None
    voltage: float | None = None
    supply_voltage: float | None = None

    def as_dict(self) -> dict:
        """Return a JSON-ready mapping with ratios and voltages rounded to five places."""
        return {
            "heading_deg": self.heading_deg,
            "compass": self.compass,
            "raw_heading_deg": self.raw_heading_deg,
            "ratio": round(self.ratio, 5),
            "voltage": None if self.voltage is None else round(self.voltage, 5),
            "supply_voltage": None if self.supply_voltage is None else round(self.supply_voltage, 5),
            "fault": self.fault,
        }


@dataclass(frozen=True)
class VaneAverage:
    """Circular mean and the counts of valid and total samples."""

    heading_deg: float | None
    good_samples: int
    total_samples: int


class DirectionTable:
    """Maps divider ratios to vane headings by nearest match."""

    def __init__(self, entries: Iterable[tuple[float, float]]) -> None:
        """``entries`` are ``(heading_deg, ratio)`` pairs."""
        pairs = sorted(
            ((finite_number(h, "heading_deg") % 360.0, finite_number(r, "ratio")) for h, r in entries),
            key=lambda p: p[1],
        )
        if len(pairs) < 2:
            raise ValueError("a direction table needs at least two entries")
        headings = [h for h, _ in pairs]
        if len(set(headings)) != len(headings):
            raise ValueError("headings must be unique")
        for _, ratio in pairs:
            if not 0.0 < ratio < 1.0:
                raise ValueError("ratios must be between 0 and 1")
        for (_, a), (_, b) in zip(pairs, pairs[1:]):
            if b - a <= 0:
                raise ValueError("two headings have the same ratio and can't be told apart")
        self.entries: list[tuple[float, float]] = pairs

    @classmethod
    def from_resistances(
        cls,
        resistances: Iterable[tuple[float, float]] = NOMINAL_RESISTANCES,
        pullup_ohms: float = DEFAULT_PULLUP_OHMS,
    ) -> "DirectionTable":
        """Convert measured resistance values into the ratios used by the decoder.

        The pull-up is part of the divider equation, so the same vane resistance
        produces a different ratio with a different fitted resistor. Keeping the
        conversion here prevents callers from building inconsistent tables.
        """
        pullup_ohms = finite_number(pullup_ohms, "pullup_ohms", positive=True)
        return cls(
            (h, divider_ratio(finite_number(r, "resistance", positive=True), pullup_ohms))
            for h, r in resistances
        )

    @property
    def min_separation(self) -> float:
        """Smallest ratio gap between two headings. Noise must stay under half of it."""
        return min(b - a for (_, a), (_, b) in zip(self.entries, self.entries[1:]))

    @property
    def supply_tolerance(self) -> float:
        """Largest relative supply error (assumed vs real) that still decodes every heading."""
        # A supply error scales each ratio. The higher of two adjacent ratios
        # must move less than half their gap to remain on its side of the midpoint.
        return min((b - a) / (2.0 * b) for (_, a), (_, b) in zip(self.entries, self.entries[1:]))

    @property
    def open_threshold(self) -> float:
        """Ratio at or above which an open circuit is reported."""
        return (self.entries[-1][1] + 1.0) / 2.0

    @property
    def short_threshold(self) -> float:
        """Ratio at or below which a short circuit is reported."""
        return self.entries[0][1] / 2.0

    def match(self, ratio: float) -> tuple[float | None, str | None]:
        """Return ``(heading, fault)`` for a ratio; a non-finite ratio raises ValueError."""
        ratio = finite_number(ratio, "ratio")
        if ratio >= self.open_threshold:
            return None, FAULT_OPEN
        if ratio <= self.short_threshold:
            return None, FAULT_SHORT
        heading, _ = min(self.entries, key=lambda entry: abs(entry[1] - ratio))
        return heading, None

    def to_json(self) -> str:
        """Serialize heading/ratio entries as JSON, rounding ratios to six places."""
        entries = sorted(self.entries)
        return json.dumps(
            {"entries": [{"heading_deg": h, "ratio": round(r, 6)} for h, r in entries]},
            indent=2,
        )

    @classmethod
    def from_json(cls, text: str) -> "DirectionTable":
        """Load and validate heading/ratio entries from JSON, raising ValueError if invalid."""
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("table must be a JSON object")
        entries = data.get("entries")
        if not isinstance(entries, list):
            raise ValueError("entries must be an array")
        pairs = []
        for index, entry in enumerate(entries):
            if not isinstance(entry, dict):
                raise ValueError(f"entries[{index}] must be an object")
            for field in ("heading_deg", "ratio"):
                if field not in entry:
                    raise ValueError(f"entries[{index}].{field} is required")
            pairs.append((
                finite_number(entry["heading_deg"], f"entries[{index}].heading_deg"),
                finite_number(entry["ratio"], f"entries[{index}].ratio"),
            ))
        return cls(pairs)


class WindVane:
    """Reads the vane from one ADC channel.

    With ``supply_channel`` set, the divider supply is measured on every read
    (wire that channel's signal pin to its VCC pin). Otherwise ``supply_voltage``
    is assumed.

    ``pullup_ohms`` must match the fitted resistor; it builds the nominal table
    and can't be combined with ``table`` (a calibrated table already has it).
    """

    def __init__(
        self,
        adc: VoltageSource,
        channel: int = 0,
        supply_voltage: float = 3.3,
        supply_channel: int | None = None,
        table: DirectionTable | None = None,
        offset_deg: float = 0.0,
        pullup_ohms: float | None = None,
    ) -> None:
        channel = validate_channel(channel)
        if supply_channel is not None:
            supply_channel = validate_channel(supply_channel, "supply_channel")
            if supply_channel == channel:
                raise ValueError(
                    "supply_channel must differ from channel; choose another "
                    "ADS1115 input for supply sensing"
                )
        if table is not None and pullup_ohms is not None:
            raise ValueError("pass either table or pullup_ohms, not both")
        if table is None:
            table = DirectionTable.from_resistances(
                pullup_ohms=DEFAULT_PULLUP_OHMS if pullup_ohms is None else pullup_ohms
            )
        supply_voltage = finite_number(supply_voltage, "supply_voltage", positive=True)
        offset_deg = finite_number(offset_deg, "offset_deg")
        self.adc = adc
        self.channel = channel
        self.supply_voltage = supply_voltage
        self.supply_channel = supply_channel
        self.table = table
        self.offset_deg = offset_deg

    def _read_channel(self, channel: int, what: str) -> float:
        """Read one input and reject invalid voltages before they reach the decoder.

        NaN compares false against ordinary thresholds, which could otherwise
        let the nearest-match logic return an arbitrary direction as if valid.
        """
        # NaN would otherwise compare False against every threshold and match()
        # could report an arbitrary table entry as a valid direction.
        value = self.adc.read_voltage(channel)
        try:
            return finite_number(value, what)
        except ValueError:
            raise RuntimeError(f"{what} {channel} returned {value!r}, not a finite voltage") from None

    def read_ratio(self) -> tuple[float, float, float]:
        """Measure the divider and normalise it against the supply voltage.

        Using a ratio compensates for ordinary supply variation; when a separate
        supply channel is configured, it also avoids silently relying on a
        nominal voltage that may not match the actual wiring.
        """
        voltage = self._read_channel(self.channel, "vane channel")
        supply = self.supply_voltage
        if self.supply_channel is not None:
            supply = self._read_channel(self.supply_channel, "supply channel")
            if supply <= 0.1:
                raise RuntimeError(
                    f"supply channel {self.supply_channel} reads {supply:.3f} V; "
                    "check the supply wiring and the supply-channel jumper"
                )
        return voltage / supply, voltage, supply

    def read(self) -> VaneReading:
        """Take one sample and apply the configured correction to its decoded heading.

        raw_heading_deg is retained separately so callers can distinguish the
        table's electrical decoding from a compass or declination adjustment.
        """
        ratio, voltage, supply = self.read_ratio()
        raw, fault = self.table.match(ratio)
        heading = None if raw is None else (raw + self.offset_deg) % 360.0
        return VaneReading(
            ratio=ratio,
            heading_deg=heading,
            compass=None if heading is None else compass_point(heading),
            raw_heading_deg=raw,
            fault=fault,
            voltage=voltage,
            supply_voltage=supply,
        )

    def read_average(self, samples: int, sleep=None, interval: float = 0.0) -> float | None:
        """Return the circular mean, or None if no good readings or they cancel out.

        See ``read_average_with_counts`` for sample counts and argument validation.
        """
        return self.read_average_with_counts(samples, sleep=sleep, interval=interval).heading_deg

    def read_average_with_counts(
        self, samples: int, sleep=None, interval: float = 0.0,
    ) -> VaneAverage:
        """Read ``samples`` times and return the circular mean with good/total counts.

        Fault readings are excluded from the mean. ``heading_deg`` is None when
        no readings were good or the good headings cancel out; ``good_samples``
        distinguishes those cases. ADC errors propagate as they do in ``read``.
        ``samples`` must be a whole number of at least 1 and ``interval`` a finite
        number of seconds, 0 or more; otherwise ValueError is raised. Sleeps
        for ``interval`` between samples (not after the last) using ``time.sleep``
        unless ``sleep`` is supplied.
        """
        if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1:
            raise ValueError(f"samples must be a whole number of at least 1, not {samples!r}")
        interval = finite_number(interval, "interval")
        if interval < 0:
            raise ValueError(f"interval must not be negative, not {interval!r}")
        if sleep is None:
            sleep = time.sleep
        headings = []
        for index in range(samples):
            reading = self.read()
            if reading.heading_deg is not None:
                headings.append(reading.heading_deg)
            if interval > 0 and index + 1 < samples:
                sleep(interval)
        return VaneAverage(circular_mean(headings), len(headings), samples)


# 0.007 is 23 mV at 3.3 V (about 185 counts on the +/-4.096 V range) and 44 %
# of the nominal closest gap (ENE/E, 0.0161). A vane whose closest pair has
# shrunk below that is suspect even when the samples look quiet.
DEFAULT_MIN_SEPARATION = 0.007
DEFAULT_CALIBRATION_SAMPLES = 40
MIN_CALIBRATION_SAMPLES = 3


class CalibrationError(ValueError):
    """Calibration rejection containing one or more explanatory problems."""

    def __init__(self, problems: Sequence[str], headings: Iterable[float] = ()) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)
        self.headings = set(headings)


def median(values: Sequence[float]) -> float:
    """Median; the mean of the two middle values for an even count."""
    if not values:
        raise ValueError("median of no values")
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _medians(measurements: Sequence[tuple[float, Sequence[float]]]) -> list[tuple[float, float]]:
    """Reduce each measured heading to its median ratio after validating samples."""
    positions = []
    for heading, ratios in measurements:
        heading = finite_number(heading, "heading_deg")
        if not ratios:
            raise ValueError(f"{heading:g} degrees has no samples")
        # One NaN would make sorted() quietly wrong.
        ratios = [finite_number(r, f"sample at {heading:g} degrees") for r in ratios]
        positions.append((heading, median(ratios)))
    return positions

def check_calibration_faults(
    measurements: Sequence[tuple[float, Sequence[float]]], table: DirectionTable,
) -> None:
    """Reject every measured short or open, including excluded noise samples."""
    problems = []
    headings: set[float] = set()
    for heading, samples in measurements:
        counts = {"short": 0, "open": 0}
        for sample in samples:
            _, fault = table.match(sample)
            if fault in counts:
                counts[fault] += 1
        for fault, count in counts.items():
            if count:
                problems.append(
                    f"{compass_point(heading)} ({heading:g}): {count} of {len(samples)} "
                    f"samples report {'an' if fault == FAULT_OPEN else 'a'} {fault} fault"
                )
                headings.add(heading)
    if problems:
        raise CalibrationError(problems, headings)


def _check_measured_separation(positions: list[tuple[float, float]], min_separation: float) -> None:
    """Reject ratio pairs too close to decode reliably, including across the table boundary."""
    ordered = sorted(positions, key=lambda p: p[1])
    problems = []
    headings: set[float] = set()
    for (h_lo, m_lo), (h_hi, m_hi) in zip(ordered, ordered[1:]):
        gap = m_hi - m_lo
        if gap < min_separation:
            pair = f"{compass_point(h_lo)} ({h_lo:g}) and {compass_point(h_hi)} ({h_hi:g})"
            problems.append(f"{pair} are only {gap:.4f} apart (minimum {min_separation:g})")
            headings.update((h_lo, h_hi))
    if problems:
        raise CalibrationError(problems, headings)


CARDINAL_HEADINGS: tuple[float, ...] = tuple(45.0 * i for i in range(8))


def between_ratio(ratio_a: float, ratio_b: float) -> float:
    """Ratio at the position between two neighbouring marks.

    There the magnet closes both marks' switches, so their resistances are in
    parallel. With ``ratio = R / (R + pull-up)`` that gives
    ``1/ratio = 1/ratio_a + 1/ratio_b - 1``, whatever the pull-up value.
    """
    if not (ratio_a > 0.0 and ratio_b > 0.0):
        raise ValueError(f"ratios {ratio_a:.4f} and {ratio_b:.4f} include a short")
    inverse = 1.0 / ratio_a + 1.0 / ratio_b - 1.0
    if not inverse > 1.0:
        raise ValueError(
            f"ratios {ratio_a:.4f} and {ratio_b:.4f} can't be two switches in parallel")
    return 1.0 / inverse


# A sample counts toward a mark's rotation only if it is this close to a
# published position: half the published closest gap (0.0161), so the nearest
# match is unambiguous.
ROTATION_MATCH_TOLERANCE = 0.008
# Of the eight marks, at least this many must agree within one 22.5 degree step.
MIN_AGREEING_MARKS = 6
AGREEMENT_WINDOW_DEG = 22.5
# Marks scattered by more than this are reported, not rejected.
SCATTER_WARNING_DEG = 15.0
_WINDOW_EPSILON = 1e-9


def _angle_difference(a: float, b: float) -> float:
    """Return the smallest absolute angular distance, accounting for wraparound."""
    return abs((a - b + 180.0) % 360.0 - 180.0)


def _circular_mean(angles: Sequence[float], weights: Sequence[float] | None = None) -> float:
    """Return the circular mean in degrees, optionally weighting each angle."""
    weights = weights if weights is not None else [1.0] * len(angles)
    x = sum(w * math.cos(math.radians(a)) for a, w in zip(angles, weights))
    y = sum(w * math.sin(math.radians(a)) for a, w in zip(angles, weights))
    return math.degrees(math.atan2(y, x)) % 360.0


def _circular_sd(angles: Sequence[float]) -> float:
    """Circular standard deviation in degrees; 0 for a single angle."""
    if len(angles) < 2:
        return 0.0
    x = sum(math.cos(math.radians(a)) for a in angles) / len(angles)
    y = sum(math.sin(math.radians(a)) for a in angles) / len(angles)
    length = min(1.0, math.hypot(x, y))
    # + 0.0 turns the -0.0 of a perfect agreement into 0.0.
    return math.degrees(math.sqrt(-2.0 * math.log(max(length, 1e-12)))) + 0.0


@dataclass(frozen=True)
class MarkEvidence:
    """What the samples at one mark say about the rotation of the published table.

    Each sample that lands on a published position names a rotation: that
    position's heading minus the mark's heading. Samples that match nothing, or
    read as a short or open fault, are counted separately. Evidence adds up
    across captures and across runs. ``latest`` keeps the newest capture's
    counts so an exact tie goes to the more recent reading.
    """

    heading: float
    counts: tuple[tuple[float, int], ...] = ()
    unmatched: int = 0
    faults: tuple[tuple[str, int], ...] = ()
    latest: tuple[tuple[float, int], ...] = ()

    @property
    def matched(self) -> int:
        return sum(count for _, count in self.counts)

    @property
    def total(self) -> int:
        return self.matched + self.unmatched + sum(count for _, count in self.faults)

    def merged(self, other: "MarkEvidence") -> "MarkEvidence":
        """Add ``other``, a newer capture, to this evidence."""
        counts = dict(self.counts)
        for rotation, count in other.counts:
            counts[rotation] = counts.get(rotation, 0) + count
        faults = dict(self.faults)
        for kind, count in other.faults:
            faults[kind] = faults.get(kind, 0) + count
        return MarkEvidence(
            self.heading, tuple(sorted(counts.items())), self.unmatched + other.unmatched,
            tuple(sorted(faults.items())), other.latest,
        )

    def to_dict(self) -> dict:
        """Return the evidence in a JSON-compatible mapping."""
        return {
            "counts": {f"{rotation:g}": count for rotation, count in self.counts},
            "unmatched": self.unmatched,
            "faults": dict(self.faults),
            "latest": {f"{rotation:g}": count for rotation, count in self.latest},
        }

    @classmethod
    def from_dict(cls, heading: float, data: dict) -> "MarkEvidence":
        """Load stored evidence, raising ValueError if it is malformed."""
        if not isinstance(data, dict):
            raise ValueError("evidence for a mark must be an object")

        def count(value: object) -> int:
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError(f"evidence counts must be whole numbers, not {value!r}")
            return value

        def rotations(items: object) -> tuple[tuple[float, int], ...]:
            if not isinstance(items, dict):
                raise ValueError("evidence counts and faults must be objects")
            return tuple(sorted((finite_number(float(k), "rotation") % 360.0, count(v))
                                for k, v in items.items()))

        faults = data.get("faults", {})
        if not isinstance(faults, dict):
            raise ValueError("evidence counts and faults must be objects")
        return cls(
            heading,
            rotations(data.get("counts", {})),
            count(data.get("unmatched", 0)),
            tuple(sorted((str(k), count(v)) for k, v in faults.items())),
            rotations(data.get("latest", {})),
        )


def mark_evidence(
    heading: float, samples: Sequence[float], pullup_ohms: float = DEFAULT_PULLUP_OHMS,
) -> MarkEvidence:
    """Summarise samples taken at one mark against the published table."""
    heading = finite_number(heading, "heading_deg") % 360.0
    published = DirectionTable.from_resistances(pullup_ohms=pullup_ohms)
    counts: dict[float, int] = {}
    faults: dict[str, int] = {}
    unmatched = 0
    for sample in samples:
        ratio = finite_number(sample, f"sample at {heading:g} degrees")
        if ratio >= published.open_threshold:
            faults[FAULT_OPEN] = faults.get(FAULT_OPEN, 0) + 1
            continue
        if ratio <= published.short_threshold:
            faults[FAULT_SHORT] = faults.get(FAULT_SHORT, 0) + 1
            continue
        position, published_ratio = min(published.entries, key=lambda entry: abs(entry[1] - ratio))
        if abs(ratio - published_ratio) <= ROTATION_MATCH_TOLERANCE:
            rotation = (position - heading) % 360.0
            counts[rotation] = counts.get(rotation, 0) + 1
        else:
            unmatched += 1
    sorted_counts = tuple(sorted(counts.items()))
    return MarkEvidence(heading, sorted_counts, unmatched, tuple(sorted(faults.items())), sorted_counts)


def _mark_centre(evidence: MarkEvidence) -> float | None:
    """The rotation this mark points to, from its densest run of neighbouring steps.

    A pointer resting on the boundary between two positions flips between
    them, so the share of samples on each side places the mark between steps.
    Samples more than one step from that cluster are treated as outliers. An
    exact tie goes to the cluster the newest capture favours, so a redo with as
    many readings as an earlier bad capture is enough to win.
    """
    counts = dict(evidence.counts)
    if not counts or evidence.matched * 2 < evidence.total:
        return None
    latest = dict(evidence.latest)

    def weight(rotation: float, source: dict[float, int] = counts) -> int:
        return sum(c for k, c in source.items()
                   if _angle_difference(k, rotation) <= AGREEMENT_WINDOW_DEG + _WINDOW_EPSILON)

    best = max(sorted(counts), key=lambda rotation: (weight(rotation), weight(rotation, latest), -rotation))
    included = {k: c for k, c in counts.items()
                if _angle_difference(k, best) <= AGREEMENT_WINDOW_DEG + _WINDOW_EPSILON}
    return _circular_mean(list(included), [float(c) for c in included.values()])


@dataclass(frozen=True)
class MarkSummary:
    """Per-heading sample count and whether its inferred rotation joins the consensus."""
    heading: float
    samples: int
    centre: float | None
    agrees: bool


@dataclass(frozen=True)
class RotationEstimate:
    """The rotation of the published table that the eight marks point to.

    ``rotation`` and ``table`` are None unless enough marks agree; ``problems``
    explains why not, and ``disagreeing`` lists the marks to redo.
    """

    marks: tuple[MarkSummary, ...]
    rotation: float | None
    standard_error: float | None
    spread: float | None
    agreeing: int
    table: DirectionTable | None
    problems: tuple[str, ...]
    disagreeing: tuple[float, ...]

    @property
    def unmatched_count(self) -> int:
        """How many marks matched no published position and so could not point anywhere."""
        return sum(1 for m in self.marks if m.centre is None)

    @property
    def scattered(self) -> bool:
        """Whether the agreeing marks' spread exceeds the calibration warning threshold."""
        return self.spread is not None and self.spread > SCATTER_WARNING_DEG


def rotated_published_table(
    rotation: float, pullup_ohms: float = DEFAULT_PULLUP_OHMS,
) -> DirectionTable:
    """The published table with each position's heading ``rotation`` degrees back.

    A position at electrical heading ``e`` is read when the vane points at
    ``e - rotation``, so the rotation need not be a multiple of 22.5 degrees.
    """
    published = DirectionTable.from_resistances(pullup_ohms=pullup_ohms).entries
    return DirectionTable(((e - rotation) % 360.0, ratio) for e, ratio in published)


def rotation_estimate(
    evidence: Iterable[MarkEvidence], pullup_ohms: float = DEFAULT_PULLUP_OHMS,
) -> RotationEstimate:
    """Combine the eight marks' evidence into one rotation of the published table.

    Each mark's evidence is reduced to a rotation. The densest group of marks
    within one 22.5 degree step of each other agrees; at least
    ``MIN_AGREEING_MARKS`` must. Their circular mean, rounded to 0.5 degrees, is
    the rotation, with the marks' spread and the standard error of the mean.
    Marks are judged independently, so redoing one never changes another's.
    """
    pullup_ohms = finite_number(pullup_ohms, "pullup_ohms", positive=True)
    evidence = list(evidence)
    if sorted(e.heading % 360.0 for e in evidence) != list(CARDINAL_HEADINGS):
        raise ValueError("measure exactly the eight headings 0, 45, ..., 315 degrees")
    centres = {e.heading % 360.0: _mark_centre(e) for e in evidence}
    present = {h: c for h, c in centres.items() if c is not None}

    def window(theta: float) -> list[float]:
        return [h for h, c in present.items()
                if _angle_difference(c, theta) <= AGREEMENT_WINDOW_DEG + _WINDOW_EPSILON]

    members: list[float] = []
    if present:
        best_key = None
        for candidate in sorted(set(present.values())):
            group = window(candidate)
            key = (-len(group), _circular_sd([present[h] for h in group]), candidate)
            if best_key is None or key < best_key:
                best_key, members = key, group
        for _ in range(2):
            members = window(_circular_mean([present[h] for h in members]))

    agreeing = len(members)
    summaries = tuple(
        MarkSummary(e.heading % 360.0, e.total, centres[e.heading % 360.0],
                    (e.heading % 360.0) in members)
        for e in sorted(evidence, key=lambda e: e.heading % 360.0)
    )
    dissenting = tuple(sorted(h for h in centres if h not in members))

    if agreeing < MIN_AGREEING_MARKS:
        problems = [
            f"Only {agreeing} of {len(evidence)} marks agree on one rotation of the published table "
            f"(need {MIN_AGREEING_MARKS}); redo the marks that disagree."
        ]
        by_heading = {e.heading % 360.0: e for e in evidence}
        wiring, nothing = [], []
        for heading in sorted(h for h, c in centres.items() if c is None):
            item = by_heading[heading]
            label = f"{compass_point(heading)} ({heading:g})"
            fault_samples = dict(item.faults)
            if sum(fault_samples.values()) * 2 >= max(item.total, 1):
                kind = max(fault_samples, key=lambda k: fault_samples[k])
                wiring.append(f"{label} reads {kind}")
            else:
                nothing.append(label)
        if wiring:
            problems.append(f"{', '.join(wiring)}; check the vane wiring.")
        if nothing:
            problems.append(
                f"{', '.join(nothing)}: readings match no published position within "
                f"{ROTATION_MATCH_TOLERANCE:g}. Check the mark, the pull-up value and the supply-sense "
                "jumper (--supply-channel); if this vane isn't the published type, build the table "
                "from the 8 marks instead."
            )
        return RotationEstimate(summaries, None, None, None, agreeing, None,
                                tuple(problems), dissenting)

    member_centres = [present[h] for h in members]
    rotation = (round(_circular_mean(member_centres) * 2) / 2) % 360.0
    spread = _circular_sd(member_centres)
    return RotationEstimate(
        summaries, rotation, spread / math.sqrt(len(members)), spread, agreeing,
        rotated_published_table(rotation, pullup_ohms), (), dissenting,
    )


def table_from_measured_marks(
    measurements: Sequence[tuple[float, Sequence[float]]],
    min_separation: float = DEFAULT_MIN_SEPARATION,
) -> DirectionTable:
    """Build a 16-position table from the eight main marks alone.

    For a vane that is not the published type. Each in-between position is the
    two neighbouring switches in parallel, which holds for any eight-switch ring
    whatever its resistor values: ``1/ratio = 1/ratio_a + 1/ratio_b - 1``, with
    ratios taken against the measured supply. Only separation and short/open
    faults are checked; the in-between values are inferred, not measured.
    """
    min_separation = finite_number(min_separation, "min_separation", positive=True)
    measured = _medians(measurements)
    if sorted(h % 360.0 for h, _ in measured) != list(CARDINAL_HEADINGS):
        raise ValueError("measure exactly the eight headings 0, 45, ..., 315 degrees")
    for heading, mid in measured:
        if not 0.0 < mid < 1.0:
            raise ValueError(f"ratios must be between 0 and 1, not {mid:.4f} at {heading:g} degrees")
    _check_measured_separation(measured, min_separation)
    by_heading = {h % 360.0: mid for h, mid in measured}
    positions = list(measured)
    for heading in CARDINAL_HEADINGS:
        neighbour = (heading + 45.0) % 360.0
        try:
            mid = between_ratio(by_heading[heading], by_heading[neighbour])
        except ValueError as error:
            raise CalibrationError(
                [f"{compass_point(heading + 22.5)}: {error}"], [heading, neighbour],
            ) from None
        positions.append((heading + 22.5, mid))
    _check_measured_separation(positions, min_separation)
    table = DirectionTable(positions)
    check_calibration_faults(measurements, table)
    return table
