"""Find a rough location from the system time zone, and the magnetic declination there.

Nothing here touches the network. The time zone comes from the Pi's own
configuration, its coordinates from the tz database table that ships with
Debian, and the declination from the bundled World Magnetic Model.
"""

from __future__ import annotations

import datetime
import os
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from ._wmm import VALID_FROM, VALID_TO, declination_degrees

ZONE_TABLES: tuple[str, ...] = (
    "/usr/share/zoneinfo/zone.tab",
    "/usr/share/zoneinfo/zone1970.tab",
)
TIMEZONE_FILE = "/etc/timezone"
LOCALTIME_LINK = "/etc/localtime"

_ISO_6709 = re.compile(
    r"^(?P<ns>[+-])(?P<lat>\d{4}(?:\d{2})?)(?P<ew>[+-])(?P<lon>\d{5}(?:\d{2})?)$"
)


@dataclass(frozen=True)
class DetectedDeclination:
    zone: str
    latitude: float
    longitude: float
    degrees: float
    year: float

    @property
    def place(self) -> str:
        ns = "N" if self.latitude >= 0 else "S"
        ew = "E" if self.longitude >= 0 else "W"
        return f"{abs(self.latitude):.1f} deg {ns}, {abs(self.longitude):.1f} deg {ew}"

    @property
    def outside_model_years(self) -> bool:
        return not (VALID_FROM <= self.year <= VALID_TO)


def timezone_name(
    environ: dict[str, str] | None = None,
    timezone_file: str = TIMEZONE_FILE,
    localtime_link: str = LOCALTIME_LINK,
) -> str | None:
    """The configured IANA time zone name, such as ``Australia/Brisbane``, if known."""
    env = os.environ if environ is None else environ
    value = env.get("TZ", "").lstrip(":").strip()
    if value:
        return value
    try:
        first = Path(timezone_file).read_text(encoding="utf-8").strip().splitlines()
        if first and first[0].strip():
            return first[0].strip()
    except OSError:
        pass
    try:
        target = os.readlink(localtime_link)
    except OSError:
        return None
    marker = "zoneinfo/"
    return target.split(marker, 1)[1] if marker in target else None


def _from_iso_6709(text: str) -> tuple[float, float] | None:
    match = _ISO_6709.match(text)
    if match is None:
        return None

    def degrees(digits: str, degree_width: int) -> float:
        whole = int(digits[:degree_width])
        minutes = int(digits[degree_width:degree_width + 2])
        seconds = int(digits[degree_width + 2:] or 0)
        return whole + minutes / 60.0 + seconds / 3600.0

    latitude = degrees(match["lat"], 2) * (1 if match["ns"] == "+" else -1)
    longitude = degrees(match["lon"], 3) * (1 if match["ew"] == "+" else -1)
    return latitude, longitude


def zone_coordinates(
    zone: str, tables: Sequence[str] = ZONE_TABLES,
) -> tuple[float, float] | None:
    """Latitude and longitude of a time zone's principal location, from the tz tables."""
    for table in tables:
        try:
            lines = Path(table).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            if not line or line.startswith("#"):
                continue
            columns = line.split("\t")
            if len(columns) >= 3 and columns[2] == zone:
                found = _from_iso_6709(columns[1])
                if found is not None:
                    return found
    return None


def decimal_year(today: datetime.date | None = None) -> float:
    today = today or datetime.date.today()
    days = 366 if (today.year % 4 == 0 and (today.year % 100 != 0 or today.year % 400 == 0)) else 365
    return today.year + (today.timetuple().tm_yday - 1) / days


def detect_declination(
    today: datetime.date | None = None,
    zone: str | None = None,
    tables: Sequence[str] = ZONE_TABLES,
) -> DetectedDeclination | None:
    """Magnetic declination near the Pi, or None when the time zone gives no location."""
    if zone is None:
        zone = timezone_name()
    if not zone:
        return None
    coordinates = zone_coordinates(zone, tables)
    if coordinates is None:
        return None
    year = decimal_year(today)
    return DetectedDeclination(
        zone, coordinates[0], coordinates[1],
        declination_degrees(coordinates[0], coordinates[1], year), year,
    )
