"""Magnetic declination from the World Magnetic Model (WMM2025).

The coefficients are the public-domain NOAA/NGA WMM2025 set, valid 2025.0 to
2030.0. Outside that range the value is extrapolated and gets less accurate.
Only declination is computed, which is all the setup workflow needs.
"""

from __future__ import annotations

import math

EPOCH = 2025.0
VALID_FROM = 2025.0
VALID_TO = 2030.0

# n, m, g, h, g-dot, h-dot (nT and nT/year)
_COEFFICIENTS = """
  1  0  -29351.8       0.0       12.0        0.0
  1  1   -1410.8    4545.4        9.7      -21.5
  2  0   -2556.6       0.0      -11.6        0.0
  2  1    2951.1   -3133.6       -5.2      -27.7
  2  2    1649.3    -815.1       -8.0      -12.1
  3  0    1361.0       0.0       -1.3        0.0
  3  1   -2404.1     -56.6       -4.2        4.0
  3  2    1243.8     237.5        0.4       -0.3
  3  3     453.6    -549.5      -15.6       -4.1
  4  0     895.0       0.0       -1.6        0.0
  4  1     799.5     278.6       -2.4       -1.1
  4  2      55.7    -133.9       -6.0        4.1
  4  3    -281.1     212.0        5.6        1.6
  4  4      12.1    -375.6       -7.0       -4.4
  5  0    -233.2       0.0        0.6        0.0
  5  1     368.9      45.4        1.4       -0.5
  5  2     187.2     220.2        0.0        2.2
  5  3    -138.7    -122.9        0.6        0.4
  5  4    -142.0      43.0        2.2        1.7
  5  5      20.9     106.1        0.9        1.9
  6  0      64.4       0.0       -0.2        0.0
  6  1      63.8     -18.4       -0.4        0.3
  6  2      76.9      16.8        0.9       -1.6
  6  3    -115.7      48.8        1.2       -0.4
  6  4     -40.9     -59.8       -0.9        0.9
  6  5      14.9      10.9        0.3        0.7
  6  6     -60.7      72.7        0.9        0.9
  7  0      79.5       0.0       -0.0        0.0
  7  1     -77.0     -48.9       -0.1        0.6
  7  2      -8.8     -14.4       -0.1        0.5
  7  3      59.3      -1.0        0.5       -0.8
  7  4      15.8      23.4       -0.1        0.0
  7  5       2.5      -7.4       -0.8       -1.0
  7  6     -11.1     -25.1       -0.8        0.6
  7  7      14.2      -2.3        0.8       -0.2
  8  0      23.2       0.0       -0.1        0.0
  8  1      10.8       7.1        0.2       -0.2
  8  2     -17.5     -12.6        0.0        0.5
  8  3       2.0      11.4        0.5       -0.4
  8  4     -21.7      -9.7       -0.1        0.4
  8  5      16.9      12.7        0.3       -0.5
  8  6      15.0       0.7        0.2       -0.6
  8  7     -16.8      -5.2       -0.0        0.3
  8  8       0.9       3.9        0.2        0.2
  9  0       4.6       0.0       -0.0        0.0
  9  1       7.8     -24.8       -0.1       -0.3
  9  2       3.0      12.2        0.1        0.3
  9  3      -0.2       8.3        0.3       -0.3
  9  4      -2.5      -3.3       -0.3        0.3
  9  5     -13.1      -5.2        0.0        0.2
  9  6       2.4       7.2        0.3       -0.1
  9  7       8.6      -0.6       -0.1       -0.2
  9  8      -8.7       0.8        0.1        0.4
  9  9     -12.9      10.0       -0.1        0.1
 10  0      -1.3       0.0        0.1        0.0
 10  1      -6.4       3.3        0.0        0.0
 10  2       0.2       0.0        0.1       -0.0
 10  3       2.0       2.4        0.1       -0.2
 10  4      -1.0       5.3       -0.0        0.1
 10  5      -0.6      -9.1       -0.3       -0.1
 10  6      -0.9       0.4        0.0        0.1
 10  7       1.5      -4.2       -0.1        0.0
 10  8       0.9      -3.8       -0.1       -0.1
 10  9      -2.7       0.9       -0.0        0.2
 10 10      -3.9      -9.1       -0.0       -0.0
 11  0       2.9       0.0        0.0        0.0
 11  1      -1.5       0.0       -0.0       -0.0
 11  2      -2.5       2.9        0.0        0.1
 11  3       2.4      -0.6        0.0       -0.0
 11  4      -0.6       0.2        0.0        0.1
 11  5      -0.1       0.5       -0.1       -0.0
 11  6      -0.6      -0.3        0.0       -0.0
 11  7      -0.1      -1.2       -0.0        0.1
 11  8       1.1      -1.7       -0.1       -0.0
 11  9      -1.0      -2.9       -0.1        0.0
 11 10      -0.2      -1.8       -0.1        0.0
 11 11       2.6      -2.3       -0.1        0.0
 12  0      -2.0       0.0        0.0        0.0
 12  1      -0.2      -1.3        0.0       -0.0
 12  2       0.3       0.7       -0.0        0.0
 12  3       1.2       1.0       -0.0       -0.1
 12  4      -1.3      -1.4       -0.0        0.1
 12  5       0.6      -0.0       -0.0       -0.0
 12  6       0.6       0.6        0.1       -0.0
 12  7       0.5      -0.1       -0.0       -0.0
 12  8      -0.1       0.8        0.0        0.0
 12  9      -0.4       0.1        0.0       -0.0
 12 10      -0.2      -1.0       -0.1       -0.0
 12 11      -1.3       0.1       -0.0        0.0
 12 12      -0.7       0.2       -0.1       -0.1
"""

