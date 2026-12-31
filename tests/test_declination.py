import datetime
import io
import json
import os

import pytest

from misol_vane import cli, declination, setup_workflow
from misol_vane._wmm import declination_degrees
from misol_vane.declination import DetectedDeclination
from misol_vane.vane import DEFAULT_PULLUP_OHMS, NOMINAL_RESISTANCES, divider_ratio


class FakeADC:
    def __init__(self, voltages):
        self.voltages = voltages

    def read_config_register(self):
        return 0x8583

    def read_voltage(self, channel):
        value = self.voltages[channel]
        return value() if callable(value) else value

    def close(self):
        pass


def vane_voltage(heading, supply=3.3):
    return supply * divider_ratio(dict(NOMINAL_RESISTANCES)[heading], DEFAULT_PULLUP_OHMS)

# Reference values from an independent implementation of the World Magnetic Model (WMM2025).
REFERENCE = [
    (-27.4667, 153.0333, 2026.97, 11.0919),   # Brisbane
    (-33.8667, 151.2167, 2026.97, 12.8326),   # Sydney
    (-31.95, 115.8667, 2026.97, -1.468),      # Perth
    (51.5, -0.12, 2026.0, 1.0799),            # London
    (64.1, -21.9, 2025.5, -11.3941),          # Reykjavik
    (-77.8, 166.7, 2027.0, 139.8551),         # near the south magnetic pole
    (40.7, -74.0, 2026.5, -12.4749),          # New York
]


@pytest.mark.parametrize(("lat", "lon", "year", "expected"), REFERENCE)
def test_declination_matches_the_world_magnetic_model(lat, lon, year, expected):
    assert declination_degrees(lat, lon, year) == pytest.approx(expected, abs=0.01)


@pytest.mark.parametrize(("lat", "lon"), [(91.0, 0.0), (-91.0, 0.0), (0.0, 361.0)])
def test_declination_rejects_impossible_coordinates(lat, lon):
    with pytest.raises(ValueError):
        declination_degrees(lat, lon, 2026.0)


TABLE = (
    "# comment\n"
    "AU\t-2728+15302\tAustralia/Brisbane\tQueensland (most areas)\n"
    "CA\t+4339-07923\tAmerica/Toronto\tEastern - ON, QC (most areas)\n"
    "AQ\t-7824+10654\tAntarctica/Vostok\tVostok\n"
    "AQ\t-720041+0023206\tAntarctica/Troll\tTroll\n"
)


@pytest.fixture
def tab(tmp_path):
    path = tmp_path / "zone.tab"
    path.write_text(TABLE, encoding="utf-8")
    return [str(path)]


@pytest.mark.parametrize(("zone", "expected"), [
    ("Australia/Brisbane", (-27 - 28 / 60, 153 + 2 / 60)),
    ("America/Toronto", (43 + 39 / 60, -(79 + 23 / 60))),
    ("Antarctica/Troll", (-(72 + 0 / 60 + 41 / 3600), 2 + 32 / 60 + 6 / 3600)),
])
def test_zone_coordinates_parse_both_iso_6709_forms(tab, zone, expected):
    found = declination.zone_coordinates(zone, tab)
    assert found == pytest.approx(expected)


def test_unknown_zone_has_no_coordinates(tab, tmp_path):
    assert declination.zone_coordinates("Etc/UTC", tab) is None
    assert declination.zone_coordinates("Australia/Brisbane", [str(tmp_path / "missing.tab")]) is None


def test_zone_coordinates_falls_through_to_the_next_table(tab, tmp_path):
    empty = tmp_path / "zone1970.tab"
    empty.write_text("# nothing here\n", encoding="utf-8")
    assert declination.zone_coordinates("Australia/Brisbane", [str(empty), *tab]) is not None


def test_timezone_name_prefers_the_environment_then_etc_timezone(tmp_path):
    zone_file = tmp_path / "timezone"
    zone_file.write_text("Australia/Brisbane\n", encoding="utf-8")
    missing = str(tmp_path / "nolink")
    assert declination.timezone_name({"TZ": ":Europe/London"}, str(zone_file), missing) == "Europe/London"
    assert declination.timezone_name({}, str(zone_file), missing) == "Australia/Brisbane"
    assert declination.timezone_name({}, str(tmp_path / "none"), missing) is None


