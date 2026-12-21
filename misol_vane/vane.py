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
    """Return the nearest compass point; reject non-finite or Boolean headings."""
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
        """Build a table from heading/resistance pairs and a fitted pull-up."""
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
        # NaN would otherwise compare False against every threshold and match()
        # could report an arbitrary table entry as a valid direction.
        value = self.adc.read_voltage(channel)
        try:
            return finite_number(value, what)
        except ValueError:
            raise RuntimeError(f"{what} {channel} returned {value!r}, not a finite voltage") from None

    def read_ratio(self) -> tuple[float, float, float]:
        """Return the divider ratio, vane voltage and measured or assumed supply voltage."""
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
        """Read and decode one direction, applying the configured heading offset."""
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
# Retained samples must sit within this fraction of the gap from their median.
# Half the gap is the decision boundary, so 0.25 leaves a 2x margin.
NOISE_FRACTION = 0.25
# The short and open thresholds are themselves the decision boundaries, so
# half the distance to them is the same 2x margin.
OUTER_FRACTION = 0.5
# The noise checks compare each position's spread with its gaps; one sample
# has no spread, so it would pass them whatever the real noise.
MIN_CALIBRATION_SAMPLES = 2
DEFAULT_CALIBRATION_SAMPLES = 40


def calibration_transient_budget(samples: int) -> int:
    """Maximum samples excluded from noise bounds, at most 37.5 percent."""
    return samples * 3 // 8 if samples >= 20 else 0


class CalibrationError(ValueError):
    """Calibration rejection containing one or more explanatory problems."""

    def __init__(
        self, problems: Sequence[str], headings: Iterable[float] = (),
        separation_pairs: Sequence[tuple[float, float]] = (),
    ) -> None:
        super().__init__("; ".join(problems))
        self.problems = list(problems)
        self.headings = set(headings)
        self.separation_pairs = list(separation_pairs)


def median(values: Sequence[float]) -> float:
    """Median; the mean of the two middle values for an even count."""
    if not values:
        raise ValueError("median of no values")
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def calibrated_table(
    measurements: Sequence[tuple[float, Sequence[float]]],
    min_separation: float = DEFAULT_MIN_SEPARATION,
) -> DirectionTable:
    """Build a table from ``(heading_deg, [ratios...])`` captured at each position.

    Raises :class:`CalibrationError` when two neighbouring positions are closer
    than ``min_separation`` in ratio, when retained samples stray more than
    a quarter of the gap towards a neighbour, or when the lowest or highest
    position's samples stray more than half way towards the short or open
    threshold. Up to 37.5% of each position's samples, furthest from its median,
    are excluded from noise bounds; all samples remain in the median and any
    short or open fault rejects the table. A mislabelled position can still pass.

    Raises :class:`ValueError` when ``min_separation`` isn't a finite positive
    number or a position has fewer than ``MIN_CALIBRATION_SAMPLES`` samples,
    since either would silently disable a check.
    """
    min_separation = finite_number(min_separation, "min_separation", positive=True)
    positions = _summarise(measurements)
    _check_measured_separation(positions, min_separation)
    table = DirectionTable((h, m) for h, m, _, _ in positions)
    check_calibration_faults(measurements, table)
    _check_positions(positions, table, min_separation)
    return table


# (heading, median, lowest sample, highest sample)
_Position = tuple[float, float, float, float]


def _summarise(measurements: Sequence[tuple[float, Sequence[float]]]) -> list[_Position]:
    positions = []
    for heading, ratios in measurements:
        heading = finite_number(heading, "heading_deg")
        if len(ratios) < MIN_CALIBRATION_SAMPLES:
            raise ValueError(
                f"{heading} degrees has {len(ratios)} sample(s); at least "
                f"{MIN_CALIBRATION_SAMPLES} are needed to measure noise")
        # One NaN would make sorted(), min() and max() quietly wrong.
        ratios = [finite_number(r, f"sample at {heading:g} degrees") for r in ratios]
        mid = median(ratios)
        retained = sorted(ratios, key=lambda value: abs(value - mid))[
            :len(ratios) - calibration_transient_budget(len(ratios))
        ]
        positions.append((heading, mid, min(retained), max(retained)))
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
                    f"samples report a {fault} fault"
                )
                headings.add(heading)
    if problems:
        raise CalibrationError(problems, headings)