_DEGREE = 12
_A = 6378.137                 # WGS84 semi-major axis, km
_F = 1.0 / 298.257223563
_E2 = _F * (2.0 - _F)
_RE = 6371.2                  # geomagnetic reference radius, km


def _parse() -> dict[tuple[int, int], tuple[float, float, float, float]]:
    table = {}
    for line in _COEFFICIENTS.strip().splitlines():
        n, m, g, h, gdot, hdot = line.split()
        table[(int(n), int(m))] = (float(g), float(h), float(gdot), float(hdot))
    return table


_TABLE = _parse()


def declination_degrees(lat_deg: float, lon_deg: float, year: float) -> float:
    """Magnetic declination in degrees, east of true north positive, at sea level.

    ``year`` is a decimal year such as 2026.97.
    """
    if not (-90.0 <= lat_deg <= 90.0):
        raise ValueError(f"latitude must be between -90 and 90, not {lat_deg!r}")
    if not (-360.0 <= lon_deg <= 360.0):
        raise ValueError(f"longitude must be between -360 and 360, not {lon_deg!r}")
    lat = math.radians(lat_deg)
    lon = math.radians(lon_deg)

    # Geodetic to geocentric latitude and radius.
    radius_of_curvature = _A / math.sqrt(1.0 - _E2 * math.sin(lat) ** 2)
    p = radius_of_curvature * math.cos(lat)
    z = radius_of_curvature * (1.0 - _E2) * math.sin(lat)
    r = math.hypot(p, z)
    geocentric = math.asin(z / r)
    x = math.sin(geocentric)          # cos of the colatitude
    s = math.cos(geocentric)          # sin of the colatitude

    # Schmidt semi-normalised associated Legendre functions and their
    # derivatives with respect to colatitude.
    legendre = {(0, 0): 1.0}
    derivative = {(0, 0): 0.0}
    for n in range(1, _DEGREE + 1):
        for m in range(0, n + 1):
            if n == m:
                scale = 1.0 if n == 1 else math.sqrt((2 * n - 1) / (2.0 * n))
                legendre[(n, m)] = scale * s * legendre[(n - 1, m - 1)]
                derivative[(n, m)] = scale * (
                    x * legendre[(n - 1, m - 1)] + s * derivative[(n - 1, m - 1)]
                )
            else:
                a = 2 * n - 1
                b = math.sqrt((n - 1 + m) * (n - 1 - m))
                c = math.sqrt(n * n - m * m)
                p1 = legendre.get((n - 2, m), 0.0)
                d1 = derivative.get((n - 2, m), 0.0)
                legendre[(n, m)] = (a * x * legendre[(n - 1, m)] - b * p1) / c
                derivative[(n, m)] = (
                    a * (x * derivative[(n - 1, m)] - s * legendre[(n - 1, m)]) - b * d1
                ) / c

    dt = year - EPOCH
    north = east = down = 0.0
    for (n, m), (g, h, gdot, hdot) in _TABLE.items():
        gt = g + gdot * dt
        ht = h + hdot * dt
        radial = (_RE / r) ** (n + 2)
        cos_m = math.cos(m * lon)
        sin_m = math.sin(m * lon)
        north += radial * (gt * cos_m + ht * sin_m) * derivative[(n, m)]
        east += radial * m * (gt * sin_m - ht * cos_m) * legendre[(n, m)]
        down -= radial * (n + 1) * (gt * cos_m + ht * sin_m) * legendre[(n, m)]
    east /= s

    # Rotate from geocentric back to geodetic components.
    psi = geocentric - lat
    north_geodetic = north * math.cos(psi) - down * math.sin(psi)
    return math.degrees(math.atan2(east, north_geodetic))