def test_timezone_name_reads_the_localtime_link(monkeypatch, tmp_path):
    monkeypatch.setattr(os, "readlink", lambda path: "../usr/share/zoneinfo/Australia/Brisbane")
    assert declination.timezone_name({}, str(tmp_path / "none"), "/etc/localtime") == "Australia/Brisbane"
    monkeypatch.setattr(os, "readlink", lambda path: "/somewhere/else")
    assert declination.timezone_name({}, str(tmp_path / "none"), "/etc/localtime") is None


@pytest.mark.parametrize(("day", "expected"), [
    (datetime.date(2026, 1, 1), 2026.0),
    (datetime.date(2028, 12, 31), 2028 + 365 / 366),
])
def test_decimal_year_allows_for_leap_years(day, expected):
    assert declination.decimal_year(day) == pytest.approx(expected)


def test_detect_declination_for_brisbane_is_about_eleven_degrees_east(tab):
    found = declination.detect_declination(datetime.date(2026, 12, 22), "Australia/Brisbane", tab)
    assert found is not None
    assert found.degrees == pytest.approx(11.09, abs=0.05)
    assert found.zone == "Australia/Brisbane"
    assert "27.5 deg S" in found.place and "153.0 deg E" in found.place
    assert not found.outside_model_years


def test_detect_declination_gives_nothing_without_a_known_zone(tab, monkeypatch):
    # An explicit empty zone must not fall back to this machine's own time zone.
    monkeypatch.setenv("TZ", "Australia/Brisbane")
    assert declination.detect_declination(zone="Etc/UTC", tables=tab) is None
    assert declination.detect_declination(zone="", tables=tab) is None


def test_model_years_are_flagged_when_out_of_range():
    assert DetectedDeclination("Z", 0.0, 0.0, 1.0, 2031.0).outside_model_years
    assert not DetectedDeclination("Z", 0.0, 0.0, 1.0, 2027.0).outside_model_years


BRISBANE = DetectedDeclination("Australia/Brisbane", -27.4667, 153.0333, 11.0919, 2026.97)


def run_setup(tmp_path, monkeypatch, answers, extra=(), detected=BRISBANE):
    monkeypatch.setattr(setup_workflow, "detect_declination", lambda: detected)
    heading = 0.0
    prompts = []
    typed = iter(answers)

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt or "Install the calibration?" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "declination" in prompt.lower() or "Press Enter to apply" in prompt:
            prompts.append(prompt)
            return next(typed)
        heading = next(h for h in (0.0, 45.0, 90.0, 135.0, 180.0, 225.0, 270.0, 315.0)
                       if f"({h:g} deg)" in prompt)
        return ""

    output = tmp_path / "calibration.json"
    out = io.StringIO()
    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3", *extra],
        adc_factory=lambda _: FakeADC({0: lambda: vane_voltage((heading + 270) % 360)}),
        address_scanner=lambda _: [0x48], input_fn=answer, sleep=lambda _: None,
        out=out, err=io.StringIO(),
    )
    return result, output, prompts, out.getvalue()


def test_setup_offers_the_declination_for_the_time_zone_and_saves_it(tmp_path, monkeypatch):
    result, output, prompts, text = run_setup(tmp_path, monkeypatch, [""])
    assert result == 0
    assert "Australia/Brisbane" in text and "11.1 deg east" in text
    assert len(prompts) == 1 and "N to skip" in prompts[0]
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["declination_deg"] == 11.1
    assert "Australia/Brisbane" in metadata["declination_source"]


@pytest.mark.parametrize("answer", ["n", "no", "skip"])
def test_the_declination_can_be_skipped(tmp_path, monkeypatch, answer):
    result, output, _, text = run_setup(tmp_path, monkeypatch, [answer])
    assert result == 0
    assert "Declination skipped" in text
    assert "declination_deg" not in json.loads(output.read_text())["metadata"]


@pytest.mark.parametrize(("answer", "saved"), [("9.5", 9.5), ("-3", -3.0), ("0", None)])
def test_another_declination_can_be_typed(tmp_path, monkeypatch, answer, saved):
    _, output, _, _ = run_setup(tmp_path, monkeypatch, [answer])
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata.get("declination_deg") == saved
    if saved is not None:
        assert metadata["declination_source"] == "user"


@pytest.mark.parametrize("answer", ["east", "500", "nan"])
def test_a_bad_declination_is_skipped_not_applied(tmp_path, monkeypatch, answer):
    result, output, _, text = run_setup(tmp_path, monkeypatch, [answer])
    assert result == 0
    assert "not a number of degrees" in text
    assert "declination_deg" not in json.loads(output.read_text())["metadata"]