def _check_measured_separation(positions: list[_Position], min_separation: float) -> None:
    ordered = sorted(positions, key=lambda p: p[1])
    problems = []
    headings: set[float] = set()
    pairs = []
    for (h_lo, m_lo, _, _), (h_hi, m_hi, _, _) in zip(ordered, ordered[1:]):
        gap = m_hi - m_lo
        if gap < min_separation:
            pair = f"{compass_point(h_lo)} ({h_lo:g}) and {compass_point(h_hi)} ({h_hi:g})"
            problems.append(f"{pair} are only {gap:.4f} apart (minimum {min_separation:g})")
            headings.update((h_lo, h_hi))
            pairs.append((h_lo, h_hi))
    if problems:
        raise CalibrationError(problems, headings, pairs)


def _check_positions(
    positions: list[_Position], table: DirectionTable, min_separation: float,
    noise_sources: dict[float, tuple[dict[float, float], dict[float, float]]] | None = None,
) -> None:
    positions = sorted(positions, key=lambda p: p[1])
    problems = []
    affected: set[float] = set()

    def add_source(heading: float, high: bool, limit: float) -> None:
        if noise_sources is None or heading not in noise_sources:
            affected.add(heading)
            return
        contributions = noise_sources[heading][int(high)]
        sufficient = {source for source, drift in contributions.items() if drift > limit}
        affected.update(sufficient or {source for source, drift in contributions.items() if drift > 1e-12})

    for (h_lo, m_lo, _, max_lo), (h_hi, m_hi, min_hi, _) in zip(positions, positions[1:]):
        gap = m_hi - m_lo
        pair = f"{compass_point(h_lo)} ({h_lo:g}) and {compass_point(h_hi)} ({h_hi:g})"
        if gap < min_separation:
            problems.append(f"{pair} are only {gap:.4f} apart (minimum {min_separation:g})")
            affected.update((h_lo, h_hi))
            continue
        drift = max(max_lo - m_lo, m_hi - min_hi)
        if drift > NOISE_FRACTION * gap:
            problems.append(
                f"{pair}: samples stray {drift:.4f} towards each other, "
                f"more than {NOISE_FRACTION:g} of their {gap:.4f} gap"
            )
            if max_lo - m_lo > NOISE_FRACTION * gap:
                add_source(h_lo, True, NOISE_FRACTION * gap)
            if m_hi - min_hi > NOISE_FRACTION * gap:
                add_source(h_hi, False, NOISE_FRACTION * gap)

    # The fault thresholds come from the table itself, so the outermost
    # positions need the same 2x margin towards short and open.
    h_lo, m_lo, min_lo, _ = positions[0]
    room = m_lo - table.short_threshold
    if m_lo - min_lo > OUTER_FRACTION * room:
        add_source(h_lo, False, OUTER_FRACTION * room)
        problems.append(
            f"{compass_point(h_lo)} ({h_lo:g}): lowest sample {min_lo:.4f} is more than half way "
            f"to the short threshold {table.short_threshold:.4f}"
        )
    h_hi, m_hi, _, max_hi = positions[-1]
    room = table.open_threshold - m_hi
    if max_hi - m_hi > OUTER_FRACTION * room:
        add_source(h_hi, True, OUTER_FRACTION * room)
        problems.append(
            f"{compass_point(h_hi)} ({h_hi:g}): highest sample {max_hi:.4f} is more than half way "
            f"to the open threshold {table.open_threshold:.4f}"
        )
    if problems:
        raise CalibrationError(problems, affected)


def check_calibration_capture_noise(
    measurements: Sequence[tuple[float, Sequence[float]]],
    table: DirectionTable,
    min_separation: float,
) -> None:
    """Check individual capture bounds against an already validated table."""
    bounds = {heading: (low, high) for heading, _, low, high in _summarise(measurements)}
    if not set(bounds).issubset(dict(table.entries)):
        raise ValueError("capture contains a heading absent from the calibration table")
    positions = [
        (heading, ratio, *bounds.get(heading, (ratio, ratio)))
        for heading, ratio in table.entries
    ]
    _check_positions(positions, table, min_separation)


