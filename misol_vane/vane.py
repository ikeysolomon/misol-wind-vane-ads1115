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
from dataclasses import dataclass
from typing import Iterable, List, Optional, Protocol, Sequence, Tuple

DEFAULT_PULLUP_OHMS = 10_000.0

# Nominal heading (degrees) -> vane resistance (ohms), from the Argent Data
# Systems / SparkFun SEN-15901 weather meter datasheet. MISOL publishes no table;
# the MS-WH-SP-WD is assumed to be the same OEM vane. Calibrate to replace it
# with measured ratios.
NOMINAL_RESISTANCES: Tuple[Tuple[float, float], ...] = (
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


def divider_ratio(resistance_ohms: float, pullup_ohms: float) -> float:
    return resistance_ohms / (resistance_ohms + pullup_ohms)


def compass_point(heading_deg: float) -> str:
    return COMPASS_POINTS[int(((heading_deg % 360.0) + 11.25) // 22.5) % 16]


def circular_mean(headings_deg: Iterable[float]) -> Optional[float]:
    """Return the mean direction, or None when the headings cancel out."""
    x = y = 0.0
    count = 0
    for heading in headings_deg:
        rad = math.radians(heading)
        x += math.cos(rad)
        y += math.sin(rad)
        count += 1
    if count == 0 or math.hypot(x, y) / count < 1e-6:
        return None
    return round(math.degrees(math.atan2(y, x)), 9) % 360.0


@dataclass(frozen=True)
class VaneReading:
    ratio: float
    heading_deg: Optional[float]
    compass: Optional[str]
    raw_heading_deg: Optional[float]
    fault: Optional[str] = None
    voltage: Optional[float] = None
    supply_voltage: Optional[float] = None

    def as_dict(self) -> dict:
        return {
            "heading_deg": self.heading_deg,
            "compass": self.compass,
            "raw_heading_deg": self.raw_heading_deg,
            "ratio": round(self.ratio, 5),
            "voltage": None if self.voltage is None else round(self.voltage, 5),
            "supply_voltage": None if self.supply_voltage is None else round(self.supply_voltage, 5),
            "fault": self.fault,
        }


class DirectionTable:
    """Maps divider ratios to vane headings by nearest match."""

    def __init__(self, entries: Iterable[Tuple[float, float]]) -> None:
        """``entries`` are ``(heading_deg, ratio)`` pairs."""
        pairs = sorted(((float(h) % 360.0, float(r)) for h, r in entries), key=lambda p: p[1])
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
        self.entries: List[Tuple[float, float]] = pairs

    @classmethod
    def from_resistances(
        cls,
        resistances: Iterable[Tuple[float, float]] = NOMINAL_RESISTANCES,
        pullup_ohms: float = DEFAULT_PULLUP_OHMS,
    ) -> "DirectionTable":
        if pullup_ohms <= 0:
            raise ValueError("pullup_ohms must be positive")
        return cls((h, divider_ratio(r, pullup_ohms)) for h, r in resistances)

    @property
    def min_separation(self) -> float:
        """Smallest ratio gap between two headings. Noise must stay under half of it."""
        return min(b - a for (_, a), (_, b) in zip(self.entries, self.entries[1:]))

    @property
    def supply_tolerance(self) -> float:
        """Largest relative supply error (assumed vs real) that still decodes every heading."""
        return min((b - a) / (2.0 * b) for (_, a), (_, b) in zip(self.entries, self.entries[1:]))

    @property
    def open_threshold(self) -> float:
        return (self.entries[-1][1] + 1.0) / 2.0

    @property
    def short_threshold(self) -> float:
        return self.entries[0][1] / 2.0

    def match(self, ratio: float) -> Tuple[Optional[float], Optional[str]]:
        """Return ``(heading, fault)`` for a ratio."""
        if ratio >= self.open_threshold:
            return None, FAULT_OPEN
        if ratio <= self.short_threshold:
            return None, FAULT_SHORT
        heading, _ = min(self.entries, key=lambda entry: abs(entry[1] - ratio))
        return heading, None

    def to_json(self) -> str:
        entries = sorted(self.entries)
        return json.dumps(
            {"entries": [{"heading_deg": h, "ratio": round(r, 6)} for h, r in entries]},
            indent=2,
        )

    @classmethod
    def from_json(cls, text: str) -> "DirectionTable":
        data = json.loads(text)
        return cls((e["heading_deg"], e["ratio"]) for e in data["entries"])


class WindVane:
    """Reads the vane from one ADC channel.

    With ``supply_channel`` set, the divider supply is measured on every read
    (wire that channel's signal pin to its VCC pin). Otherwise ``supply_voltage``
    is assumed.
    """

    def __init__(
        self,
        adc: VoltageSource,
        channel: int = 0,
        supply_voltage: float = 3.3,
        supply_channel: Optional[int] = None,
        table: Optional[DirectionTable] = None,
        offset_deg: float = 0.0,
    ) -> None:
        if supply_channel is not None and supply_channel == channel:
            raise ValueError("supply_channel must differ from the vane channel")
        if supply_voltage <= 0:
            raise ValueError("supply_voltage must be positive")
        self.adc = adc
        self.channel = channel
        self.supply_voltage = supply_voltage
        self.supply_channel = supply_channel
        self.table = table or DirectionTable.from_resistances()
        self.offset_deg = offset_deg

    def read_ratio(self) -> Tuple[float, float, float]:
        voltage = self.adc.read_voltage(self.channel)
        supply = self.supply_voltage
        if self.supply_channel is not None:
            supply = self.adc.read_voltage(self.supply_channel)
            if supply <= 0.1:
                raise RuntimeError(f"supply channel {self.supply_channel} reads {supply:.3f} V")
        return voltage / supply, voltage, supply

    def read(self) -> VaneReading:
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

    def read_average(self, samples: int, sleep=None, interval: float = 0.0) -> Optional[float]:
        """Return the circular mean of ``samples`` good readings, or None if none were good."""
        headings = []
        for index in range(samples):
            reading = self.read()
            if reading.heading_deg is not None:
                headings.append(reading.heading_deg)
            if sleep is not None and interval > 0 and index + 1 < samples:
                sleep(interval)
        return circular_mean(headings)


def calibrated_table(measurements: Sequence[Tuple[float, Sequence[float]]]) -> DirectionTable:
    """Build a table from ``(heading_deg, [ratios...])`` captured at each position."""
    entries = []
    for heading, ratios in measurements:
        if not ratios:
            raise ValueError(f"no samples recorded for {heading} degrees")
        ordered = sorted(ratios)
        entries.append((heading, ordered[len(ordered) // 2]))
    return DirectionTable(entries)
