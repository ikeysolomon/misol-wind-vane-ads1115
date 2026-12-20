"""Reproduce every number quoted in README.md and docs/hardware.md.

Datasheet constants are named with their source so a reviewer can check them.
"""

import pytest

from misol_vane.vane import (
    DEFAULT_PULLUP_OHMS,
    NOMINAL_RESISTANCES,
    DirectionTable,
    WindVane,
    compass_point,
    divider_ratio,
)

# TI ADS1115 datasheet SBAS444E, 5.1 Absolute Maximum Ratings and 5.5 Electrical Characteristics.
ADS_INPUT_MARGIN_V = 0.3            # AINx may not exceed VDD + 0.3 V
ADS_OPERATING_UA = 150.0            # IVDD typical, converting
ADS_POWER_DOWN_UA = 0.5             # IVDD typical, power-down
ADS_ZCM_4V096 = 6e6                 # common-mode input impedance on +/-4.096 V, ohms
ADS_ZDIFF_4V096 = 15e6              # differential input impedance on +/-4.096 V, ohms
DATA_RATE_SPS = 128                 # conversion time is 1 / DR (section 7.3.6)
# TI LP5907 datasheet SNVS798Q: quiescent current, enabled.
LP5907_IQ_UA = 12.0
# DFRobot DFR0553 schematic V1.0: R5-R8 in series with A0-A3.
DFR0553_SERIES_OHMS = 300.0

PULLUP = DEFAULT_PULLUP_OHMS
TABLE = DirectionTable.from_resistances()
OHMS = [r for _, r in NOMINAL_RESISTANCES]


def counts(volts, full_scale):
    return volts / (full_scale / 32768)


# rrochati/weather-station @5433edb, modules/windvane.py VOLTAGE_TO_DIR: a SparkFun
# vane on a DFR0553 with a 10 kOhm divider at 3.3 V. Keys are volts; their labels are
# deliberately not used, because they don't line up with the nominal headings.
RROCHATI_VOLTS = [0.252, 0.254, 0.441, 0.602, 0.763, 1.043, 1.260, 1.261,
                  1.802, 1.974, 2.255, 2.356, 2.437, 2.681, 2.858, 2.973]


def test_third_party_field_data_fits_the_nominal_table():
    published_pullup = 10_000.0
    inverted = {h: 3.3 * published_pullup / (r + published_pullup) for h, r in NOMINAL_RESISTANCES}
    nearest = [min(inverted.items(), key=lambda kv: abs(kv[1] - v)) for v in RROCHATI_VOLTS]
    errors = [abs(v - level) for v, (_, level) in zip(RROCHATI_VOLTS, nearest)]
    assert sum(e < 0.040 for e in errors) == 14
    close = {h for (h, _), e in zip(nearest, errors) if e < 0.012}
    assert {270.0, 315.0, 0.0, 337.5, 225.0, 45.0} <= close
    assert len({h for h, _ in nearest}) == 12
    # The 40 mV window is wider than the closest gap in either orientation, so the
    # fit shows resemblance, not identification of every position.
    levels = sorted(inverted.values())
    assert min(b - a for a, b in zip(levels, levels[1:])) * 1000 == pytest.approx(30.0, abs=0.5)
    assert 0.040 > DirectionTable.from_resistances(pullup_ohms=published_pullup).min_separation * 3.3
    # The conventional orientation (vane to ground) fits far worse.
    normal = [3.3 * r / (r + published_pullup) for r in OHMS]
    assert sum(min(abs(v - n) for n in normal) < 0.040 for v in RROCHATI_VOLTS) == 8


def test_closest_pair_and_pullup_alternatives():
    assert TABLE.min_separation * 3.3 * 1000 == pytest.approx(53.0, abs=0.1)
    assert counts(TABLE.min_separation * 3.3, 4.096) == pytest.approx(424, abs=0.5)
    gap = lambda pullup: DirectionTable.from_resistances(pullup_ohms=pullup).min_separation * 3.3 * 1000
    assert gap(10_000) == pytest.approx(30.0, abs=0.05)
    assert gap(22_000) == pytest.approx(15.0, abs=0.05)
    assert DirectionTable.from_resistances(pullup_ohms=10_000).supply_tolerance == pytest.approx(
        0.0244, abs=0.00005)


def test_supply_tolerance_example():
    assert TABLE.supply_tolerance == pytest.approx(0.0135, abs=0.00005)

    def reads(rail):
        volts = rail * divider_ratio(16_000, PULLUP)    # SW, with the code assuming 3.3 V
        return WindVane(_Fixed(volts), supply_voltage=3.3).read().compass

    assert reads(3.26) == "SW"      # 1.21 % low: inside the tolerance
    assert reads(3.25) == "WSW"     # 1.52 % low: misread