CARDINAL_HEADINGS: tuple[float, ...] = tuple(45.0 * i for i in range(8))
# Eight-mark inference assumes the readings are individual-switch positions.
# Reject a poor nominal fit rather than treating intermediate positions as marks.
MAX_CARDINAL_FIT_RMS = 0.05


def between_ratio(ratio_a: float, ratio_b: float, gain: float = 1.0) -> float:
    """Ratio at the position between two neighbouring marks.

    There the magnet closes both marks' switches, so their resistances are in
    parallel. With ``ratio = gain * R / (R + pull-up)`` that gives
    ``1/ratio = 1/ratio_a + 1/ratio_b - 1/gain``, whatever the pull-up value.
    ``gain`` is the measured ratio's scale error, 1 when the supply is exact.
    """
    if not (ratio_a > 0.0 and ratio_b > 0.0):
        raise ValueError(f"ratios {ratio_a:.4f} and {ratio_b:.4f} include a short")
    inverse = 1.0 / ratio_a + 1.0 / ratio_b - 1.0 / gain
    if not inverse > 1.0:
        raise ValueError(
            f"ratios {ratio_a:.4f} and {ratio_b:.4f} can't be two switches in parallel")
    return 1.0 / inverse


def fit_gain(
    measured: Sequence[tuple[float, float]],
    pullup_ohms: float = DEFAULT_PULLUP_OHMS,
) -> float:
    """Estimate the ratio's scale error from ``(heading, ratio)`` at the eight main marks.

    Fits ``ratio = gain / (1 + scale * pull-up / R)`` with ``R`` from the
    nominal table. ``scale`` absorbs pull-up tolerance; ``gain`` captures an
    assumed supply voltage that differs from the real one.
    """
    return _fit_gain_with_residual(measured, pullup_ohms, 0.0)[1]


def _fit_gain_with_residual(
    measured: Sequence[tuple[float, float]],
    pullup_ohms: float,
    rotation: float,
) -> tuple[float, float]:
    residual, gain, _ = _fit_nominal_model(measured, pullup_ohms, rotation)
    return residual, gain


def _fit_nominal_model(
    measured: Sequence[tuple[float, float]],
    pullup_ohms: float,
    rotation: float,
) -> tuple[float, float, float]:
    nominal = dict(NOMINAL_RESISTANCES)
    q = [pullup_ohms / nominal[(h + rotation) % 360.0] for h, _ in measured]
    r = [ratio for _, ratio in measured]

    def best(log_scale: float) -> tuple[float, float]:
        g = [1.0 / (1.0 + math.exp(log_scale) * x) for x in q]
        gain = sum(a * b for a, b in zip(r, g)) / sum(b * b for b in g)
        return sum((a - gain * b) ** 2 for a, b in zip(r, g)), gain

    low, high, steps = math.log(0.25), math.log(4.0), 400
    step = (high - low) / steps
    s = min((low + step * i for i in range(steps + 1)), key=lambda x: best(x)[0])
    while step > 1e-9:
        # Prefer the current point on a flat error curve so the step can shrink.
        nearest = min((s, s - step, s + step), key=lambda x: best(x)[0])
        if nearest == s:
            step /= 2.0
        s = nearest
    residual, gain = best(s)
    return residual, gain, math.exp(s)


def _best_nominal_fit(
    measured: Sequence[tuple[float, float]], pullup_ohms: float, rotations: Iterable[float],
) -> tuple[float, float, float]:
    rotation, (residual, gain) = min(
        ((rotation, _fit_gain_with_residual(measured, pullup_ohms, rotation))
         for rotation in rotations),
        key=lambda candidate: candidate[1][0],
    )
    return rotation, math.sqrt(residual / len(measured)), gain


def full_table_nominal_rotation(table: DirectionTable, pullup_ohms: float) -> float | None:
    """Estimate a 22.5-degree nominal offset, or None for a poor or ambiguous fit."""
    pullup_ohms = finite_number(pullup_ohms, "pullup_ohms", positive=True)
    expected = {heading for heading, _ in NOMINAL_RESISTANCES}
    if {heading for heading, _ in table.entries} != expected:
        raise ValueError("table must contain the 16 nominal headings")
    fits = sorted(
        (math.sqrt(residual / len(table.entries)), rotation)
        for rotation in expected
        for residual, _ in [_fit_gain_with_residual(table.entries, pullup_ohms, rotation)]
    )
    rms, rotation = fits[0]
    span = max(ratio for _, ratio in table.entries) - min(ratio for _, ratio in table.entries)
    if rms > min(MAX_CARDINAL_FIT_RMS, 0.05 * span) or fits[1][0] - rms < 0.02 * span:
        return None
    return rotation