def test_the_declination_flag_skips_the_prompt(tmp_path, monkeypatch):
    result, output, prompts, _ = run_setup(tmp_path, monkeypatch, [], extra=["--declination", "10.5"])
    assert result == 0 and prompts == []
    assert json.loads(output.read_text())["metadata"]["declination_deg"] == 10.5


def test_declination_none_skips_the_prompt_and_saves_nothing(tmp_path, monkeypatch):
    result, output, prompts, _ = run_setup(tmp_path, monkeypatch, [], extra=["--declination", "none"])
    assert result == 0 and prompts == []
    assert "declination_deg" not in json.loads(output.read_text())["metadata"]


def test_setup_does_not_prompt_when_the_time_zone_gives_no_location(tmp_path, monkeypatch):
    result, output, prompts, text = run_setup(tmp_path, monkeypatch, [], detected=None)
    assert result == 0 and prompts == []
    assert "--declination DEGREES" in text
    assert "declination_deg" not in json.loads(output.read_text())["metadata"]


@pytest.mark.parametrize("value", ["east", "181", "nan", "inf"])
def test_the_declination_flag_rejects_nonsense(value):
    with pytest.raises(SystemExit) as exited:
        cli.main(["setup", "--declination", value], adc_factory=lambda _: pytest.fail("ADC opened"))
    assert exited.value.code == 2


def read_json(path, *extra):
    out, err = io.StringIO(), io.StringIO()
    code = cli.main(
        ["read", "--table", str(path), "--count", "1", "--json", *extra],
        adc_factory=lambda _: FakeADC({0: vane_voltage((0.0 + 270.0) % 360), 1: 3.3}),
        out=out, err=err, sleep=lambda _: None,
    )
    return code, json.loads(out.getvalue()), err.getvalue()


def test_read_applies_the_saved_declination_so_headings_are_true(tmp_path, monkeypatch):
    _, output, _, _ = run_setup(tmp_path, monkeypatch, [""])
    code, reading, err = read_json(output)
    assert code == 0
    # The vane is at the N mark; true north is 11.1 deg west of the compass mark.
    assert reading["heading_deg"] == pytest.approx(11.1)
    assert "Applying the saved magnetic declination +11.1" in err


def test_an_explicit_offset_replaces_the_saved_declination(tmp_path, monkeypatch):
    _, output, _, _ = run_setup(tmp_path, monkeypatch, [""])
    code, reading, err = read_json(output, "--offset", "0")
    assert code == 0
    assert reading["heading_deg"] == pytest.approx(0.0)
    assert "Applying the saved magnetic declination" not in err


def test_mount_offset_stacks_on_saved_declination(tmp_path, monkeypatch):
    _, output, _, _ = run_setup(tmp_path, monkeypatch, [""])
    code, reading, _ = read_json(output, "--mount-offset", "5")
    assert code == 0
    assert reading["heading_deg"] == pytest.approx(16.1)


def test_mount_offset_stacks_on_explicit_offset_without_restoring_declination(tmp_path, monkeypatch):
    _, output, _, _ = run_setup(tmp_path, monkeypatch, [""])
    code, reading, err = read_json(output, "--offset", "2", "--mount-offset", "5")
    assert code == 0
    assert reading["heading_deg"] == pytest.approx(7.0)
    assert "Applying the saved magnetic declination" not in err


def test_a_table_without_a_declination_is_read_as_before(tmp_path, monkeypatch):
    _, output, _, _ = run_setup(tmp_path, monkeypatch, ["n"])
    code, reading, err = read_json(output)
    assert reading["heading_deg"] == pytest.approx(0.0)
    assert "declination" not in err.lower()


def test_a_corrupt_saved_declination_is_reported(tmp_path, monkeypatch):
    _, output, _, _ = run_setup(tmp_path, monkeypatch, [""])
    data = json.loads(output.read_text())
    data["metadata"]["declination_deg"] = "lots"
    output.write_text(json.dumps(data))
    err = io.StringIO()
    assert cli.main(["read", "--table", str(output), "--count", "1"],
                    adc_factory=lambda _: FakeADC({0: 1.0}), out=io.StringIO(), err=err) == 2
    assert "invalid declination_deg" in err.getvalue()