def test_supply_tolerance_is_limited_by_n_and_wnw():
    pairs = zip(TABLE.entries, TABLE.entries[1:])
    limiting = min(
        pairs,
        key=lambda pair: (pair[1][1] - pair[0][1]) / (2.0 * pair[1][1]),
    )
    low, high = limiting
    tolerance = (high[1] - low[1]) / (2.0 * high[1])

    assert {compass_point(low[0]), compass_point(high[0])} == {"N", "WNW"}
    assert high[1] - low[1] == pytest.approx(0.0243, abs=0.00005)
    assert tolerance == TABLE.supply_tolerance == pytest.approx(0.0135, abs=0.00005)


def test_divider_current_and_power():
    def span(volts):
        return volts / (PULLUP + max(OHMS)), volts / (PULLUP + min(OHMS))

    lo, hi = span(3.3)
    assert (lo * 1e6, hi * 1e6) == pytest.approx((26.5, 612.5), abs=0.05)
    assert (lo * 3.3 * 1e3, hi * 3.3 * 1e3) == pytest.approx((0.087, 2.021), abs=0.001)


def test_board_idle_and_conversion_current():
    per_conversion_s = 1 / DATA_RATE_SPS
    one_channel = ADS_OPERATING_UA * per_conversion_s       # average at 1 reading/s
    with_supply_channel = 2 * one_channel
    assert one_channel == pytest.approx(1.17, abs=0.01)
    assert with_supply_channel == pytest.approx(2.34, abs=0.01)
    assert ADS_POWER_DOWN_UA + LP5907_IQ_UA == pytest.approx(12.5)


def test_dfrobot_published_current_versus_estimate():
    # DFRobot DFR0553 product page: "Operating Current: 2~3mA".
    estimate_ua = ADS_POWER_DOWN_UA + LP5907_IQ_UA
    assert (2000 / estimate_ua, 3000 / estimate_ua) == pytest.approx((160, 240))
    assert 3e-3 * 3.3 * 1000 == pytest.approx(9.9)      # mW, quoted as "10 mW"
    # TI SBAS444E: config register reset value 8583h; bit 8 (MODE) = 1 is single-shot/power-down.
    assert 0x8583 >> 8 & 1 == 1


def test_input_loading_error_is_well_inside_the_supply_tolerance():
    # A single-ended input sees the common-mode and differential paths in parallel.
    z_in = 1 / (1 / ADS_ZCM_4V096 + 1 / ADS_ZDIFF_4V096)
    thevenin = max(PULLUP * r / (PULLUP + r) for r in OHMS) + DFR0553_SERIES_OHMS
    error = thevenin / (z_in + thevenin)
    assert error * 100 == pytest.approx(0.113, abs=0.001)
    assert error < TABLE.supply_tolerance / 10
    # The supply-sense channel is driven straight from VDD through 300 ohms only.
    assert DFR0553_SERIES_OHMS / z_in < 1e-4


def test_divider_fed_from_the_pi_3v3_stays_inside_the_input_limit():
    vdd = 3.3
    highest = vdd * max(divider_ratio(r, PULLUP) for r in OHMS)
    assert highest == pytest.approx(3.18, abs=0.005)
    open_circuit = vdd
    assert highest < open_circuit <= vdd + ADS_INPUT_MARGIN_V


def test_pullup_mismatch_decodes_wrong_headings():
    def correct(fitted, assumed):
        readings = [
            WindVane(_Fixed(3.3 * divider_ratio(ohms, fitted)), pullup_ohms=assumed).read()
            for _, ohms in NOMINAL_RESISTANCES
        ]
        return sum(r.heading_deg == h for r, (h, _) in zip(readings, NOMINAL_RESISTANCES))

    assert correct(10_000, 4_700) == 1      # README: 1 of 16
    assert correct(4_700, 10_000) == 0      # README: 0 of 16
    assert correct(10_000, 10_000) == correct(4_700, 4_700) == 16


def test_pullup_from_the_pi_5v_pin_would_exceed_the_limit():
    west = 5.0 * divider_ratio(120_000, PULLUP)
    assert west == pytest.approx(4.81, abs=0.005)
    assert west > 3.3 + ADS_INPUT_MARGIN_V


def test_default_calibration_separation_threshold():
    from misol_vane.vane import DEFAULT_MIN_SEPARATION

    assert DEFAULT_MIN_SEPARATION * 3.3 * 1000 == pytest.approx(23.1)
    assert counts(DEFAULT_MIN_SEPARATION * 3.3, 4.096) == pytest.approx(185, abs=0.5)
    assert DEFAULT_MIN_SEPARATION / TABLE.min_separation == pytest.approx(0.44, abs=0.005)


def test_optional_filter_time_constant():
    thevenin = max(PULLUP * r / (PULLUP + r) for r in OHMS) + DFR0553_SERIES_OHMS
    assert thevenin == pytest.approx(4_823, abs=1)
    assert thevenin * 100e-9 * 1000 == pytest.approx(0.48, abs=0.005)
    # Cutoff 1 / (2 pi R C): about 330 Hz, far above 50/60 Hz mains.
    assert 1 / (2 * 3.141592653589793 * thevenin * 100e-9) == pytest.approx(330, abs=3)


class _Fixed:
    def __init__(self, volts):
        self.volts = volts

    def read_voltage(self, channel):
        return self.volts