def cardinal_model_candidates(
    measurements: Sequence[tuple[float, Sequence[float]]],
    pullup_ohms: float,
) -> list[tuple[float, float, float, float, float, float]]:
    """Rank omitted marks by RMS, heading, rotation, gain, scale and rotation-fit gap."""
    pullup_ohms = finite_number(pullup_ohms, "pullup_ohms", positive=True)
    positions = _summarise(measurements)
    if sorted(h for h, _, _, _ in positions) != list(CARDINAL_HEADINGS):
        raise ValueError("measure exactly the eight headings 0, 45, ..., 315 degrees")
    values = [(h, mid) for h, mid, _, _ in positions]
    candidates = []
    for omitted in CARDINAL_HEADINGS:
        remaining = [(heading, ratio) for heading, ratio in values if heading != omitted]
        fits = sorted(
            (math.sqrt(residual / len(remaining)), rotation, gain, scale)
            for rotation in CARDINAL_HEADINGS
            for residual, gain, scale in [_fit_nominal_model(remaining, pullup_ohms, rotation)]
        )
        rms, rotation, gain, scale = fits[0]
        candidates.append((rms, omitted, rotation, gain, scale, fits[1][0] - rms))
    return sorted(candidates)


def inferred_cardinal_candidate(
    pullup_ohms: float,
    candidates: list[tuple[float, float, float, float, float, float]],
) -> tuple[float, float, float] | None:
    """Propose one model replacement; the complete table must still be validated."""
    if len(candidates) < 2:
        return None
    rms, heading, rotation, gain, scale, rotation_gap = candidates[0]
    if (rms > 0.015 or candidates[1][0] - rms < 0.005
            or candidates[1][0] < 2 * rms or rotation_gap < 0.01):
        return None
    resistance = dict(NOMINAL_RESISTANCES)[(heading + rotation) % 360.0]
    ratio = gain / (1.0 + scale * pullup_ohms / resistance)
    return heading, ratio, rotation


def calibrated_table_from_cardinals(
    measurements: Sequence[tuple[float, Sequence[float]]],
    min_separation: float = DEFAULT_MIN_SEPARATION,
    pullup_ohms: float = DEFAULT_PULLUP_OHMS,
) -> DirectionTable:
    """Build a 16-position table from samples at N, NE, E, SE, S, SW, W and NW.

    Each in-between position is inferred with :func:`between_ratio`, using a
    gain fitted to the best of eight nominal rotations. Its noise bounds come
    from its neighbours' retained samples. Every check in :func:`calibrated_table`
    runs on all 16 positions. The inference assumes a vane wired like the
    nominal one, with resistors within a few percent of their nominal values.
    """
    return calibrated_table_from_cardinals_with_rotation(
        measurements, min_separation, pullup_ohms
    )[0]


def calibrated_table_from_cardinals_with_rotation(
    measurements: Sequence[tuple[float, Sequence[float]]],
    min_separation: float = DEFAULT_MIN_SEPARATION,
    pullup_ohms: float = DEFAULT_PULLUP_OHMS,
) -> tuple[DirectionTable, float]:
    """Return the inferred table and best-fit nominal electrical offset in degrees.

    Add the offset to a measured heading to obtain its nominal electrical
    heading. The offset is a fit, not a measured physical mounting angle.
    The assumptions and validation match :func:`calibrated_table_from_cardinals`.
    """
    min_separation = finite_number(min_separation, "min_separation", positive=True)
    pullup_ohms = finite_number(pullup_ohms, "pullup_ohms", positive=True)
    measured = _summarise(measurements)
    headings = sorted(h % 360.0 for h, _, _, _ in measured)
    if headings != list(CARDINAL_HEADINGS):
        raise ValueError("measure exactly the eight headings 0, 45, ..., 315 degrees")
    for heading, mid, _, _ in measured:
        if not 0.0 < mid < 1.0:
            raise ValueError(f"ratios must be between 0 and 1, not {mid:.4f} at {heading:g} degrees")
    _check_measured_separation(measured, min_separation)
    median_measurements = [(h, m) for h, m, _, _ in measured]
    rotation, fit_rms, gain = _best_nominal_fit(median_measurements, pullup_ohms, CARDINAL_HEADINGS)
    if fit_rms > MAX_CARDINAL_FIT_RMS:
        raise CalibrationError([
            f"Eight-mark readings do not fit the nominal switch pattern "
            f"(ratio RMS error {fit_rms:.4f}); remeasure suspect positions or use --all-positions"
        ])
    by_heading = {h % 360.0: p for h, *p in measured}
    positions: list[_Position] = list(measured)
    noise_sources: dict[float, tuple[dict[float, float], dict[float, float]]] = {}
    for heading in CARDINAL_HEADINGS:
        neighbour = (heading + 45.0) % 360.0
        a, b = by_heading[heading], by_heading[neighbour]
        try:
            mid, low, high = (between_ratio(x, y, gain) for x, y in zip(a, b))
            noise_sources[heading + 22.5] = (
                {heading: mid - between_ratio(a[1], b[0], gain),
                 neighbour: mid - between_ratio(a[0], b[1], gain)},
                {heading: between_ratio(a[2], b[0], gain) - mid,
                 neighbour: between_ratio(a[0], b[2], gain) - mid},
            )
        except ValueError as error:
            raise CalibrationError(
                [f"{compass_point(heading + 22.5)}: {error}"],
                [heading, (heading + 45.0) % 360.0],
            ) from None
        positions.append((heading + 22.5, mid, low, high))
    _check_measured_separation(positions, min_separation)
    table = DirectionTable((h, m) for h, m, _, _ in positions)
    check_calibration_faults(measurements, table)
    _check_positions(positions, table, min_separation, noise_sources)
    return table, rotation


# A mark votes only if its median is this close to a published position: half
# the published closest gap (0.0161), so the nearest match is unambiguous.
ROTATION_MATCH_TOLERANCE = 0.008
# Of the eight marks, at least this many must name the same rotation.
MIN_AGREEING_MARKS = 6


@dataclass(frozen=True)
class MarkVote:
    """One mark's median and the rotation it implies, or None if it matches nothing."""

    heading: float
    ratio: float
    published_heading: float | None
    published_ratio: float | None
    offset: float | None


@dataclass(frozen=True)
class RotationVote:
    """Outcome of matching eight marks to the published table.

    ``rotation`` and ``table`` are None unless enough marks agree; ``problems``
    explains why not, and ``disagreeing`` lists the marks to redo.
    """

    marks: tuple[MarkVote, ...]
    rotation: float | None
    agreeing: int
    runner_up: tuple[float, int] | None
    table: DirectionTable | None
    problems: tuple[str, ...]
    disagreeing: tuple[float, ...]

    @property
    def unmatched_count(self) -> int:
        """How many marks matched no published position and so did not vote."""
        return sum(1 for m in self.marks if m.offset is None)

    @property
    def max_difference(self) -> float | None:
        """Largest ratio difference from the published value among agreeing marks."""
        diffs = [abs(m.ratio - m.published_ratio) for m in self.marks
                 if m.offset == self.rotation and m.published_ratio is not None]
        return max(diffs) if diffs else None


def rotated_published_table(
    rotation: float, pullup_ohms: float = DEFAULT_PULLUP_OHMS,
) -> DirectionTable:
    """The published table with each heading's ratio taken ``rotation`` degrees along."""
    published = dict(NOMINAL_RESISTANCES)
    return DirectionTable(
        (heading, divider_ratio(published[(heading + rotation) % 360.0], pullup_ohms))
        for heading, _ in NOMINAL_RESISTANCES
    )


def rotation_vote(
    measurements: Sequence[tuple[float, Sequence[float]]],
    pullup_ohms: float = DEFAULT_PULLUP_OHMS,
) -> RotationVote:
    """Let each of the eight marks name the rotation of the published table.

    A mark's median is matched to the nearest published ratio; the difference
    between that position and the mark's heading is its vote. Marks are judged
    independently, so redoing one mark never changes another's vote.
    """
    pullup_ohms = finite_number(pullup_ohms, "pullup_ohms", positive=True)
    published = DirectionTable.from_resistances(pullup_ohms=pullup_ohms).entries
    marks = []
    for heading, ratios in measurements:
        heading = finite_number(heading, "heading_deg") % 360.0
        ratios = [finite_number(r, f"sample at {heading:g} degrees") for r in ratios]
        if not ratios:
            raise ValueError(f"{heading:g} degrees has no samples")
        mid = median(ratios)
        near_heading, near_ratio = min(published, key=lambda entry: abs(entry[1] - mid))
        matched = abs(mid - near_ratio) <= ROTATION_MATCH_TOLERANCE
        marks.append(MarkVote(
            heading, mid,
            near_heading if matched else None,
            near_ratio if matched else None,
            (near_heading - heading) % 360.0 if matched else None,
        ))
    if sorted(m.heading for m in marks) != list(CARDINAL_HEADINGS):
        raise ValueError("measure exactly the eight headings 0, 45, ..., 315 degrees")

    counts: dict[float, int] = {}
    for mark in marks:
        if mark.offset is not None:
            counts[mark.offset] = counts.get(mark.offset, 0) + 1
    ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    winner, agreeing = ranked[0] if ranked else (None, 0)
    runner_up = ranked[1] if len(ranked) > 1 else None
    unmatched = [m.heading for m in marks if m.offset is None]
    dissenting = tuple(m.heading for m in marks if m.offset != winner)

    problems: list[str] = []
    if winner is None or agreeing < MIN_AGREEING_MARKS or (runner_up and runner_up[1] == agreeing):
        problems.append(
            f"Only {agreeing} of {len(marks)} marks agree on a rotation of the published table "
            f"(need {MIN_AGREEING_MARKS}); redo the marks that disagree."
        )
        if unmatched:
            published_table = DirectionTable(published)
            faults = {
                m.heading: published_table.match(m.ratio)[1] for m in marks if m.heading in unmatched
            }
            wiring = ", ".join(
                f"{compass_point(h)} ({h:g}) reads {fault}" for h, fault in sorted(faults.items()) if fault
            )
            if wiring:
                problems.append(f"{wiring}; check the vane wiring.")
            others = sorted(h for h, fault in faults.items() if not fault)
            if others:
                names = ", ".join(f"{compass_point(h)} ({h:g})" for h in others)
                problems.append(
                    f"{names}: ratio matches no published position within {ROTATION_MATCH_TOLERANCE:g}. "
                    "Check the mark, the pull-up value and the supply-sense jumper "
                    "(--supply-channel); use --all-positions if this vane isn't the published type."
                )
    if problems:
        return RotationVote(tuple(marks), None, agreeing, runner_up, None,
                            tuple(problems), tuple(sorted(dissenting)))
    assert winner is not None
    return RotationVote(
        tuple(marks), winner, agreeing, runner_up,
        rotated_published_table(winner, pullup_ohms), (), tuple(sorted(dissenting)),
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
    measured = _summarise(measurements)
    if sorted(h % 360.0 for h, _, _, _ in measured) != list(CARDINAL_HEADINGS):
        raise ValueError("measure exactly the eight headings 0, 45, ..., 315 degrees")
    for heading, mid, _, _ in measured:
        if not 0.0 < mid < 1.0:
            raise ValueError(f"ratios must be between 0 and 1, not {mid:.4f} at {heading:g} degrees")
    _check_measured_separation(measured, min_separation)
    by_heading = {h % 360.0: mid for h, mid, _, _ in measured}
    positions: list[_Position] = list(measured)
    for heading in CARDINAL_HEADINGS:
        neighbour = (heading + 45.0) % 360.0
        try:
            mid = between_ratio(by_heading[heading], by_heading[neighbour])
        except ValueError as error:
            raise CalibrationError(
                [f"{compass_point(heading + 22.5)}: {error}"], [heading, neighbour],
            ) from None
        positions.append((heading + 22.5, mid, mid, mid))
    _check_measured_separation(positions, min_separation)
    table = DirectionTable((h, m) for h, m, _, _ in positions)
    check_calibration_faults(measurements, table)
    return table
