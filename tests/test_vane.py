import io
import json
import math
import os
import random
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from misol_vane import cli, setup_workflow
from misol_vane.vane import (
    CARDINAL_HEADINGS,
    DEFAULT_PULLUP_OHMS,
    NOMINAL_RESISTANCES,
    CalibrationError,
    DirectionTable,
    WindVane,
    between_ratio,
    calibrated_table,
    calibrated_table_from_cardinals,
    circular_mean,
    compass_point,
    divider_ratio,
    fit_gain,
    full_table_nominal_rotation,
    median,
)


class FakeADC:
    def __init__(self, voltages, config_word=0x8583):
        self.voltages = dict(voltages)
        self.config_word = config_word
        self.closed = False

    def read_config_register(self):
        return self.config_word

    def read_voltage(self, channel):
        value = self.voltages[channel]
        return value() if callable(value) else value

    def close(self):
        self.closed = True


def vane_voltage(heading, supply=3.3, pullup=DEFAULT_PULLUP_OHMS):
    ohms = dict(NOMINAL_RESISTANCES)[heading]
    return supply * divider_ratio(ohms, pullup)


@pytest.mark.parametrize("heading, _", NOMINAL_RESISTANCES)
def test_every_nominal_position_decodes_to_its_heading(heading, _):
    vane = WindVane(FakeADC({0: vane_voltage(heading)}))
    reading = vane.read()
    assert reading.heading_deg == heading
    assert reading.compass == compass_point(heading)
    assert reading.fault is None


def test_pullup_ohms_builds_the_nominal_table():
    vane = WindVane(FakeADC({0: vane_voltage(202.5, pullup=10_000)}), pullup_ohms=10_000)
    assert vane.read().heading_deg == 202.5


def test_pullup_ohms_and_table_are_exclusive():
    with pytest.raises(ValueError, match="table or pullup_ohms"):
        WindVane(FakeADC({}), table=DirectionTable.from_resistances(), pullup_ohms=10_000)
    with pytest.raises(ValueError, match="pullup_ohms"):
        WindVane(FakeADC({}), pullup_ohms=-1)


# Voltage column of the Argent Data Systems 80422 datasheet (5 V supply, 10 kOhm pull-up).
ARGENT_PUBLISHED_VOLTS = {
    0.0: 3.84, 22.5: 1.98, 45.0: 2.25, 67.5: 0.41, 90.0: 0.45, 112.5: 0.32,
    135.0: 0.90, 157.5: 0.62, 180.0: 1.40, 202.5: 1.19, 225.0: 3.08, 247.5: 2.93,
    270.0: 4.62, 292.5: 4.04, 315.0: 4.33, 337.5: 3.43,
}


def test_nominal_table_matches_argent_published_voltages():
    assert set(dict(NOMINAL_RESISTANCES)) == set(ARGENT_PUBLISHED_VOLTS)
    for heading, published in ARGENT_PUBLISHED_VOLTS.items():
        assert vane_voltage(heading, supply=5.0, pullup=10_000) == pytest.approx(published, abs=0.006), heading


def test_install_defaults_creates_unverified_table_with_a1_supply_sensing(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(os, "link", lambda *args: pytest.fail("hard link required"))
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["install-defaults", "--bus", "2"], out=out, err=err) == 0
    path = tmp_path / "misol-vane" / "calibration.json"
    data = json.loads(path.read_text())
    assert data["metadata"]["table_source"] == "nominal"
    assert data["metadata"]["bus"] == 2
    assert data["metadata"]["i2c_address"] == 0x48
    assert data["metadata"]["vane_channel"] == 0
    assert data["metadata"]["supply_sensing_channel"] == 1
    assert data["metadata"]["pullup_resistor_ohms"] == 4700
    table = DirectionTable.from_json(json.dumps(data))
    for heading, resistance in NOMINAL_RESISTANCES:
        assert table.match(divider_ratio(resistance, DEFAULT_PULLUP_OHMS))[0] == heading

    def adc_factory(args):
        assert (args.bus, args.address, args.channel, args.supply_channel) == (2, 0x48, 0, 1)
        return FakeADC({0: vane_voltage(0), 1: 3.3})

    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["read", "--count", "1", "--json"], adc_factory=adc_factory, out=out, err=err) == 0
    assert json.loads(out.getvalue())["heading_deg"] == 0
    assert "uncalibrated" in err.getvalue().lower()
    assert "assuming a 3.3 V supply" not in err.getvalue()
    assert "rotat" in err.getvalue().lower()


@pytest.mark.parametrize("supply", [0.0, 1.5, 2.899, 3.601, 4.0, math.nan])
def test_nominal_read_rejects_out_of_range_a1_supply(tmp_path, monkeypatch, supply):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert cli.main(["install-defaults"], out=io.StringIO(), err=io.StringIO()) == 0
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["read", "--count", "1", "--json"],
                    adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: supply}),
                    out=out, err=err) == 1
    assert out.getvalue() == ""
    assert "A1" in err.getvalue() and "2.9" in err.getvalue() and "3.6" in err.getvalue()


@pytest.mark.parametrize("supply", [2.9, 3.3, 3.6])
def test_nominal_read_accepts_in_range_a1_supply(tmp_path, monkeypatch, supply):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert cli.main(["install-defaults"], out=io.StringIO(), err=io.StringIO()) == 0
    assert cli.main(["read", "--count", "1"], adc_factory=lambda args: FakeADC(
        {0: vane_voltage(0, supply=supply), 1: supply}
    ), out=io.StringIO(), err=io.StringIO()) == 0


def test_nominal_average_checks_a1_on_every_sample(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert cli.main(["install-defaults"], out=io.StringIO(), err=io.StringIO()) == 0
    supply_readings = iter([3.3, 2.0])
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["read", "--average", "2", "--count", "1", "--json"],
                    adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: lambda: next(supply_readings)}),
                    sleep=lambda _: None, out=out, err=err) == 1
    assert out.getvalue() == ""
    assert "A1" in err.getvalue()


def test_read_retries_transient_supply_fault_as_a_complete_sample(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    samples = iter([vane_voltage(90), vane_voltage(0), vane_voltage(180)])
    supplies = iter([2.0, 3.3, 3.3])
    sleeps = []
    out, err = io.StringIO(), io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--supply-channel", "1", "--count", "2",
         "--interval", "0", "--supply-fault-retries", "1", "--json"],
        adc_factory=lambda args: FakeADC({0: lambda: next(samples), 1: lambda: next(supplies)}),
        sleep=sleeps.append, out=out, err=err,
    )
    assert result == 0
    assert [json.loads(line)["heading_deg"] for line in out.getvalue().splitlines()] == [0, 180]
    assert "retry" in err.getvalue().lower()
    assert sleeps == [0.1, 0.0]


def test_read_fails_when_supply_fault_retries_are_exhausted(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    out, err = io.StringIO(), io.StringIO()
    sleeps = []
    result = cli.main(
        ["read", "--nominal", "--supply-channel", "1", "--count", "1",
         "--supply-fault-retries", "2", "--json"],
        adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: 2.0}),
        sleep=sleeps.append, out=out, err=err,
    )
    assert result == 1
    assert out.getvalue() == ""
    assert err.getvalue().lower().count("retry") == 2
    assert "Error:" in err.getvalue()
    assert sleeps == [0.1, 0.1]


def test_read_retry_budget_resets_for_each_result(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    supplies = iter([2.0, 3.3, 2.0, 3.3])
    out, err = io.StringIO(), io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--supply-channel", "1", "--count", "2",
         "--interval", "0", "--supply-fault-retries", "1", "--json"],
        adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: lambda: next(supplies)}),
        sleep=lambda _: None, out=out, err=err,
    )
    assert result == 0
    assert len(out.getvalue().splitlines()) == 2
    assert err.getvalue().lower().count("retry") == 2


def test_read_does_not_retry_other_adc_errors(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    calls = []

    def broken_supply():
        calls.append(1)
        raise cli.ADS1115Error("ADC communication failed")

    err = io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--supply-channel", "1", "--count", "1", "--supply-fault-retries", "2"],
        adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: broken_supply}),
        sleep=lambda _: None, out=io.StringIO(), err=err,
    )
    assert result == 1
    assert calls == [1]
    assert "ADC communication failed" in err.getvalue()
    assert "retry" not in err.getvalue().lower()


@pytest.mark.parametrize("failure", [OSError("I2C unavailable"), cli.ADS1115TimeoutError("conversion timed out")])
def test_read_retries_transient_i2c_or_conversion_timeout(monkeypatch, tmp_path, failure):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    values = iter([failure, vane_voltage(0)])

    def vane_reading():
        value = next(values)
        if isinstance(value, Exception):
            raise value
        return value

    out, err = io.StringIO(), io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--count", "1", "--io-fault-retries", "1", "--json"],
        adc_factory=lambda args: FakeADC({0: vane_reading}),
        sleep=lambda _: None, out=out, err=err,
    )
    assert result == 0
    assert json.loads(out.getvalue())["heading_deg"] == 0
    assert str(failure) in err.getvalue() and "retry" in err.getvalue().lower()


def test_read_io_retry_exhaustion_exits_without_result(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    calls = []

    def broken():
        calls.append(1)
        raise OSError("I2C unavailable")

    out, err = io.StringIO(), io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--count", "1", "--io-fault-retries", "2"],
        adc_factory=lambda args: FakeADC({0: broken}),
        sleep=lambda _: None, out=out, err=err,
    )
    assert result == 1 and len(calls) == 3 and out.getvalue() == ""
    assert err.getvalue().lower().count("retry") == 2
    assert "Error: I2C unavailable" in err.getvalue()


def test_read_io_retry_budget_resets_for_each_result(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    values = iter([OSError("I2C unavailable"), vane_voltage(0),
                   OSError("I2C unavailable"), vane_voltage(180)])

    def vane_reading():
        value = next(values)
        if isinstance(value, Exception):
            raise value
        return value

    out, err = io.StringIO(), io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--count", "2", "--interval", "0", "--io-fault-retries", "1", "--json"],
        adc_factory=lambda args: FakeADC({0: vane_reading}),
        sleep=lambda _: None, out=out, err=err,
    )
    assert result == 0
    assert [json.loads(line)["heading_deg"] for line in out.getvalue().splitlines()] == [0, 180]
    assert err.getvalue().lower().count("retry") == 2


def test_read_io_retries_do_not_retry_clipped_input(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    calls = []

    def clipped():
        calls.append(1)
        raise cli.ADS1115Error("input is clipped")

    err = io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--count", "1", "--io-fault-retries", "2"],
        adc_factory=lambda args: FakeADC({0: clipped}),
        sleep=lambda _: None, out=io.StringIO(), err=err,
    )
    assert result == 1 and calls == [1]
    assert "input is clipped" in err.getvalue()
    assert "retry" not in err.getvalue().lower()


def test_average_io_retry_discards_incomplete_batch(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    values = iter([vane_voltage(90), OSError("I2C unavailable"), vane_voltage(0), vane_voltage(0)])

    def vane_reading():
        value = next(values)
        if isinstance(value, Exception):
            raise value
        return value

    out, err = io.StringIO(), io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--count", "1", "--average", "2", "--sample-interval", "0",
         "--io-fault-retries", "1", "--json"],
        adc_factory=lambda args: FakeADC({0: vane_reading}),
        sleep=lambda _: None, out=out, err=err,
    )
    assert result == 0
    assert json.loads(out.getvalue())["heading_deg"] == 0
    assert "retry" in err.getvalue().lower()


def test_read_supply_and_io_retry_budgets_are_independent(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    supplies = iter([OSError("I2C unavailable"), 2.0, 3.3])

    def supply_reading():
        value = next(supplies)
        if isinstance(value, Exception):
            raise value
        return value

    out, err = io.StringIO(), io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--supply-channel", "1", "--count", "1",
         "--supply-fault-retries", "1", "--io-fault-retries", "1", "--json"],
        adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: supply_reading}),
        sleep=lambda _: None, out=out, err=err,
    )
    assert result == 0 and json.loads(out.getvalue())["heading_deg"] == 0
    assert err.getvalue().lower().count("retry") == 2


def test_read_retries_shortcut_covers_both_fault_types(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    supplies = iter([OSError("I2C unavailable"), 2.0, 3.3])

    def supply_reading():
        value = next(supplies)
        if isinstance(value, Exception):
            raise value
        return value

    out, err = io.StringIO(), io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--supply-channel", "1", "--count", "1", "--retries", "1", "--json"],
        adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: supply_reading}),
        sleep=lambda _: None, out=out, err=err,
    )
    assert result == 0 and json.loads(out.getvalue())["heading_deg"] == 0
    assert err.getvalue().lower().count("retry") == 2


@pytest.mark.parametrize("specific", ["--supply-fault-retries", "--io-fault-retries"])
@pytest.mark.parametrize("shortcut_first", [True, False])
def test_specific_retry_flag_overrides_shortcut_even_when_zero(
    monkeypatch, tmp_path, specific, shortcut_first
):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    options = ["--retries", "3", specific, "0"] if shortcut_first else [specific, "0", "--retries", "3"]
    calls = []

    def failing_supply():
        calls.append(1)
        if specific == "--io-fault-retries":
            raise OSError("I2C unavailable")
        return 2.0

    err = io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--supply-channel", "1", "--count", "1", *options],
        adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: failing_supply}),
        sleep=lambda _: None, out=io.StringIO(), err=err,
    )
    assert result == 1 and calls == [1]
    assert "retry" not in err.getvalue().lower()


def test_average_retry_discards_samples_from_failed_batch(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    readings = iter([vane_voltage(90), vane_voltage(90), vane_voltage(0), vane_voltage(0)])
    supplies = iter([3.3, 2.0, 3.3, 3.3])
    out, err = io.StringIO(), io.StringIO()
    result = cli.main(
        ["read", "--nominal", "--supply-channel", "1", "--count", "1", "--average", "2",
         "--sample-interval", "0", "--supply-fault-retries", "1", "--json"],
        adc_factory=lambda args: FakeADC({0: lambda: next(readings), 1: lambda: next(supplies)}),
        sleep=lambda _: None, out=out, err=err,
    )
    assert result == 0
    assert json.loads(out.getvalue())["heading_deg"] == 0
    assert "retry" in err.getvalue().lower()


@pytest.mark.parametrize("command", ["setup", "calibrate"])
def test_calibration_rejects_bad_supply_before_first_heading(tmp_path, command):
    output = tmp_path / "calibration.json"
    output.write_text("existing calibration")
    err = io.StringIO()
    prompts = []

    def answer(prompt):
        prompts.append(prompt)
        if "connected" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "1"
        pytest.fail(f"reached calibration prompt: {prompt}")

    args = [command, "--output", str(output), "--supply-channel", "1"]
    result = cli.main(
        args, adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: 2.0}),
        address_scanner=lambda bus: [0x48], input_fn=answer,
        sleep=lambda _: None, out=io.StringIO(), err=err,
    )
    assert result == 1
    assert "A1" in err.getvalue()
    assert output.read_text() == "existing calibration"
    assert not any("Point the vane into wind" in prompt for prompt in prompts)


def test_calibration_rejects_supply_failure_after_preflight(tmp_path):
    output = tmp_path / "calibration.json"
    output.write_text("existing calibration")
    supply = iter([3.3, 2.0, 2.0, 2.0])
    err = io.StringIO()
    result = cli.main(
        ["calibrate", "--output", str(output), "--supply-channel", "1", "--samples", "3"],
        adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: lambda: next(supply)}),
        input_fn=lambda _: "", sleep=lambda _: None, out=io.StringIO(), err=err,
    )
    assert result == 1
    assert "A1" in err.getvalue()
    assert output.read_text() == "existing calibration"


def test_setup_rejects_supply_failure_during_calibration(tmp_path):
    output = tmp_path / "calibration.json"
    output.write_text("existing calibration")
    supply = iter([3.3, 2.0, 2.0, 2.0])
    err = io.StringIO()

    def answer(prompt):
        if "connected" in prompt:
            return "yes"
        if "Supply-sense jumper channel" in prompt:
            return "1"
        return ""

    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3"],
        adc_factory=lambda args: FakeADC({0: vane_voltage(0), 1: lambda: next(supply)}),
        address_scanner=lambda bus: [0x48], input_fn=answer,
        sleep=lambda _: None, out=io.StringIO(), err=err,
    )
    assert result == 1
    assert "A1" in err.getvalue()
    assert output.read_text() == "existing calibration"


def test_setup_preserves_existing_calibration_when_verification_supply_retries_fail(tmp_path):
    output = tmp_path / "calibration.json"
    output.write_text("existing calibration")
    heading = 0.0
    supply_reads = 0

    def read_supply():
        nonlocal supply_reads
        supply_reads += 1
        return 3.3 if supply_reads <= 25 else 2.0

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt:
            return "yes"
        if "Supply-sense jumper channel" in prompt:
            return "1"
        if "Point the vane into wind" in prompt:
            heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        return ""

    out, err = io.StringIO(), io.StringIO()
    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3", "--verify"],
        adc_factory=lambda args: FakeADC({0: lambda: vane_voltage(heading), 1: read_supply}),
        address_scanner=lambda bus: [0x48], input_fn=answer,
        sleep=lambda _: None, out=out, err=err,
    )
    assert result == 1 and supply_reads == 28
    assert out.getvalue().count("Retrying position") == 2
    assert "A1" in err.getvalue()
    assert output.read_text() == "existing calibration"


@pytest.mark.parametrize("supply,expected", [(5.0, 0), (3.3, 1)])
def test_calibrated_table_checks_configured_supply_voltage(tmp_path, monkeypatch, supply, expected):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert cli.main(["install-defaults"], out=io.StringIO(), err=io.StringIO()) == 0
    path = tmp_path / "misol-vane" / "calibration.json"
    data = json.loads(path.read_text())
    del data["metadata"]["table_source"]
    data["metadata"]["full_scale"] = 6.144
    data["metadata"]["supply_voltage"] = 5.0
    path.write_text(json.dumps(data))
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["read", "--count", "1"], adc_factory=lambda args: FakeADC(
        {0: vane_voltage(0, supply=supply), 1: supply}
    ), out=out, err=err) == expected
    if expected:
        assert "A1" in err.getvalue()
        assert out.getvalue() == ""


def test_calibrated_table_checks_its_configured_supply_channel(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert cli.main(["install-defaults"], out=io.StringIO(), err=io.StringIO()) == 0
    path = tmp_path / "misol-vane" / "calibration.json"
    data = json.loads(path.read_text())
    del data["metadata"]["table_source"]
    data["metadata"]["supply_sensing_channel"] = 2
    path.write_text(json.dumps(data))
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["read", "--count", "1"], adc_factory=lambda args: FakeADC(
        {0: vane_voltage(0), 2: 2.0}
    ), out=out, err=err) == 1
    assert "A2" in err.getvalue() and out.getvalue() == ""


def test_previous_nominal_a1_config_is_preserved_and_can_be_bypassed(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert cli.main(["install-defaults"], out=io.StringIO(), err=io.StringIO()) == 0
    path = tmp_path / "misol-vane" / "calibration.json"
    data = json.loads(path.read_text())
    data["metadata"]["supply_sensing_channel"] = 1
    path.write_text(json.dumps(data))
    assert cli.main(["install-defaults"], out=io.StringIO(), err=io.StringIO()) == 0
    assert json.loads(path.read_text())["metadata"]["supply_sensing_channel"] == 1

    def adc_factory(args):
        assert args.supply_channel is None
        return FakeADC({0: vane_voltage(0)})

    assert cli.main(["read", "--nominal", "--count", "1"], adc_factory=adc_factory,
                    out=io.StringIO(), err=io.StringIO()) == 0


@pytest.mark.skipif(os.name == "nt", reason="POSIX umask permissions")
def test_install_defaults_respects_umask(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    old_umask = os.umask(0o027)
    try:
        assert cli.main(["install-defaults"], out=io.StringIO(), err=io.StringIO()) == 0
    finally:
        os.umask(old_umask)
    assert (tmp_path / "misol-vane" / "calibration.json").stat().st_mode & 0o777 == 0o640


def test_install_defaults_preserves_existing_calibration(tmp_path, monkeypatch):
    path = tmp_path / "custom.json"
    existing = DirectionTable.from_resistances().to_json()
    path.write_text(existing)
    monkeypatch.setenv("MISOL_VANE_CALIBRATION", str(path))
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["install-defaults"], out=out, err=err) == 0
    assert path.read_text() == existing
    assert "not overwritten" in out.getvalue()


@pytest.mark.parametrize("existing", ['{"entries": [', '{"entries": []}', '{"entries": "bad"}'])
def test_install_defaults_rejects_existing_corrupt_file_without_overwriting(tmp_path, monkeypatch, existing):
    path = tmp_path / "calibration.json"
    path.write_text(existing)
    monkeypatch.setenv("MISOL_VANE_CALIBRATION", str(path))
    out, err = io.StringIO(), io.StringIO()
    assert cli.main(["install-defaults"], out=out, err=err) == 1
    assert path.read_text() == existing
    assert "not overwritten" in err.getvalue()
    assert "Can't use table" in err.getvalue()


def test_install_defaults_rejects_existing_table_with_invalid_metadata(tmp_path, monkeypatch):
    path = tmp_path / "calibration.json"
    data = json.loads(DirectionTable.from_resistances().to_json())
    data["metadata"] = {"supply_sensing_channel": 5}
    existing = json.dumps(data)
    path.write_text(existing)
    monkeypatch.setenv("MISOL_VANE_CALIBRATION", str(path))
    err = io.StringIO()
    assert cli.main(["install-defaults"], out=io.StringIO(), err=err) == 1
    assert path.read_text() == existing
    assert "supply_sensing_channel" in err.getvalue()


@pytest.mark.parametrize("channel", [True, False, 1.0, "1", [], 4])
def test_read_rejects_invalid_saved_supply_channel_before_opening_adc(tmp_path, channel):
    path = tmp_path / "calibration.json"
    data = json.loads(DirectionTable.from_resistances().to_json())
    data["metadata"] = {"supply_sensing_channel": channel}
    path.write_text(json.dumps(data))
    err = io.StringIO()
    result = cli.main(
        ["read", "--table", str(path), "--count", "1"],
        adc_factory=lambda args: pytest.fail("ADC opened"),
        out=io.StringIO(), err=err,
    )
    assert result == 2
    assert "supply_sensing_channel" in err.getvalue()


def test_install_defaults_reports_file_left_by_interrupted_write(tmp_path, monkeypatch):
    path = tmp_path / "calibration.json"
    monkeypatch.setenv("MISOL_VANE_CALIBRATION", str(path))

    def interrupt_dump(_data, output, **_kwargs):
        output.write('{"entries": [')
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(cli.json, "dump", interrupt_dump)
        with pytest.raises(KeyboardInterrupt):
            cli.main(["install-defaults"], out=io.StringIO(), err=io.StringIO())

    err = io.StringIO()
    assert cli.main(["install-defaults"], out=io.StringIO(), err=err) == 1
    assert path.read_text() == '{"entries": ['
    assert "invalid" in err.getvalue() and "not overwritten" in err.getvalue()


def test_install_defaults_reports_unwritable_destination(tmp_path, monkeypatch):
    path = tmp_path / "existing-directory"
    path.mkdir()
    monkeypatch.setenv("MISOL_VANE_CALIBRATION", str(path))
    err = io.StringIO()
    assert cli.main(["install-defaults"], out=io.StringIO(), err=err) == 1
    assert "Can't install" in err.getvalue()


def test_install_defaults_reports_partially_written_file(tmp_path, monkeypatch):
    path = tmp_path / "calibration.json"
    monkeypatch.setenv("MISOL_VANE_CALIBRATION", str(path))

    def fail_sync(_fd):
        raise OSError("simulated write failure")

    monkeypatch.setattr(cli.os, "fsync", fail_sync)
    err = io.StringIO()
    assert cli.main(["install-defaults"], out=io.StringIO(), err=err) == 1
    assert "simulated write failure" in err.getvalue()
    assert "may be incomplete" in err.getvalue()
    assert path.exists()


def test_cli_setup_stops_before_scan_when_vane_is_not_connected():
    out = io.StringIO()
    err = io.StringIO()
    code = cli.main(
        ["setup"],
        out=out,
        err=err,
        input_fn=lambda prompt: "n",
        address_scanner=lambda bus: pytest.fail("scanned"),
        adc_factory=lambda args: pytest.fail("ADC opened"),
    )
    assert code == 1
    assert "Custom MISOL weather-vane ADS1115 Raspberry Pi integration driver installer" in out.getvalue()
    assert "scans the I2C bus" in out.getvalue()
    assert "Setup stopped" in err.getvalue()


@pytest.mark.parametrize("command", ["setup", "calibrate"])
def test_calibration_position_options_are_mutually_exclusive(command, tmp_path, capsys):
    args = [command, "--eight-positions", "--all-positions"]
    if command == "calibrate":
        args += ["--output", str(tmp_path / "vane.json")]
    with pytest.raises(SystemExit) as exited:
        cli.main(args, adc_factory=lambda args: pytest.fail("ADC opened"))
    assert exited.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


@pytest.mark.parametrize("supply_fault_at", [None, 2, 26])
def test_cli_setup_scans_calibrates_and_installs_driver_table(tmp_path, monkeypatch, supply_fault_at):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    assert cli.main(["install-defaults"], out=io.StringIO(), err=io.StringIO()) == 0
    prompts = iter(["yes", ""])
    heading = CARDINAL_HEADINGS[0]
    points = iter(CARDINAL_HEADINGS)

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt:
            return next(prompts)
        if "address" in prompt:
            return next(prompts)
        if "Pull-up resistor number" in prompt:
            return "3"
        if "Supply-sense jumper channel" in prompt:
            return "1"
        if "Verification:" in prompt:
            heading = next(
                expected for expected in setup_workflow.VERIFICATION_HEADINGS
                if f"({expected:g} deg)" in prompt
            )
            return ""
        if "Install the calibration?" in prompt:
            return "yes"
        heading = next(points)
        return ""

    supply_reads = 0

    def read_supply():
        nonlocal supply_reads
        supply_reads += 1
        return 2.0 if supply_reads == supply_fault_at else 3.3

    adc = FakeADC({0: lambda: vane_voltage(heading, pullup=10_000), 1: read_supply})
    out = io.StringIO()
    code = cli.main(
        ["setup", "--samples", "3", "--supply-channel", "1", "--verify",
         "--full-scale", "6.144", "--supply-voltage", "3.25"],
        adc_factory=lambda args: adc,
        address_scanner=lambda bus: [0x52],
        input_fn=answer,
        sleep=lambda _: None,
        out=out,
        err=io.StringIO(),
    )

    installed = tmp_path / "config" / "misol-vane" / "calibration.json"
    assert code == 0
    assert "Available I2C addresses on bus 1: 0x52" in out.getvalue()
    assert "DFR0553 address switch: 0x48 (default) or 0x49." in out.getvalue()
    assert "ADS1115 chips use 0x48-0x4B" in out.getvalue()
    assert "An I2C scan does not identify devices." in out.getvalue()
    assert "Installed calibration for the driver" in out.getvalue()
    assert ("Retrying position" in out.getvalue()) == (supply_fault_at is not None)
    assert out.getvalue().count("Verification median:") == 8
    assert "== Step " not in out.getvalue()
    assert "Calibration [" not in out.getvalue()
    installed_data = json.loads(installed.read_text())
    installed_table = DirectionTable.from_json(json.dumps(installed_data))
    assert dict(installed_table.entries)[22.5] == pytest.approx(
        divider_ratio(6570, 10_000), abs=0.0001
    )
    metadata = installed_data["metadata"]
    assert metadata["bus"] == 1
    assert metadata["i2c_address"] == 0x52
    assert metadata["vane_channel"] == 0
    assert metadata["pullup_resistor_ohms"] == 10_000
    assert metadata["supply_sensing_channel"] == 1
    assert metadata["full_scale"] == 6.144
    assert metadata["supply_voltage"] == 3.25
    assert metadata["samples_per_position"] == 3
    assert metadata["positions_measured"] == 8
    assert metadata["positions_inferred"] == 8
    assert metadata["live_verification"] == "passed"
    assert metadata["nominal_electrical_offset_deg"] == 0
    assert metadata["calibration_date"]

    read_out = io.StringIO()
    read_err = io.StringIO()
    read_settings = {}

    def read_adc(args):
        read_settings.update(bus=args.bus, address=args.address, channel=args.channel,
                             supply_channel=args.supply_channel, full_scale=args.full_scale,
                             supply_voltage=args.supply_voltage)
        return FakeADC({0: vane_voltage(0.0, pullup=10_000), 1: 3.3})

    assert cli.main(
        ["read", "--count", "1"],
        adc_factory=read_adc,
        out=read_out,
        err=read_err,
    ) == 0
    assert read_settings == {
        "bus": 1, "address": 0x52, "channel": 0, "supply_channel": 1,
        "full_scale": 6.144, "supply_voltage": 3.25,
    }
    assert f"Using installed calibration {installed}" in read_err.getvalue()


@pytest.mark.parametrize("accept", [False, True])
def test_setup_installs_after_calibration_without_repeating_directions(tmp_path, accept):
    readings = dict(zip(CARDINAL_HEADINGS, [
        0.9622, 0.9321, 0.8748, 0.6343, 0.1754, 0.3188, 0.4545, 0.7496,
    ]))
    output = tmp_path / "calibration.json"
    output.write_text("existing")
    heading = 0.0
    measured = []

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Verification:" in prompt:
            pytest.fail("default setup must not repeat directions for verification")
        if "Install the calibration?" in prompt:
            assert output.read_text() == "existing"
            return "yes" if accept else "no"
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        measured.append(heading)
        return ""

    out = io.StringIO()
    result = cli.main(
        ["setup", "--output", str(output), "--eight-positions"],
        adc_factory=lambda _: FakeADC({0: lambda: readings[heading] * 3.3}),
        address_scanner=lambda _: [0x48], input_fn=answer, sleep=lambda _: None,
        out=out, err=io.StringIO(),
    )
    assert result == (0 if accept else 1)
    assert measured == list(CARDINAL_HEADINGS)
    assert "not independently verified" in out.getvalue()
    if accept:
        assert json.loads(output.read_text())["metadata"]["live_verification"] == "not_performed"
    else:
        assert output.read_text() == "existing"
        assert "not installed" in out.getvalue().lower()


@pytest.mark.parametrize("verify", [False, True])
def test_setup_can_finish_all_positions_without_repeating_eight_marks(tmp_path, verify):
    output = tmp_path / "calibration.json"
    output.write_text("existing")
    all_headings = [heading for heading, _ in NOMINAL_RESISTANCES]
    measured = []
    verified = []
    heading = 0.0
    fallback_count = 0

    def answer(prompt):
        nonlocal heading, fallback_count
        if "connected" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Positions to retry" in prompt:
            fallback_count += 1
            assert fallback_count == 1
            return "all"
        if "Install the calibration?" in prompt:
            assert output.read_text() == "existing"
            return "yes"
        heading = next(h for h in all_headings if f"({h:g} deg)" in prompt)
        (verified if "Verification:" in prompt else measured).append(heading)
        return ""

    out = io.StringIO()
    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3", "--eight-positions"]
        + (["--verify"] if verify else []),
        adc_factory=lambda _: FakeADC({0: lambda: vane_voltage((heading + 22.5) % 360)}),
        address_scanner=lambda _: [0x48], input_fn=answer, sleep=lambda _: None,
        out=out, err=io.StringIO(),
    )
    assert result == 0
    assert measured == list(CARDINAL_HEADINGS) + [h for h in all_headings if h not in CARDINAL_HEADINGS]
    assert verified == (all_headings if verify else [])
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["positions_measured"] == 16
    assert metadata["positions_inferred"] == 0
    assert metadata["live_verification"] == ("passed" if verify else "not_performed")
    assert len(metadata["samples_recorded_by_heading"]) == 16
    table = DirectionTable.from_json(output.read_text())
    assert all(table.match(vane_voltage((h + 22.5) % 360) / 3.3)[0] == h for h in all_headings)


def test_completing_all_positions_still_rejects_duplicate_readings(tmp_path):
    output = tmp_path / "calibration.json"
    output.write_text("existing")
    all_headings = [heading for heading, _ in NOMINAL_RESISTANCES]
    heading = 0.0
    measured = []
    selections = iter(["all", ""])

    def answer(prompt):
        nonlocal heading
        if "Positions to retry" in prompt:
            return next(selections)
        heading = next(h for h in all_headings if f"({h:g} deg)" in prompt)
        measured.append(heading)
        return ""

    def voltage():
        electrical_heading = (heading + 22.5) % 360
        if heading == 225:
            electrical_heading = (270 + 22.5) % 360
        return vane_voltage(electrical_heading)

    out = io.StringIO()
    result = cli.main(
        ["calibrate", "--output", str(output), "--samples", "3", "--eight-positions"],
        adc_factory=lambda _: FakeADC({0: voltage}), input_fn=answer, sleep=lambda _: None,
        out=out, err=io.StringIO(),
    )
    assert result == 1
    assert output.read_text() == "existing"
    assert len(measured) == 16
    assert "SW (225) and W (270) are only 0.0000 apart" in out.getvalue()


def test_completing_all_positions_still_checks_original_fault_samples(tmp_path):
    output = tmp_path / "calibration.json"
    output.write_text("existing")
    all_headings = [heading for heading, _ in NOMINAL_RESISTANCES]
    heading = 0.0
    reads = 0
    selections = iter(["all", ""])

    def answer(prompt):
        nonlocal heading, reads
        if "Positions to retry" in prompt:
            return next(selections)
        heading = next(h for h in all_headings if f"({h:g} deg)" in prompt)
        reads = 0
        return ""

    def voltage():
        nonlocal reads
        reads += 1
        if heading == 0 and reads == 3:
            return 3.3
        return vane_voltage((heading + 22.5) % 360)

    out = io.StringIO()
    result = cli.main(
        ["calibrate", "--output", str(output), "--samples", "3", "--eight-positions"],
        adc_factory=lambda _: FakeADC({0: voltage}), input_fn=answer, sleep=lambda _: None,
        out=out, err=io.StringIO(),
    )
    assert result == 1
    assert output.read_text() == "existing"
    assert "N (0): 1 of 3 samples report a open fault" in out.getvalue()


@pytest.mark.parametrize("option,total", [([], 8), (["--eight-positions"], 8), (["--all-positions"], 16)])
@pytest.mark.parametrize("verify", [False, True])
def test_setup_terminal_shows_progress_for_completed_positions(tmp_path, option, total, verify):
    class TerminalOutput(io.StringIO):
        def isatty(self):
            return True

    headings = [heading for heading, _ in NOMINAL_RESISTANCES]
    current_heading = 0.0

    def answer(prompt):
        nonlocal current_heading
        if "connected" in prompt or "Install the calibration?" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        current_heading = next(
            heading for heading in headings if f"({heading:g} deg)" in prompt
        )
        return ""

    out = TerminalOutput()
    output = tmp_path / "calibration.json"
    arguments = ["setup", "--output", str(output), "--samples", "3", *option]
    if verify:
        arguments.append("--verify")
    prompts = []

    def record_answer(prompt):
        prompts.append(prompt)
        return answer(prompt)

    result = cli.main(
        arguments,
        adc_factory=lambda args: FakeADC({0: lambda: vane_voltage(current_heading)}),
        address_scanner=lambda bus: [0x48],
        input_fn=record_answer,
        sleep=lambda _: None,
        out=out,
        err=io.StringIO(),
    )
    text = out.getvalue()
    assert result == 0
    assert output.exists()
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["nominal_electrical_offset_deg"] == 0
    assert metadata["positions_measured"] == total
    assert metadata["positions_inferred"] == 16 - total
    assert sum("Point the vane into wind" in prompt for prompt in prompts) == total
    assert sum("Verification:" in prompt for prompt in prompts) == (total if verify else 0)
    count = 5 if verify else 4
    steps = [
        f"== Step 1 of {count}: Connect and configure ==",
        f"== Step 2 of {count}: Check connection ==",
        f"== Step 3 of {count}: Measure directions ==",
    ]
    if verify:
        steps.append("== Step 4 of 5: Verify directions ==")
    steps.append(f"== Step {count} of {count}: Install calibration ==")
    assert [line for line in text.splitlines() if line.startswith("== Step ")] == steps
    assert f"Calibration [{'#' * 16}] {total}/{total} (100%)" in text
    assert (f"Verification [{'#' * 16}] {total}/{total} (100%)" in text) == verify
    assert f"Calibration [{'-' * 16}] 0/{total} (0%)" in text
    assert f"Calibration [{'#' * 8}{'-' * 8}] {total // 2}/{total} (50%)" in text
    assert "[OK] Setup complete" in text
    assert "\x1b" not in text


def test_setup_terminal_does_not_report_completion_after_connection_failure():
    class TerminalOutput(io.StringIO):
        def isatty(self):
            return True

    out = TerminalOutput()
    err = io.StringIO()
    result = cli.main(
        ["setup"],
        out=out,
        err=err,
        input_fn=lambda prompt: "yes",
        address_scanner=lambda bus: [],
        adc_factory=lambda args: pytest.fail("ADC opened"),
    )
    assert result == 1
    assert "No I2C devices answered" in err.getvalue()
    assert "[OK] Setup complete" not in out.getvalue()
    assert "Step 2 of" not in out.getvalue()


def test_setup_terminal_explains_how_to_address_adc_open_failure(tmp_path):
    class TerminalOutput(io.StringIO):
        def isatty(self):
            return True

    answers = iter(["yes", "", "", "N"])
    err = io.StringIO()

    def fail_open(args):
        raise OSError("permission denied")

    result = cli.main(
        ["setup", "--output", str(tmp_path / "calibration.json")],
        out=TerminalOutput(),
        err=err,
        input_fn=lambda prompt: next(answers),
        address_scanner=lambda bus: [0x48],
        adc_factory=fail_open,
    )
    assert result == 1
    assert "Can't open the ADC: permission denied" in err.getvalue()
    assert "I2C permissions, power and wiring" in err.getvalue()


def test_setup_calibrates_rotated_housing_and_reports_nominal_offset(tmp_path):
    rotation = 90.0
    heading = 0.0
    points = iter(CARDINAL_HEADINGS)

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt or "Install the calibration?" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Verification:" in prompt:
            heading = next(
                value for value in setup_workflow.VERIFICATION_HEADINGS if f"({value:g} deg)" in prompt
            )
        else:
            heading = next(points)
        return ""

    out = io.StringIO()
    output = tmp_path / "calibration.json"
    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3"],
        adc_factory=lambda args: FakeADC({0: lambda: vane_voltage((heading + rotation) % 360)}),
        address_scanner=lambda bus: [0x48],
        input_fn=answer,
        sleep=lambda _: None,
        out=out,
        err=io.StringIO(),
    )
    assert result == 0
    assert "Best-fit nominal electrical pattern offset: 90 deg" in out.getvalue()
    assert "differ from the published values" not in out.getvalue()
    assert json.loads(output.read_text())["metadata"]["nominal_electrical_offset_deg"] == 90
    table = DirectionTable.from_json(output.read_text())
    assert table.match(vane_voltage(22.5 + rotation) / 3.3)[0] == 22.5


@pytest.mark.parametrize("selection,expected_retries", [
    ("NE", [45.0]), ("suggested", [45.0]),
])
def test_setup_remeasures_only_selected_duplicate_positions(tmp_path, selection, expected_retries):
    rotation = 270.0
    field_ratios = {
        0.0: 0.9622, 45.0: vane_voltage(315.0) / 3.3, 90.0: 0.8745,
        135.0: 0.6342, 180.0: 0.1753, 225.0: 0.3185, 270.0: 0.4544, 315.0: 0.7724,
    }
    heading = 0.0
    measured = []
    verification = []
    output = tmp_path / "calibration.json"
    output.write_text("existing calibration")

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Positions to retry" in prompt:
            assert output.read_text() == "existing calibration"
            return selection
        if "Install the calibration?" in prompt:
            assert output.read_text() == "existing calibration"
            return "yes"
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        if "Verification:" in prompt:
            verification.append(heading)
        else:
            measured.append(heading)
        return ""

    def voltage():
        # The first NE measurement accidentally repeats the N position.
        actual = 0.0 if heading == 45.0 and measured.count(45.0) == 1 and not verification else heading
        return 3.3 * field_ratios[actual]

    out = io.StringIO()
    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3", "--eight-positions", "--verify"],
        adc_factory=lambda _: FakeADC({0: voltage}),
        address_scanner=lambda _: [0x48], input_fn=answer, sleep=lambda _: None,
        out=out, err=io.StringIO(),
    )
    assert result == 0
    assert measured == list(CARDINAL_HEADINGS) + expected_retries
    assert len(verification) == 8
    assert "Suggested positions to remeasure: NE (45)" in out.getvalue()
    assert "Best-fit nominal electrical pattern offset: 270 deg" in out.getvalue()
    assert "do not apply it again" in out.getvalue()
    data = json.loads(output.read_text())
    assert data["metadata"]["nominal_electrical_offset_deg"] == 270
    assert data["metadata"]["samples_used_by_heading"]["45"] == 3
    assert data["metadata"]["samples_recorded_by_heading"]["45"] == 6
    assert "0 compatible earlier sample(s)" in out.getvalue()
    assert "3 earlier sample(s) differ" in out.getvalue()
    table = DirectionTable.from_json(json.dumps(data))
    for physical, _ in NOMINAL_RESISTANCES:
        assert table.match(vane_voltage((physical + rotation) % 360) / 3.3)[0] == physical


@pytest.mark.parametrize("mode", ["accept", "decline", "verification_fails"])
def test_setup_can_explicitly_infer_one_bad_primary_and_records_its_source(tmp_path, mode):
    heading = 0.0
    measured = []
    verification = []
    output = tmp_path / "vane.json"
    output.write_text("existing")
    selections = iter(["infer", ""])

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Positions to retry" in prompt:
            assert "'infer'" in prompt
            return next(selections)
        if "Use the unmeasured model value" in prompt:
            assert output.read_text() == "existing"
            return "no" if mode == "decline" else "yes"
        if "Retry this verification position" in prompt:
            return "no"
        if "Install the calibration?" in prompt:
            return "yes"
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        if "Verification:" in prompt:
            verification.append(heading)
        else:
            measured.append(heading)
        return ""

    def voltage():
        actual = 45.0 if heading == 0.0 and not verification else heading
        if mode == "verification_fails" and verification:
            actual = 45.0
        return vane_voltage((actual + 270.0) % 360)

    out = io.StringIO()
    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3", "--eight-positions", "--verify"],
        adc_factory=lambda _: FakeADC({0: voltage}), address_scanner=lambda _: [0x48],
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    )
    assert result == (0 if mode == "accept" else 1)
    assert measured == list(CARDINAL_HEADINGS)
    assert "Model inference available for N (0)" in out.getvalue()
    assert "not a measurement" in out.getvalue()
    if mode != "accept":
        assert len(verification) == (0 if mode == "decline" else 1)
        assert output.read_text() == "existing"
        return
    assert len(verification) == 8
    data = json.loads(output.read_text())
    assert data["metadata"]["positions_measured"] == 7
    assert data["metadata"]["positions_inferred"] == 9
    assert data["metadata"]["model_inferred_primary_headings_deg"] == [0]
    table = DirectionTable.from_json(json.dumps(data))
    for physical, _ in NOMINAL_RESISTANCES:
        assert table.match(vane_voltage((physical + 270) % 360) / 3.3)[0] == physical


def test_field_readings_offer_inference_but_reject_unsafe_inferred_table(tmp_path):
    ratios = [0.7726, 0.8998, 0.8748, 0.6343, 0.1754, 0.3186, 0.4543, 0.7722]
    values = dict(zip(CARDINAL_HEADINGS, ratios))
    output = tmp_path / "vane.json"
    output.write_text("existing")
    heading = 0.0
    selections = iter(["infer", ""])

    def answer(prompt):
        nonlocal heading
        if "Positions to retry" in prompt:
            return next(selections)
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        return ""

    out = io.StringIO()
    assert cli.main(
        ["calibrate", "--output", str(output), "--samples", "3"],
        adc_factory=lambda _: FakeADC({0: lambda: values[heading] * 3.3}),
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 1
    assert "Model inference available for N (0)" in out.getvalue()
    assert "Model inference for N cannot pass the calibration checks" in out.getvalue()
    assert "NNE (22.5) and E (90)" in out.getvalue()
    assert output.read_text() == "existing"


def test_field_readings_allow_multiple_targeted_retries_after_poor_fit(tmp_path):
    first = dict(zip(CARDINAL_HEADINGS, [0.7726, 0.8998, 0.8748, 0.6343, 0.1754, 0.3186, 0.4543, 0.7722]))
    retries = {0.0: [0.7501, 0.9622], 315.0: [0.9321, 0.7722], 45.0: [0.9324]}
    counts = dict.fromkeys(CARDINAL_HEADINGS, 0)
    selections = iter(["suggested", "suggested", "NE"])
    prompts = []
    heading = 0.0

    def answer(prompt):
        nonlocal heading
        if "Positions to retry" in prompt:
            prompts.append(prompt)
            return next(selections)
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        counts[heading] += 1
        return ""

    def voltage():
        attempt = counts[heading] - 2
        ratio = first[heading] if attempt < 0 else retries[heading][attempt]
        return ratio * 3.3

    output = tmp_path / "vane.json"
    out = io.StringIO()
    assert cli.main(
        ["calibrate", "--output", str(output), "--samples", "3"],
        adc_factory=lambda _: FakeADC({0: voltage}), input_fn=answer,
        sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 0
    assert len(prompts) == 3
    assert counts == {0.0: 3, 45.0: 2, 90.0: 1, 135.0: 1, 180.0: 1, 225.0: 1, 270.0: 1, 315.0: 1}
    assert "The nominal model narrows a close pair; this is not proof of error" in out.getvalue()
    assert json.loads(output.read_text())["metadata"]["nominal_electrical_offset_deg"] == 270


def test_calibrate_retries_one_of_two_duplicate_positions_in_all_position_mode(tmp_path):
    rotation = 22.5
    headings = [h for h, _ in NOMINAL_RESISTANCES]
    measured = []
    heading = 0.0

    def answer(prompt):
        nonlocal heading
        if "Positions to retry" in prompt:
            return "NNE"
        heading = next(h for h in headings if f"({h:g} deg)" in prompt)
        measured.append(heading)
        return ""

    def voltage():
        actual = 45.0 if heading == 22.5 and measured.count(22.5) == 1 else heading
        return vane_voltage((actual + rotation) % 360)

    output = tmp_path / "vane.json"
    out = io.StringIO()
    result = cli.main(
        ["calibrate", "--output", str(output), "--samples", "3", "--all-positions"],
        adc_factory=lambda _: FakeADC({0: voltage}), input_fn=answer,
        sleep=lambda _: None, out=out, err=io.StringIO(),
    )
    assert result == 0
    assert measured == headings + [22.5]
    assert "Suggested positions to remeasure: NNE (22.5), NE (45)" in out.getvalue()
    data = json.loads(output.read_text())
    assert data["metadata"]["nominal_electrical_offset_deg"] == 22.5
    table = DirectionTable.from_json(json.dumps(data))
    for physical in headings:
        assert table.match(vane_voltage((physical + rotation) % 360) / 3.3)[0] == physical


def test_retry_selection_maps_inferred_positions_to_measured_neighbours():
    error = CalibrationError(["noisy inferred position"], [337.5])
    answers = iter(["bad", "suggested"])
    out = io.StringIO()
    result = setup_workflow._retry_selection(error, list(CARDINAL_HEADINGS), lambda _: next(answers), out)
    assert result == [0.0, 315.0]
    assert "N (0), NW (315)" in out.getvalue()
    assert "Choose measured positions" in out.getvalue()


def test_retry_selection_uses_unique_model_candidate_for_a_close_inferred_pair():
    ratios = [0.9620, 0.9317, 0.8748, 0.6343, 0.1754, 0.2308, 0.4546, 0.7501]
    measured = [(heading, [ratio] * 40) for heading, ratio in zip(CARDINAL_HEADINGS, ratios)]
    with pytest.raises(CalibrationError) as caught:
        calibrated_table_from_cardinals(measured)
    candidates = setup_workflow.cardinal_model_candidates(measured, DEFAULT_PULLUP_OHMS)
    inference = setup_workflow.inferred_cardinal_candidate(DEFAULT_PULLUP_OHMS, candidates)
    out = io.StringIO()
    result = setup_workflow._retry_selection(
        caught.value, list(CARDINAL_HEADINGS), lambda _: "suggested", out, inference=inference,
    )
    assert result == [225.0]
    assert "Suggested positions to remeasure: SW (225)" in out.getvalue()
    assert "not proof" in out.getvalue()


def test_model_narrowing_does_not_hide_an_independent_close_pair():
    error = CalibrationError(
        ["two close pairs"], [0.0, 45.0, 90.0, 135.0],
        [(0.0, 45.0), (90.0, 135.0)],
    )
    result = setup_workflow._retry_selection(
        error, list(CARDINAL_HEADINGS), lambda _: "suggested", io.StringIO(),
        inference=(45.0, 0.9, 0.0),
    )
    assert result == [45.0, 90.0, 135.0]


@pytest.mark.parametrize(
    ("nw_error", "expected"),
    [(0.0182, [45.0, 315.0]), (0.009, [0.0, 45.0, 315.0])],
)
def test_model_narrows_close_pair_to_the_more_discrepant_measured_source(nw_error, expected):
    error = CalibrationError(
        ["two close inferred pairs"], [315.0, 337.5, 45.0, 22.5],
        [(315.0, 337.5), (45.0, 22.5)],
    )
    out = io.StringIO()
    result = setup_workflow._retry_selection(
        error, list(CARDINAL_HEADINGS), lambda _: "suggested", out,
        inference=(45.0, 0.9269, 270.0),
        model_errors={0.0: 0.0051, 45.0: 0.1043, 315.0: nw_error},
    )
    assert result == expected
    assert "not proof" in out.getvalue()


def test_retry_suggestions_attribute_inferred_noise_to_its_noisy_input():
    measured = [
        (heading, [divider_ratio(dict(NOMINAL_RESISTANCES)[(heading + 270) % 360],
                                 DEFAULT_PULLUP_OHMS)] * 40)
        for heading in CARDINAL_HEADINGS
    ]
    measured = [(h, samples[:24] + [0.822] * 16 if h == 45 else samples) for h, samples in measured]
    with pytest.raises(CalibrationError) as caught:
        calibrated_table_from_cardinals(measured)
    assert caught.value.headings == {45.0}


def test_field_like_noise_suggests_only_noisy_measured_sources():
    ratios = [0.9623, 0.9317, 0.8746, 0.6343, 0.1754, 0.3187, 0.4545, 0.7719]
    outliers = {45.0: 0.8221, 90.0: 0.5812, 315.0: 0.7491}
    measured = [
        (heading, [ratio] * 24 + [outliers[heading]] * 16 if heading in outliers else [ratio] * 40)
        for heading, ratio in zip(CARDINAL_HEADINGS, ratios)
    ]
    with pytest.raises(CalibrationError) as caught:
        calibrated_table_from_cardinals(measured)
    assert caught.value.headings == {45.0, 90.0, 315.0}


def test_retry_aggregates_compatible_previous_samples_and_reports_exclusions(tmp_path):
    heading = 0.0
    captures = dict.fromkeys(CARDINAL_HEADINGS, 0)
    sample_index = 0

    def answer(prompt):
        nonlocal heading, sample_index
        if "Positions to retry" in prompt:
            return "suggested"
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        captures[heading] += 1
        sample_index = 0
        return ""

    def voltage():
        nonlocal sample_index
        sample_index += 1
        if heading == 45 and captures[heading] == 1 and sample_index == 1:
            return 0.822 * 3.3
        return vane_voltage((heading + 270) % 360)

    out = io.StringIO()
    output = tmp_path / "vane.json"
    assert cli.main(
        ["calibrate", "--output", str(output), "--samples", "19"],
        adc_factory=lambda _: FakeADC({0: voltage}), input_fn=answer,
        sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 0
    assert captures[45.0] == 2
    assert all(count == 1 for heading, count in captures.items() if heading != 45)
    assert "18 compatible" in out.getvalue()
    assert "1 earlier" in out.getvalue()
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["samples_used_by_heading"]["45"] == 37


def test_retry_does_not_hide_unstable_new_capture_behind_old_samples(tmp_path):
    heading = 0.0
    captures = dict.fromkeys(CARDINAL_HEADINGS, 0)
    sample_index = 0

    def answer(prompt):
        nonlocal heading, sample_index
        if "Positions to retry" in prompt:
            return "suggested"
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        captures[heading] += 1
        sample_index = 0
        return ""

    def voltage():
        nonlocal sample_index
        sample_index += 1
        bad_count = {1: 1, 2: 2}.get(captures[heading], 0)
        if heading == 45 and sample_index <= bad_count:
            return 0.822 * 3.3
        return vane_voltage((heading + 270) % 360)

    output = tmp_path / "vane.json"
    assert cli.main(
        ["calibrate", "--output", str(output), "--samples", "19"],
        adc_factory=lambda _: FakeADC({0: voltage}), input_fn=answer,
        sleep=lambda _: None, out=io.StringIO(), err=io.StringIO(),
    ) == 0
    assert captures[45.0] == 3
    assert all(count == 1 for heading, count in captures.items() if heading != 45)
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["samples_used_by_heading"]["45"] == 54
    assert metadata["samples_recorded_by_heading"]["45"] == 57


def test_fault_in_an_excluded_earlier_capture_still_blocks_calibration(tmp_path):
    heading = 0.0
    captures = dict.fromkeys(CARDINAL_HEADINGS, 0)
    sample_index = 0
    selections = iter(["E", ""])

    def answer(prompt):
        nonlocal heading, sample_index
        if "Positions to retry" in prompt:
            return next(selections)
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        captures[heading] += 1
        sample_index = 0
        return ""

    def voltage():
        nonlocal sample_index
        sample_index += 1
        if heading == 90 and captures[heading] == 1 and sample_index == 1:
            return 0.0
        return vane_voltage((heading + 270) % 360)

    output = tmp_path / "vane.json"
    output.write_text("existing")
    out = io.StringIO()
    assert cli.main(
        ["calibrate", "--output", str(output)],
        adc_factory=lambda _: FakeADC({0: voltage}), input_fn=answer,
        sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 1
    assert captures[90.0] == 2
    assert output.read_text() == "existing"
    assert "All captured windows are checked for faults" in out.getvalue()
    assert "Fault thresholds depend on the provisional table" in out.getvalue()


@pytest.mark.parametrize("verify", [False, True])
def test_setup_finishes_in_one_pass_with_bounded_field_like_transients(tmp_path, verify):
    readings = dict(zip(CARDINAL_HEADINGS, [
        0.9620, 0.9317, 0.8748, 0.6343, 0.1754, 0.3186, 0.4546, 0.7723,
    ]))
    outliers = {0.0: 0.8989, 45.0: 0.8220, 180.0: 0.1276, 225.0: 0.2304, 315.0: 0.7491}
    heading = 0.0
    captured = []
    verification = []
    sample_index = 0

    def answer(prompt):
        nonlocal heading, sample_index
        if "connected" in prompt or "Install the calibration?" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Positions to retry" in prompt or "Retry this verification" in prompt:
            pytest.fail(f"unexpected retry: {prompt}")
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        sample_index = 0
        (verification if "Verification:" in prompt else captured).append(heading)
        return ""

    def voltage():
        nonlocal sample_index
        sample_index += 1
        if verification:
            return vane_voltage((heading + 270) % 360)
        if heading in outliers and sample_index <= 15:
            return outliers[heading] * 3.3
        return readings[heading] * 3.3

    out = io.StringIO()
    output = tmp_path / "vane.json"
    assert cli.main(
        ["setup", "--output", str(output), "--eight-positions"] + (["--verify"] if verify else []),
        adc_factory=lambda _: FakeADC({0: voltage}), address_scanner=lambda _: [0x48],
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 0
    assert captured == list(CARDINAL_HEADINGS)
    assert verification == (list(setup_workflow.VERIFICATION_HEADINGS) if verify else [])
    assert "readings exceeded the noise margin" in out.getvalue()
    table = DirectionTable.from_json(output.read_text())
    for physical, _ in NOMINAL_RESISTANCES:
        assert table.match(vane_voltage((physical + 270) % 360) / 3.3)[0] == physical


def test_setup_automatically_rechecks_unstable_capture_before_moving_on(tmp_path):
    heading = 0.0
    captured = []
    verification = []
    sample_index = 0

    def answer(prompt):
        nonlocal heading, sample_index
        if "connected" in prompt or "Install the calibration?" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Captures disagree" in prompt:
            return "keep"
        if "Positions to retry" in prompt or "Retry this verification" in prompt:
            pytest.fail(f"unexpected manual retry: {prompt}")
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        sample_index = 0
        (verification if "Verification:" in prompt else captured).append(heading)
        return ""

    def voltage():
        nonlocal sample_index
        sample_index += 1
        if not verification and heading == 225 and sample_index <= 20:
            return 0.2308 * 3.3
        return vane_voltage((heading + 270) % 360)

    out = io.StringIO()
    output = tmp_path / "vane.json"
    assert cli.main(
        ["setup", "--output", str(output), "--eight-positions", "--verify"],
        adc_factory=lambda _: FakeADC({0: voltage}), address_scanner=lambda _: [0x48],
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 0
    assert captured == list(CARDINAL_HEADINGS)
    assert verification == list(setup_workflow.VERIFICATION_HEADINGS)
    assert "Taking one more capture now" in out.getvalue()
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["samples_recorded_by_heading"]["225"] == 80
    assert metadata["samples_used_by_heading"]["225"] == 60


def test_field_medians_with_synthetic_excursions_complete_without_manual_retries(tmp_path):
    readings = dict(zip(CARDINAL_HEADINGS, [
        0.9620, 0.9317, 0.8748, 0.6343, 0.1754, 0.2308, 0.4546, 0.7501,
    ]))
    ranges = {
        0.0: (0.8989, 0.9630, 6), 45.0: (0.8220, 0.9330, 6),
        90.0: (0.8741, 0.8755, 1), 135.0: (0.6339, 0.6348, 1),
        180.0: (0.1276, 0.1756, 6), 270.0: (0.4542, 0.4549, 1),
    }
    windows = {
        heading: [low] * count + [high] + [readings[heading]] * (39 - count)
        for heading, (low, high, count) in ranges.items()
    }
    windows[225.0] = [0.2304] + [0.2308] * 20 + [0.3186] * 18 + [0.3190] + [0.3186] * 40
    windows[315.0] = [0.7491] + [0.7501] * 23 + [0.7723] * 15 + [0.7729] + [0.7723] * 40
    for heading in CARDINAL_HEADINGS:
        assert median(windows[heading][:40]) == readings[heading]
    captured = []
    verification = []
    heading = 0.0
    sample_index = 0

    def answer(prompt):
        nonlocal heading, sample_index
        if "connected" in prompt or "Install the calibration?" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Captures disagree" in prompt:
            return "keep"
        if "Positions to retry" in prompt or "Retry this verification" in prompt:
            pytest.fail(f"unexpected manual retry: {prompt}")
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        sample_index = 0
        (verification if "Verification:" in prompt else captured).append(heading)
        return ""

    def voltage():
        nonlocal sample_index
        if verification:
            return vane_voltage((heading + 270) % 360)
        ratio = windows[heading][sample_index]
        sample_index += 1
        return ratio * 3.3

    output = tmp_path / "vane.json"
    out = io.StringIO()
    assert cli.main(
        ["setup", "--output", str(output), "--eight-positions", "--verify"],
        adc_factory=lambda _: FakeADC({0: voltage}), address_scanner=lambda _: [0x48],
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 0
    assert captured == list(CARDINAL_HEADINGS)
    assert verification == list(setup_workflow.VERIFICATION_HEADINGS)
    assert out.getvalue().count("Taking one more capture now") == 2
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["samples_recorded_by_heading"]["225"] == 80
    assert metadata["samples_recorded_by_heading"]["315"] == 80
    table = DirectionTable.from_json(output.read_text())
    for physical, _ in NOMINAL_RESISTANCES:
        assert table.match(vane_voltage((physical + 270) % 360) / 3.3)[0] == physical


def test_field_like_readings_offer_immediate_recheck_and_target_remaining_marks(tmp_path):
    readings = dict(zip(CARDINAL_HEADINGS, [
        0.9618, 0.8226, 0.8749, 0.6344, 0.1755, 0.3187, 0.4011, 0.7498,
    ]))
    windows = {heading: [ratio] * 40 for heading, ratio in readings.items()}
    windows[0.0] = [0.9618] * 24 + [0.8994] * 16 + [0.8994] * 40 + [0.9618] * 40
    windows[45.0] += [0.9322] * 40
    windows[270.0] = [0.4011] * 24 + [0.4546] * 16 + [0.4546] * 40
    windows[315.0] += [0.7723] * 40
    attempts = dict.fromkeys(CARDINAL_HEADINGS, 0)
    conflicts = []
    verification = []
    heading = 0.0
    sample_index = 0

    def answer(prompt):
        nonlocal heading, sample_index
        if "connected" in prompt or "Install the calibration?" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Captures disagree" in prompt:
            conflicts.append(heading)
            return "" if heading == 0 else "keep"
        if "Positions to retry" in prompt:
            return "suggested"
        if "Verification:" in prompt:
            heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
            verification.append(heading)
            return ""
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        attempts[heading] += 1
        assert heading != 0 or attempts[heading] == 1
        sample_index = 40 if attempts[heading] > 1 else 0
        return ""

    def voltage():
        nonlocal sample_index
        if verification:
            return vane_voltage((heading + 270) % 360)
        ratio = windows[heading][sample_index]
        sample_index += 1
        return ratio * 3.3

    output = tmp_path / "vane.json"
    out = io.StringIO()
    assert cli.main(
        ["setup", "--output", str(output), "--eight-positions", "--verify"],
        adc_factory=lambda _: FakeADC({0: voltage}), address_scanner=lambda _: [0x48],
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 0
    assert conflicts == [0.0, 270.0]
    assert attempts == {h: 2 if h in (45.0, 315.0) else 1 for h in CARDINAL_HEADINGS}
    assert "Suggested positions to remeasure: NE (45), NW (315)" in out.getvalue()
    assert verification == list(setup_workflow.VERIFICATION_HEADINGS)
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["samples_recorded_by_heading"]["0"] == 120
    assert metadata["samples_used_by_heading"]["0"] == 64
    assert metadata["samples_recorded_by_heading"]["45"] == 80
    assert metadata["samples_used_by_heading"]["45"] == 40
    table = DirectionTable.from_json(output.read_text())
    for physical, _ in NOMINAL_RESISTANCES:
        assert table.match(vane_voltage((physical + 270) % 360) / 3.3)[0] == physical


def test_disagreeing_automatic_captures_can_be_cancelled_without_writing(tmp_path):
    samples = iter([0.9618] * 24 + [0.8994] * 56)
    output = tmp_path / "vane.json"
    output.write_text("existing")

    def answer(prompt):
        return "cancel" if "Captures disagree" in prompt else ""

    assert cli.main(
        ["calibrate", "--output", str(output)],
        adc_factory=lambda _: FakeADC({0: lambda: next(samples) * 3.3}),
        input_fn=answer, sleep=lambda _: None, out=io.StringIO(), err=io.StringIO(),
    ) == 1
    assert output.read_text() == "existing"


def test_automatic_recheck_is_bounded_and_persistent_instability_is_rejected(tmp_path):
    heading = 0.0
    sw_samples = 0

    def answer(prompt):
        nonlocal heading
        if "Positions to retry" in prompt:
            return ""
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        return ""

    def voltage():
        nonlocal sw_samples
        if heading == 225:
            sw_samples += 1
            if sw_samples % 40 <= 20:
                return 0.2308 * 3.3
        return vane_voltage((heading + 270) % 360)

    output = tmp_path / "vane.json"
    output.write_text("existing")
    out = io.StringIO()
    assert cli.main(
        ["calibrate", "--output", str(output)],
        adc_factory=lambda _: FakeADC({0: voltage}), input_fn=answer,
        sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 1
    assert sw_samples == 80
    assert out.getvalue().count("Taking one more capture now") == 1
    assert output.read_text() == "existing"


def test_retry_selection_allows_manual_choice_when_culprit_is_unknown():
    out = io.StringIO()
    answers = iter(["suggested", "NE, 270"])
    result = setup_workflow._retry_selection(
        CalibrationError(["poor fit"]), list(CARDINAL_HEADINGS), lambda _: next(answers), out,
    )
    assert result == [45.0, 270.0]
    assert "could not identify specific positions" in out.getvalue()
    assert "Choose measured positions" in out.getvalue()


@pytest.mark.parametrize("closed_input", [False, True])
def test_rejected_calibration_cancel_or_eof_preserves_existing_file(tmp_path, closed_input):
    output = tmp_path / "vane.json"
    output.write_text("existing")
    headings = iter(h for h, _ in NOMINAL_RESISTANCES)
    heading = 0.0
    err = io.StringIO()

    def answer(prompt):
        nonlocal heading
        if "Positions to retry" in prompt:
            if closed_input:
                raise EOFError
            return ""
        heading = next(headings)
        return ""

    def voltage():
        return vane_voltage(90.0 if heading == 67.5 else heading)

    result = cli.main(
        ["calibrate", "--output", str(output), "--samples", "3", "--all-positions"],
        adc_factory=lambda _: FakeADC({0: voltage}), input_fn=answer,
        sleep=lambda _: None, out=io.StringIO(), err=err,
    )
    assert result == 1
    assert output.read_text() == "existing"
    if closed_input:
        assert "Input closed" in err.getvalue()


def test_all_position_calibration_reports_poor_nominal_fit_without_guessing(tmp_path):
    headings = [h for h, _ in NOMINAL_RESISTANCES]
    electrical = headings.copy()
    electrical[0], electrical[2] = electrical[2], electrical[0]
    readings = dict(zip(headings, electrical))
    heading = 0.0

    def answer(prompt):
        nonlocal heading
        heading = next(h for h in headings if f"({h:g} deg)" in prompt)
        return ""

    output = tmp_path / "vane.json"
    out = io.StringIO()
    assert cli.main(
        ["calibrate", "--output", str(output), "--samples", "3", "--all-positions"],
        adc_factory=lambda _: FakeADC({0: lambda: vane_voltage(readings[heading])}),
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 0
    assert "No reliable nominal electrical pattern fit" in out.getvalue()
    assert json.loads(output.read_text())["metadata"]["nominal_electrical_offset_deg"] is None


@pytest.mark.parametrize("rotation", [h for h, _ in NOMINAL_RESISTANCES])
def test_full_table_fit_recognizes_each_nominal_rotation(rotation):
    table = DirectionTable(
        (heading, vane_voltage((heading + rotation) % 360) / 3.3)
        for heading, _ in NOMINAL_RESISTANCES
    )
    assert full_table_nominal_rotation(table, DEFAULT_PULLUP_OHMS) == rotation


def test_full_table_fit_does_not_guess_from_compressed_pattern():
    table = DirectionTable((heading, 0.1 + i * 0.008) for i, (heading, _) in enumerate(NOMINAL_RESISTANCES))
    assert full_table_nominal_rotation(table, DEFAULT_PULLUP_OHMS) is None


def test_setup_verification_can_retry_only_the_failed_position():
    args = cli.build_parser().parse_args(["setup", "--samples", "3"])
    table = DirectionTable.from_resistances()
    verification = []
    retries = []
    heading = 0.0

    def answer(prompt):
        nonlocal heading
        if "Retry this verification position" in prompt:
            retries.append(heading)
            return "yes"
        if "Install the calibration?" in prompt:
            return "yes"
        heading = next(h for h in setup_workflow.VERIFICATION_HEADINGS if f"({h:g} deg)" in prompt)
        verification.append(heading)
        return ""

    def voltage():
        actual = 90.0 if heading == 0.0 and verification.count(0.0) == 1 else heading
        return vane_voltage(actual)

    assert setup_workflow.confirm_setup_calibration(
        args, FakeADC({0: voltage}), table, io.StringIO(), answer, lambda _: None,
    )
    assert retries == [0.0]
    assert verification == [0.0, *setup_workflow.VERIFICATION_HEADINGS]


def test_setup_reports_failed_verification_median_against_calibration():
    readings = dict(zip(CARDINAL_HEADINGS, [
        0.9622, 0.9321, 0.8748, 0.6343, 0.1754, 0.3188, 0.4545, 0.7496,
    ]))
    table = calibrated_table_from_cardinals(
        [(heading, [ratio] * 40) for heading, ratio in readings.items()]
    )
    args = cli.build_parser().parse_args(["setup"])
    heading = 0.0

    def answer(prompt):
        nonlocal heading
        if "Retry this verification position" in prompt:
            return ""
        heading = next(h for h in setup_workflow.VERIFICATION_HEADINGS if f"({h:g} deg)" in prompt)
        return ""

    def voltage():
        return (0.8226 if heading == 45.0 else readings[heading]) * 3.3

    out = io.StringIO()
    assert not setup_workflow.confirm_setup_calibration(
        args, FakeADC({0: voltage}), table, out, answer, lambda _: None,
    )
    assert "40 of 40 readings did not decode as north-east" in out.getvalue()
    assert "ratio 0.8226" in out.getvalue()
    assert "calibration ratio 0.9321" in out.getvalue()
    assert "verification sample range 0.8226 to 0.8226" in out.getvalue()


def test_setup_rejects_intermediate_marks_without_overwriting_calibration(tmp_path):
    heading = 0.0
    points = iter(CARDINAL_HEADINGS)

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt:
            return "yes"
        if "Positions to retry" in prompt:
            return ""
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Verification:" in prompt or "Install the calibration?" in prompt:
            pytest.fail("incompatible calibration reached verification")
        heading = next(points)
        return ""

    output = tmp_path / "calibration.json"
    output.write_text("existing calibration")
    out = io.StringIO()
    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3"],
        adc_factory=lambda args: FakeADC({0: lambda: vane_voltage((heading + 22.5) % 360)}),
        address_scanner=lambda bus: [0x48],
        input_fn=answer,
        sleep=lambda _: None,
        out=out,
        err=io.StringIO(),
    )
    assert result == 1
    assert "use --all-positions" in out.getvalue()
    assert output.read_text() == "existing calibration"


def test_cli_setup_does_not_install_without_live_reading_confirmation(tmp_path):
    heading = CARDINAL_HEADINGS[0]
    points = iter(CARDINAL_HEADINGS)

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt:
            return "yes"
        if "address" in prompt:
            return "0x48"
        if "Pull-up resistor number" in prompt:
            return "2"
        if "Supply-sense jumper channel" in prompt:
            return "1"
        if "Verification:" in prompt:
            heading = next(
                expected for expected in setup_workflow.VERIFICATION_HEADINGS
                if f"({expected:g} deg)" in prompt
            )
            return ""
        if "Install the calibration?" in prompt:
            return "no"
        heading = next(points)
        return ""

    output = tmp_path / "calibration.json"
    out = io.StringIO()
    code = cli.main(
        ["setup", "--output", str(output), "--samples", "3", "--verify"],
        adc_factory=lambda args: FakeADC({0: lambda: vane_voltage(heading), 1: 3.3}),
        address_scanner=lambda bus: [0x48],
        input_fn=answer,
        sleep=lambda _: None,
        out=out,
        err=io.StringIO(),
    )
    assert code == 1
    assert "Verification median: 0.0 deg N" in out.getvalue()
    assert "Calibration not installed" in out.getvalue()
    assert not output.exists()


def test_cli_setup_hard_fails_a_wrong_verification_heading(tmp_path):
    heading = CARDINAL_HEADINGS[0]
    points = iter(CARDINAL_HEADINGS)

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt:
            return "yes"
        if "Retry this verification position" in prompt:
            return ""
        if "address" in prompt:
            return "48"
        if "Pull-up resistor number" in prompt:
            return "2"
        if "Supply-sense jumper channel" in prompt:
            return "1"
        if "Verification:" in prompt:
            heading = 90.0
            return ""
        if "Install the calibration?" in prompt:
            pytest.fail("installation prompted after failed verification")
        heading = next(points)
        return ""

    output = tmp_path / "calibration.json"
    out = io.StringIO()
    code = cli.main(
        ["setup", "--output", str(output), "--samples", "3", "--verify"],
        adc_factory=lambda args: FakeADC({0: lambda: vane_voltage(heading), 1: 3.3}),
        address_scanner=lambda bus: [0x48],
        input_fn=answer,
        sleep=lambda _: None,
        out=out,
        err=io.StringIO(),
    )
    assert code == 1
    assert "did not decode as north (0 deg)" in out.getvalue()
    assert not output.exists()


def test_cli_setup_all_positions_rejects_wrong_intermediate_and_preserves_file(tmp_path):
    heading = 0.0
    degrees = [value for value, _ in NOMINAL_RESISTANCES]

    def prompt_heading(prompt):
        return next(value for value in degrees if f"({value:g} deg)" in prompt)

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt:
            return "yes"
        if "Retry this verification position" in prompt:
            return ""
        if "address" in prompt:
            return "0x48"
        if "Pull-up resistor number" in prompt:
            return "2"
        if "Supply-sense jumper channel" in prompt:
            return "1"
        if "Verification:" in prompt:
            expected = prompt_heading(prompt)
            heading = 45.0 if expected == 22.5 else expected
            return ""
        if "Install the calibration?" in prompt:
            pytest.fail("installation prompted after failed intermediate verification")
        heading = prompt_heading(prompt)
        return ""

    output = tmp_path / "calibration.json"
    output.write_text("existing calibration")
    out = io.StringIO()
    code = cli.main(
        ["setup", "--output", str(output), "--samples", "3", "--all-positions", "--verify"],
        adc_factory=lambda args: FakeADC({0: lambda: vane_voltage(heading), 1: 3.3}),
        address_scanner=lambda bus: [0x48],
        input_fn=answer,
        sleep=lambda _: None,
        out=out,
        err=io.StringIO(),
    )
    assert code == 1
    assert "did not decode as north-north-east (22.5 deg)" in out.getvalue()
    assert output.read_text() == "existing calibration"


def test_setup_verification_uses_median_of_multiple_readings():
    args = cli.build_parser().parse_args(["setup", "--samples", "4"])
    table = DirectionTable.from_resistances()
    samples = []
    for heading in setup_workflow.VERIFICATION_HEADINGS:
        samples.extend([vane_voltage((heading + 45) % 360)] + [vane_voltage(heading)] * 3)
    values = iter(samples)
    adc = FakeADC({0: lambda: next(values)})
    prompts = []
    out = io.StringIO()

    def answer(prompt):
        prompts.append(prompt)
        return "yes" if "Install the calibration?" in prompt else ""

    assert setup_workflow.confirm_setup_calibration(args, adc, table, out, answer, lambda _: None)
    assert len(prompts) == len(setup_workflow.VERIFICATION_HEADINGS) + 1
    assert out.getvalue().count("(4 readings)") == len(setup_workflow.VERIFICATION_HEADINGS)


def test_sample_ratios_counts_down_and_records_for_five_seconds():
    clock = [0.0]
    read_times = []

    class TimedADC(FakeADC):
        def read_voltage(self, channel):
            read_times.append(clock[0])
            clock[0] += 0.02
            return super().read_voltage(channel)

    vane = WindVane(TimedADC({0: 1.0}))
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        clock[0] += seconds

    out = io.StringIO()
    ratios = setup_workflow._sample_ratios(vane, 24, out, sleep, lambda: clock[0])
    assert len(ratios) == 24
    assert sleeps[:3] == [1.0, 1.0, 1.0]
    assert sleeps[3:] == pytest.approx([5.0 / 23 - 0.02] * 23)
    assert read_times[-1] - read_times[0] == pytest.approx(5.0)
    assert "Recorded 24 samples over 5 seconds" in out.getvalue()


def test_sample_ratios_restarts_window_after_supply_fault():
    clock = [0.0]
    read_times = []
    supplies = iter([3.3, 2.0, 3.3, 3.3, 3.3])
    voltages = iter([2.0, 2.0, 1.0, 1.0, 1.0])

    class TimedADC(FakeADC):
        def read_voltage(self, channel):
            if channel == 0:
                read_times.append(clock[0])
                return next(voltages)
            return next(supplies)

    vane = WindVane(cli._SupplyCheckedADC(TimedADC({}), 1, 3.3), supply_channel=1)

    def sleep(seconds):
        clock[0] += seconds

    out = io.StringIO()
    ratios = setup_workflow._sample_ratios(vane, 3, out, sleep, lambda: clock[0])
    assert ratios == pytest.approx([1.0 / 3.3] * 3)
    assert read_times[-3:] == pytest.approx([8.5, 11.0, 13.5])
    assert "Retrying position (1/2)" in out.getvalue()


def test_setup_sample_error_recommends_current_default(capsys):
    with pytest.raises(SystemExit):
        cli.main(["calibrate", "--output", "vane.json", "--samples", "1"])
    assert "40 is the recommended setting" in capsys.readouterr().err


def test_setup_verification_rejects_faults_within_the_mismatch_budget():
    args = cli.build_parser().parse_args(["setup", "--samples", "5"])
    correct = vane_voltage(setup_workflow.VERIFICATION_HEADINGS[0])
    values = iter([3.3, correct, correct, correct, correct])
    adc = FakeADC({0: lambda: next(values)})
    out = io.StringIO()

    assert not setup_workflow.confirm_setup_calibration(
        args,
        adc,
        DirectionTable.from_resistances(),
        out,
        lambda prompt: "",
        lambda _: None,
    )
    assert "1 of 5 readings did not decode" in out.getvalue()
    assert "1 of these readings reported a short or open fault" in out.getvalue()
    assert out.getvalue().lower().count("calibration was not installed") == 1


@pytest.mark.parametrize(("sample_count", "bad_count", "fault", "expected"), [
    (3, 0, False, True), (3, 1, False, False), (5, 1, False, True), (5, 2, False, False),
    (39, 9, False, True), (39, 10, False, False), (40, 10, False, True),
    (40, 11, False, False), (40, 1, True, False),
])
def test_setup_verification_allows_quarter_of_samples_but_never_ignores_faults(
    sample_count, bad_count, fault, expected,
):
    args = cli.build_parser().parse_args(["setup", "--samples", str(sample_count)])
    table = DirectionTable.from_resistances()
    samples = []
    for index, heading in enumerate(setup_workflow.VERIFICATION_HEADINGS):
        wrong = 0.0 if fault else (vane_voltage(0.0) + vane_voltage(292.5)) / 2 + 0.001
        samples.extend(([wrong] * bad_count if index == 0 else [])
                       + [vane_voltage(heading)] * (sample_count - (bad_count if index == 0 else 0)))
    values = iter(samples)
    out = io.StringIO()
    result = setup_workflow.confirm_setup_calibration(
        args, FakeADC({0: lambda: next(values)}), table, out,
        lambda prompt: "yes" if "Install the calibration?" in prompt else "", lambda _: None,
    )
    assert f"Verification permits up to {sample_count // 4} of {sample_count} readings" in out.getvalue()
    assert result is expected
    if expected:
        if bad_count:
            assert f"{bad_count} of {sample_count} readings decoded differently" in out.getvalue()
    elif fault:
        assert "short or open fault" in out.getvalue()
    else:
        assert f"{bad_count} of {sample_count} readings did not decode" in out.getvalue()


def test_setup_verification_rejects_a_split_with_wrong_median():
    args = cli.build_parser().parse_args(["setup", "--samples", "40"])
    values = iter([vane_voltage(45.0)] * 20 + [vane_voltage(0.0)] * 20)
    out = io.StringIO()
    assert not setup_workflow.confirm_setup_calibration(
        args, FakeADC({0: lambda: next(values)}), DirectionTable.from_resistances(),
        out, lambda _: "", lambda _: None,
    )
    assert "20 of 40 readings did not decode as north" in out.getvalue()


def test_setup_verification_accepts_persistent_small_noise():
    args = cli.build_parser().parse_args(["setup", "--samples", "3"])
    table = DirectionTable.from_resistances()
    delta = table.min_separation * 0.2
    samples = []
    for heading in setup_workflow.VERIFICATION_HEADINGS:
        ratio = dict(table.entries)[heading]
        samples.extend(3.3 * (ratio + sign * delta) for sign in (-1, 0, 1))
    values = iter(samples)
    adc = FakeADC({0: lambda: next(values)})
    out = io.StringIO()

    assert setup_workflow.confirm_setup_calibration(
        args,
        adc,
        table,
        out,
        lambda prompt: "yes" if "Install the calibration?" in prompt else "",
        lambda _: None,
    )
    assert out.getvalue().count("(3 readings)") == len(setup_workflow.VERIFICATION_HEADINGS)


@pytest.mark.parametrize("voltage, fault", [(0.0, "short"), (3.3, "open")])
def test_cli_setup_checks_live_vane_connection_before_calibration(tmp_path, voltage, fault):
    def answer(prompt):
        if "connected" in prompt:
            return "yes"
        if "address" in prompt:
            return ""
        if "Pull-up resistor number" in prompt:
            return "2"
        if "Supply-sense jumper channel" in prompt:
            return "1"
        pytest.fail(f"calibration prompt reached after {fault} fault: {prompt}")

    err = io.StringIO()
    output = tmp_path / "calibration.json"
    code = cli.main(
        ["setup", "--output", str(output), "--samples", "3"],
        adc_factory=lambda args: FakeADC({0: voltage, 1: 3.3}),
        address_scanner=lambda bus: [0x48],
        input_fn=answer,
        out=io.StringIO(),
        err=err,
    )
    assert code == 1
    assert f"Connection check failed: ADS1115 A0 reports a {fault} fault" in err.getvalue()
    assert not output.exists()


@pytest.mark.parametrize(("answer", "continued"), [("n", False), ("yes", True)])
def test_setup_requires_confirmation_for_nonstandard_config_register(answer, continued):
    args = cli.build_parser().parse_args(["setup"])
    args.address = 0x52
    args.supply_channel = 1
    adc = FakeADC({0: vane_voltage(0.0), 1: 3.3}, config_word=0x1234)
    out = io.StringIO()
    err = io.StringIO()
    assert setup_workflow.check_setup_connection(
        args, adc, out, err, lambda prompt: answer
    ) is continued
    assert "config sanity check" in err.getvalue()
    if continued:
        assert "Connection check passed" in out.getvalue()
    else:
        assert "was not written to" in err.getvalue()


@pytest.mark.parametrize("config", [0xC383, 0xD383])
def test_setup_does_not_warn_after_a_previous_driver_read(config):
    args = cli.build_parser().parse_args(["setup"])
    args.address = 0x48
    args.supply_channel = 1
    adc = FakeADC({0: vane_voltage(0.0), 1: 3.3}, config_word=config)
    out = io.StringIO()
    err = io.StringIO()
    assert setup_workflow.check_setup_connection(
        args, adc, out, err, lambda prompt: pytest.fail("unexpected confirmation")
    )
    assert err.getvalue() == ""


def test_cli_setup_rejects_an_address_not_found_by_the_scan():
    answers = iter(["yes", "0x48"])
    err = io.StringIO()
    code = cli.main(
        ["setup"],
        input_fn=lambda prompt: next(answers),
        address_scanner=lambda bus: [0x49],
        adc_factory=lambda args: pytest.fail("ADC opened"),
        out=io.StringIO(),
        err=err,
    )
    assert code == 1
    assert "0x48 did not answer" in err.getvalue()


def test_cli_setup_accepts_a_custom_pullup(tmp_path):
    args = cli.build_parser().parse_args(["setup", "--output", str(tmp_path / "vane.json")])
    answers = iter(["yes", "", "5", "5.6", "1"])
    assert cli.cmd_setup(
        args,
        io.StringIO(),
        lambda prompt: next(answers),
        lambda bus: [0x52],
        io.StringIO(),
    )
    assert args.pullup == 5_600
    assert args.supply_channel == 1


def test_cli_setup_can_skip_supply_sensing(tmp_path):
    args = cli.build_parser().parse_args(["setup", "--output", str(tmp_path / "vane.json")])
    answers = iter(["yes", "", "2", "none"])
    out = io.StringIO()
    assert cli.cmd_setup(
        args,
        out,
        lambda prompt: next(answers),
        lambda bus: [0x48],
        io.StringIO(),
    )
    assert args.supply_channel is None
    assert "Supply sensing disabled; assuming 3.3 V" in out.getvalue()
    data = json.loads(setup_workflow._serialize_calibration(args, DirectionTable.from_resistances(), None))
    assert data["metadata"]["supply_sensing_channel"] is None


def test_cli_rejects_abbreviated_hardware_options(capsys):
    with pytest.raises(SystemExit) as exited:
        cli.main(["read", "--addr", "0x49"], out=io.StringIO())
    assert exited.value.code == 2
    assert "unrecognized arguments: --addr" in capsys.readouterr().err


@pytest.mark.parametrize("heading, _", NOMINAL_RESISTANCES)
@pytest.mark.parametrize("sign", [-1, 1])
def test_noise_just_under_half_the_closest_gap_is_tolerated(heading, _, sign):
    table = DirectionTable.from_resistances()
    noise = sign * 0.49 * table.min_separation * 3.3
    vane = WindVane(FakeADC({0: vane_voltage(heading) + noise}), table=table)
    assert vane.read().heading_deg == heading


def test_nominal_table_is_resolvable_by_a_16_bit_adc():
    # 891 and 1000 ohm (67.5 and 90 degrees) are the closest pair: 53 mV apart
    # at 3.3 V, which is ~424 counts on the 4.096 V range.
    gap_volts = DirectionTable.from_resistances().min_separation * 3.3
    assert gap_volts == pytest.approx(0.053, abs=0.0005)
    assert gap_volts / (4.096 / 32768) > 400


@pytest.mark.parametrize(
    "voltage, fault",
    [(3.3, "open"), (3.25, "open"), (0.0, "short"), (0.05, "short")],
)
def test_open_and_short_circuits_are_reported_not_guessed(voltage, fault):
    reading = WindVane(FakeADC({0: voltage})).read()
    assert reading.fault == fault
    assert reading.heading_deg is None
    assert reading.compass is None


def test_extreme_positions_are_not_mistaken_for_faults():
    assert WindVane(FakeADC({0: vane_voltage(270.0)})).read().heading_deg == 270.0
    assert WindVane(FakeADC({0: vane_voltage(112.5)})).read().heading_deg == 112.5


def test_supply_channel_makes_decoding_independent_of_supply_voltage():
    # The rail is far from the assumed 3.3 V: only a measured supply decodes correctly.
    supply = 5.0
    adc = FakeADC({0: vane_voltage(180.0, supply=supply), 1: supply})
    assert WindVane(adc, supply_channel=1).read().heading_deg == 180.0
    assert WindVane(adc, supply_voltage=3.3).read().heading_deg != 180.0


def test_supply_error_within_tolerance_does_not_change_heading():
    table = DirectionTable.from_resistances()
    # SW (16k) and WSW (14.12k) limit this to ~1.35%, hence --supply-channel.
    assert table.supply_tolerance == pytest.approx(0.0135, abs=0.00005)
    for scale in (1 - 0.95 * table.supply_tolerance, 1 + 0.95 * table.supply_tolerance):
        for heading, _ in NOMINAL_RESISTANCES:
            adc = FakeADC({0: vane_voltage(heading) * scale})
            assert WindVane(adc, supply_voltage=3.3).read().heading_deg == heading


def test_supply_error_beyond_tolerance_misreads_southwest():
    scale = 1 - 1.1 * DirectionTable.from_resistances().supply_tolerance
    adc = FakeADC({0: vane_voltage(225.0) * scale})
    assert WindVane(adc, supply_voltage=3.3).read().heading_deg == 247.5


def test_dead_supply_channel_raises():
    with pytest.raises(RuntimeError, match="supply channel"):
        WindVane(FakeADC({0: 1.0, 1: 0.0}), supply_channel=1).read()


@pytest.mark.parametrize("vane_volts, supply_volts, where", [
    (math.nan, 3.3, "vane channel 0"),
    (math.inf, 3.3, "vane channel 0"),
    (-math.inf, 3.3, "vane channel 0"),
    (1.0, math.nan, "supply channel 1"),
    (1.0, math.inf, "supply channel 1"),
])
def test_non_finite_adc_reading_is_not_decoded_as_a_direction(vane_volts, supply_volts, where):
    vane = WindVane(FakeADC({0: vane_volts, 1: supply_volts}), supply_channel=1)
    with pytest.raises(RuntimeError, match=where):
        vane.read()


def test_match_rejects_a_non_finite_ratio():
    table = DirectionTable.from_resistances()
    for ratio in (math.nan, math.inf, -math.inf):
        with pytest.raises(ValueError, match="ratio"):
            table.match(ratio)


def test_supply_channel_must_differ_from_vane_channel():
    with pytest.raises(ValueError):
        WindVane(FakeADC({}), channel=1, supply_channel=1)


@pytest.mark.parametrize("name", ["channel", "supply_channel"])
@pytest.mark.parametrize("value", [-1, 4, True, False, 1.0, "1", [], float("nan")])
def test_constructor_rejects_invalid_channels_with_custom_adc(name, value):
    class UncheckedADC:
        def read_voltage(self, channel):
            pytest.fail("constructor must reject invalid channels before reading")

    with pytest.raises(ValueError, match=name):
        WindVane(UncheckedADC(), **{name: value})


def test_constructor_rejects_missing_vane_channel():
    with pytest.raises(ValueError, match="channel"):
        WindVane(FakeADC({}), channel=None)


@pytest.mark.parametrize("channel", range(4))
def test_constructor_accepts_each_valid_channel_with_custom_adc(channel):
    supply_channel = (channel + 1) % 4
    adc = FakeADC({channel: vane_voltage(90), supply_channel: 3.3})
    assert WindVane(adc, channel=channel, supply_channel=supply_channel).read().heading_deg == 90


@pytest.mark.parametrize(
    "raw, offset, expected, point",
    [(0.0, 0.0, 0.0, "N"), (337.5, 45.0, 22.5, "NNE"), (90.0, -90.0, 0.0, "N"), (180.0, 22.5, 202.5, "SSW")],
)
def test_mounting_offset_wraps_around(raw, offset, expected, point):
    reading = WindVane(FakeADC({0: vane_voltage(raw)}), offset_deg=offset).read()
    assert reading.raw_heading_deg == raw
    assert reading.heading_deg == pytest.approx(expected)
    assert reading.compass == point


def test_circular_mean_handles_wraparound_and_cancellation():
    assert circular_mean([350.0, 10.0]) == pytest.approx(0.0, abs=1e-9)
    assert circular_mean([90.0, 270.0]) is None
    assert circular_mean([]) is None


@pytest.mark.parametrize("heading", [math.nan, math.inf, -math.inf, True])
def test_heading_helpers_reject_invalid_headings(heading):
    with pytest.raises(ValueError, match="heading_deg"):
        compass_point(heading)
    with pytest.raises(ValueError, match="heading_deg"):
        circular_mean([0, heading])


def test_read_average_skips_faulty_samples():
    values = iter([vane_voltage(337.5), 3.3, vane_voltage(22.5), vane_voltage(0.0)])
    vane = WindVane(FakeADC({0: lambda: next(values)}))
    assert vane.read_average(4) == pytest.approx(0.0, abs=1e-9)


@pytest.mark.parametrize("method", ["read_average", "read_average_with_counts"])
@pytest.mark.parametrize("samples, interval, expected_sleeps", [
    (3, 0.5, [0.5, 0.5]),
    (1, 0.5, []),
    (3, 0.0, []),
])
def test_read_average_uses_default_sleep(monkeypatch, method, samples, interval, expected_sleeps):
    sleeps = []
    monkeypatch.setattr("time.sleep", sleeps.append)
    vane = WindVane(FakeADC({0: vane_voltage(0.0)}))

    getattr(vane, method)(samples, interval=interval)

    assert sleeps == expected_sleeps


@pytest.mark.parametrize("good_samples", [1, 8])
def test_read_average_with_counts_distinguishes_sample_quality(good_samples):
    values = iter([vane_voltage(90.0)] * good_samples + [3.3] * (8 - good_samples))
    vane = WindVane(FakeADC({0: lambda: next(values)}), offset_deg=22.5)
    sleeps = []
    average = vane.read_average_with_counts(8, sleep=sleeps.append, interval=0.1)
    assert average.heading_deg == pytest.approx(112.5)
    assert average.good_samples == good_samples
    assert average.total_samples == 8
    assert sleeps == [0.1] * 7


@pytest.mark.parametrize("voltages, good_samples", [
    ([0.0, 3.3], 0),
    ([vane_voltage(90.0), vane_voltage(270.0)], 2),
    ([vane_voltage(337.5), 3.3, vane_voltage(22.5)], 2),
])
def test_read_average_with_counts_handles_faults_cancellation_and_wraparound(voltages, good_samples):
    values = iter(voltages)
    vane = WindVane(FakeADC({0: lambda: next(values)}))
    average = vane.read_average_with_counts(len(voltages))
    assert average.good_samples == good_samples
    assert average.total_samples == len(voltages)
    if len(voltages) == 3:
        assert average.heading_deg == pytest.approx(0.0, abs=1e-9)
    else:
        assert average.heading_deg is None


def test_cli_read_averages_wraparound_and_reports_sample_counts():
        voltages = iter([vane_voltage(337.5), 3.3, vane_voltage(22.5)] * 2)
        out = io.StringIO()
        sleeps = []
        result = cli.main(
            ["read", "--nominal", "--average", "3", "--sample-interval", "0.2",
             "--interval", "2", "--count", "2", "--json"],
            adc_factory=lambda args: FakeADC({0: lambda: next(voltages)}),
            out=out,
            err=io.StringIO(),
            sleep=sleeps.append,
        )
        assert result == 0
        assert [json.loads(line) for line in out.getvalue().splitlines()] == [
            {"heading_deg": 0.0, "compass": "N", "good_samples": 2, "total_samples": 3},
        ] * 2
        assert sleeps == [0.2, 0.2, 2.0, 0.2, 0.2]


@pytest.mark.parametrize("voltages,good_samples", [
        ([0.0, 3.3], 0),
        ([vane_voltage(0), vane_voltage(180)], 2),
])
def test_cli_read_average_reports_unavailable_direction(voltages, good_samples):
        values = iter(voltages)
        out = io.StringIO()
        assert cli.main(
            ["read", "--nominal", "--average", "2", "--count", "1", "--json"],
            adc_factory=lambda args: FakeADC({0: lambda: next(values)}),
            out=out,
            err=io.StringIO(),
            sleep=lambda _: None,
        ) == 0
        assert json.loads(out.getvalue()) == {
            "heading_deg": None, "compass": None, "good_samples": good_samples, "total_samples": 2
        }


def test_cli_reports_version_without_opening_adc(capsys):
        from misol_vane import __version__

        with pytest.raises(SystemExit) as exited:
            cli.main(["--version"], adc_factory=lambda args: pytest.fail("ADC opened"))
        assert exited.value.code == 0
        assert capsys.readouterr().out.strip() == f"misol-vane {__version__}"


@pytest.mark.parametrize("options", [
        ["--average", "0"],
        ["--average", "-1"],
        ["--sample-interval", "-0.1"],
        ["--sample-interval", "nan"],
])
def test_cli_read_rejects_invalid_average_options(options):
        with pytest.raises(SystemExit) as exited:
            cli.main(["read", *options], adc_factory=lambda args: pytest.fail("ADC opened"))
        assert exited.value.code == 2


@pytest.mark.parametrize("method", ["read_average", "read_average_with_counts"])
def test_read_average_propagates_adc_errors(method):
    vane = WindVane(FakeADC({0: math.nan}))
    with pytest.raises(RuntimeError, match="vane channel 0"):
        getattr(vane, method)(2)


@pytest.mark.parametrize("kwargs, name", [
    ({"samples": 0}, "samples"),
    ({"samples": -5}, "samples"),
    ({"samples": 2.0}, "samples"),
    ({"samples": True}, "samples"),
    ({"samples": 2, "interval": -1.0}, "interval"),
    ({"samples": 2, "interval": math.nan}, "interval"),
    ({"samples": 2, "interval": math.inf}, "interval"),
    ({"samples": 2, "interval": -math.inf}, "interval"),
])
@pytest.mark.parametrize("method", ["read_average", "read_average_with_counts"])
def test_read_average_rejects_invalid_arguments(kwargs, name, method):
    vane = WindVane(FakeADC({0: vane_voltage(0.0)}))
    with pytest.raises(ValueError, match=name):
        getattr(vane, method)(**kwargs)


def test_compass_point_boundaries():
    assert compass_point(11.24) == "N"
    assert compass_point(11.25) == "NNE"
    assert compass_point(348.75) == "N"
    assert compass_point(-22.5) == "NNW"


def test_table_rejects_ambiguous_entries():
    with pytest.raises(ValueError, match="same ratio"):
        DirectionTable([(0, 0.5), (90, 0.5)])
    with pytest.raises(ValueError, match="unique"):
        DirectionTable([(0, 0.4), (360, 0.5)])
    with pytest.raises(ValueError, match="between 0 and 1"):
        DirectionTable([(0, 0.4), (90, 1.0)])


@pytest.mark.parametrize("data, message", [
    ([], "object"),
    ({}, "entries"),
    ({"entries": {}}, "entries"),
    ({"entries": [None]}, r"entries\[0\]"),
    ({"entries": [{"ratio": 0.4}]}, r"entries\[0\].*heading_deg"),
    ({"entries": [{"heading_deg": 0}]}, r"entries\[0\].*ratio"),
    ({"entries": [{"heading_deg": 0, "ratio": None}]}, r"entries\[0\].*ratio"),
])
def test_table_json_rejects_malformed_structure(data, message):
    with pytest.raises(ValueError, match=message):
        DirectionTable.from_json(json.dumps(data))


def test_calibrated_table_uses_median_and_round_trips_through_json():
    measured = [(h, [divider_ratio(r, DEFAULT_PULLUP_OHMS) * 1.02] * 3)
                for h, r in NOMINAL_RESISTANCES]
    north = divider_ratio(33_000, DEFAULT_PULLUP_OHMS) * 1.02
    measured[0] = (0.0, [north - 0.001, north + 0.001, north])
    table = calibrated_table(measured)
    assert dict((h, r) for h, r in table.entries)[0.0] == north

    restored = DirectionTable.from_json(table.to_json())
    for (h1, r1), (h2, r2) in zip(restored.entries, table.entries):
        assert h1 == h2
        assert r1 == pytest.approx(r2, abs=1e-6)


def test_median_averages_the_two_middle_samples_for_even_counts():
    assert median([0.4, 0.1, 0.3, 0.2]) == pytest.approx(0.25)
    assert median([0.3, 0.1, 0.2]) == 0.2


def test_calibrated_table_with_sixteen_samples_uses_conventional_median():
    nominal = {h: divider_ratio(r, DEFAULT_PULLUP_OHMS) for h, r in NOMINAL_RESISTANCES}
    measured = [(h, [ratio] * 16) for h, ratio in nominal.items()]
    north = nominal[0.0]
    measured[0] = (0.0, [north - 0.001] * 8 + [north + 0.001] * 8)
    table = calibrated_table(measured)
    assert dict(table.entries)[0.0] == pytest.approx(north)


def nominal_measurements(**overrides):
    measured = {h: [divider_ratio(r, DEFAULT_PULLUP_OHMS)] * 4 for h, r in NOMINAL_RESISTANCES}
    measured.update({float(h): v for h, v in overrides.items()})
    return sorted(measured.items())


def test_between_ratio_matches_the_nominal_in_between_positions():
    # Between two marks both switches close, so their resistors are in parallel.
    ohms = dict(NOMINAL_RESISTANCES)
    for heading in CARDINAL_HEADINGS:
        a = divider_ratio(ohms[heading], DEFAULT_PULLUP_OHMS)
        b = divider_ratio(ohms[(heading + 45) % 360], DEFAULT_PULLUP_OHMS)
        expected = divider_ratio(ohms[heading + 22.5], DEFAULT_PULLUP_OHMS)
        assert between_ratio(a, b) == pytest.approx(expected, abs=5e-4)


@pytest.mark.parametrize("gain, pullup_error", [(1.0, 1.0), (0.97, 1.05), (1.03, 0.95), (0.95, 1.0)])
def test_cardinal_calibration_infers_every_in_between_position(gain, pullup_error):
    # Supply and pull-up errors skew the ratios; the inferred table must still decode all 16.
    pullup = DEFAULT_PULLUP_OHMS * pullup_error
    true = {h: gain * divider_ratio(r, pullup) for h, r in NOMINAL_RESISTANCES}
    measured = [(h, [true[h] - 1e-4, true[h], true[h] + 1e-4]) for h in CARDINAL_HEADINGS]
    table = calibrated_table_from_cardinals(measured)
    assert fit_gain([(h, true[h]) for h in CARDINAL_HEADINGS]) == pytest.approx(gain, rel=0.01)
    assert [table.match(true[h])[0] for h, _ in NOMINAL_RESISTANCES] == [
        h for h, _ in NOMINAL_RESISTANCES]
    # Without the gain fit, a 3% high reading misplaces an in-between position.
    if gain > 1.0:
        naive = DirectionTable(
            [(h, true[h]) for h in CARDINAL_HEADINGS]
            + [(h + 22.5, between_ratio(true[h], true[(h + 45) % 360])) for h in CARDINAL_HEADINGS])
        assert any(naive.match(true[h])[0] != h for h, _ in NOMINAL_RESISTANCES)


@pytest.mark.parametrize("rotation", range(0, 360, 45))
@pytest.mark.parametrize("gain,pullup_error", [(1.0, 1.0), (0.97, 1.05), (1.03, 0.95)])
def test_cardinal_calibration_handles_rotated_housing(rotation, gain, pullup_error):
    nominal = dict(NOMINAL_RESISTANCES)
    pullup = DEFAULT_PULLUP_OHMS * pullup_error
    expected = {
        heading: gain * divider_ratio(nominal[(heading + rotation) % 360], pullup)
        for heading, _ in NOMINAL_RESISTANCES
    }
    measured = [(heading, [expected[heading]] * 3) for heading in CARDINAL_HEADINGS]
    table = calibrated_table_from_cardinals(measured)
    assert [table.match(expected[heading])[0] for heading, _ in NOMINAL_RESISTANCES] == [
        heading for heading, _ in NOMINAL_RESISTANCES
    ]


def test_cardinal_calibration_public_result_includes_electrical_offset():
    from misol_vane import calibrated_table_from_cardinals_with_rotation

    nominal = dict(NOMINAL_RESISTANCES)
    measurements = [
        (heading, [divider_ratio(nominal[(heading + 90) % 360], DEFAULT_PULLUP_OHMS)] * 3)
        for heading in CARDINAL_HEADINGS
    ]
    table, offset = calibrated_table_from_cardinals_with_rotation(measurements)
    assert offset == 90
    assert table.entries == calibrated_table_from_cardinals(measurements).entries


def test_cardinal_calibration_finishes_when_trial_rotation_has_flat_error():
    script = """
from misol_vane.vane import (
    CARDINAL_HEADINGS, between_ratio, calibrated_table_from_cardinals_with_rotation,
)
ratios = [
    0.31965688217162164, 0.45104398736837853, 0.777719380451254,
    0.9625823805287522, 0.9307181521454161, 0.8754536498658526,
    0.6360841246830912, 0.17558829963757053,
]
table, rotation = calibrated_table_from_cardinals_with_rotation(
    [(heading, [ratio] * 3) for heading, ratio in zip(CARDINAL_HEADINGS, ratios)]
)
assert rotation == 135
for index, heading in enumerate(CARDINAL_HEADINGS):
    assert table.match(ratios[index])[0] == heading
    between = between_ratio(ratios[index], ratios[(index + 1) % 8])
    assert table.match(between)[0] == heading + 22.5
"""
    subprocess.run(
        [sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
        capture_output=True, text=True, timeout=10, check=True,
    )


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_cardinal_calibration_identifies_noisy_90_degree_rotation_with_resistor_tolerance(seed):
    from misol_vane import calibrated_table_from_cardinals_with_rotation

    rng = random.Random(seed)
    nominal = dict(NOMINAL_RESISTANCES)
    resistances = {
        heading: nominal[heading] * rng.uniform(0.95, 1.05)
        for heading in CARDINAL_HEADINGS
    }
    measurements = []
    for heading in CARDINAL_HEADINGS:
        electrical_heading = (heading + 90) % 360
        ratio = divider_ratio(resistances[electrical_heading], DEFAULT_PULLUP_OHMS)
        readings = [ratio + rng.uniform(-0.001, 0.001) for _ in range(7)]
        measurements.append((heading, readings))

    table, offset = calibrated_table_from_cardinals_with_rotation(measurements)
    assert offset == 90
    assert all(table.match(median(readings))[0] == heading for heading, readings in measurements)


@pytest.mark.parametrize("rotation", [22.5 + 45 * index for index in range(8)])
def test_cardinal_calibration_rejects_intermediate_switch_positions(rotation):
    nominal = dict(NOMINAL_RESISTANCES)
    measurements = [
        (heading, [divider_ratio(nominal[(heading + rotation) % 360], DEFAULT_PULLUP_OHMS)] * 3)
        for heading in CARDINAL_HEADINGS
    ]
    with pytest.raises(CalibrationError, match="use --all-positions"):
        calibrated_table_from_cardinals(measurements)


def test_cardinal_calibration_checks_inferred_positions_and_headings():
    measured = [(h, s) for h, s in nominal_measurements() if h in CARDINAL_HEADINGS]
    with pytest.raises(ValueError, match="eight headings"):
        calibrated_table_from_cardinals(measured[:7])
    # Noise at E and SE spreads into ESE between them, and is caught there.
    noisy = [(h, [r[0] - 0.03, r[0], r[0] + 0.03] if h in (90.0, 135.0) else r) for h, r in measured]
    with pytest.raises(CalibrationError, match="ESE"):
        calibrated_table_from_cardinals(noisy)


def test_calibration_rejects_neighbours_closer_than_min_separation():
    east = divider_ratio(1_000, DEFAULT_PULLUP_OHMS)
    # ENE measured 0.006 below E: unique and ordered, but too close to trust.
    measured = [(h, [east - 0.006] * 4) if h == 67.5 else (h, s) for h, s in nominal_measurements()]
    with pytest.raises(CalibrationError) as caught:
        calibrated_table(measured)
    assert caught.value.problems == [
        "ENE (67.5) and E (90) are only 0.0060 apart (minimum 0.007)"
    ]
    assert len(calibrated_table(measured, min_separation=0.005).entries) == 16


def test_calibration_rejects_samples_that_stray_towards_a_neighbour():
    ene, east = divider_ratio(891, DEFAULT_PULLUP_OHMS), divider_ratio(1_000, DEFAULT_PULLUP_OHMS)
    gap = east - ene
    quiet = [ene] * 4
    noisy = [ene, ene, ene, ene + 0.3 * gap]   # median unchanged, one sample 30% across
    calibrated_table([(h, quiet if h == 67.5 else s) for h, s in nominal_measurements()])
    with pytest.raises(CalibrationError, match=r"ENE \(67.5\) and E \(90\): samples stray") as error:
        calibrated_table([(h, noisy if h == 67.5 else s) for h, s in nominal_measurements()])
    assert error.value.headings == {67.5}


@pytest.mark.parametrize(("sample_count", "bad_count", "accepted"), [
    (19, 1, False), (24, 9, True), (24, 10, False),
    (39, 14, True), (39, 15, False), (40, 15, True), (40, 16, False),
])
def test_calibration_bounds_transient_noise_by_sample_count(sample_count, bad_count, accepted):
    measured = [(h, [samples[0]] * sample_count) for h, samples in nominal_measurements()]
    east = dict(measured)[90.0][0]
    values = [(h, [east] * (sample_count - bad_count) + [east + 0.1] * bad_count
               if h == 90.0 else samples) for h, samples in measured]
    if accepted:
        assert calibrated_table(values).match(east)[0] == 90.0
    else:
        with pytest.raises(CalibrationError):
            calibrated_table(values)


@pytest.mark.parametrize("fault_ratio", [0.0, 1.0])
def test_calibration_never_ignores_fault_samples_as_transients(fault_ratio):
    measured = [(h, samples * 10) for h, samples in nominal_measurements()]
    values = [(h, samples[:39] + [fault_ratio] if h == 90.0 else samples) for h, samples in measured]
    with pytest.raises(CalibrationError, match="fault"):
        calibrated_table(values)


def test_calibrate_uses_40_samples_per_position_by_default(tmp_path):
    heading = 0.0
    count = 0

    def answer(prompt):
        nonlocal heading
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        return ""

    def voltage():
        nonlocal count
        count += 1
        return vane_voltage(heading)

    output = tmp_path / "vane.json"
    assert cli.main(
        ["calibrate", "--output", str(output)],
        adc_factory=lambda _: FakeADC({0: voltage}), input_fn=answer,
        sleep=lambda _: None, out=io.StringIO(), err=io.StringIO(),
    ) == 0
    assert count == 8 * 40
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["samples_per_position"] == 40
    assert metadata["noise_transient_budget_per_position"] == 15


@pytest.mark.parametrize("with_fault", [False, True])
def test_setup_can_finish_field_like_inference_with_one_transient(tmp_path, with_fault):
    readings = dict(zip(CARDINAL_HEADINGS, [0.9622, 0.9322, 0.8748, 0.6343,
                                            0.1278, 0.3186, 0.4545, 0.7723]))
    heading = 0.0
    captured = []
    verification = []
    index = 0
    selections = iter(["infer", ""])
    output = tmp_path / "vane.json"

    def answer(prompt):
        nonlocal heading, index
        if "connected" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Positions to retry" in prompt:
            assert "'infer'" in prompt
            return next(selections)
        if "Use the unmeasured model value" in prompt or "Install the calibration?" in prompt:
            return "yes"
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        index = 0
        if "Verification:" in prompt:
            verification.append(heading)
        else:
            captured.append(heading)
        return ""

    def voltage():
        nonlocal index
        index += 1
        if verification:
            return vane_voltage((heading + 270) % 360)
        if with_fault and heading == 180 and index == 1:
            return 0.0
        if heading == 180 and index <= 8:
            return 0.32 * 3.3
        if heading == 315 and index == 1:
            return 0.75 * 3.3
        return readings[heading] * 3.3

    out = io.StringIO()
    result = cli.main(
        ["setup", "--output", str(output), "--samples", "24", "--eight-positions", "--verify"],
        adc_factory=lambda _: FakeADC({0: voltage}), address_scanner=lambda _: [0x48],
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    )
    assert result == (1 if with_fault else 0)
    assert captured == list(CARDINAL_HEADINGS)
    assert "Model inference available for S (180)" in out.getvalue()
    if with_fault:
        assert "samples report a short fault" in out.getvalue()
        assert not verification
        assert not output.exists()
        return
    assert len(verification) == 8
    assert "transient" in out.getvalue().lower()
    assert "NW (315): 1 of 24 readings" in out.getvalue()
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["model_inferred_primary_headings_deg"] == [180]


def test_calibration_can_keep_a_measured_position_when_the_model_disagrees(tmp_path):
    ratios = dict(zip(CARDINAL_HEADINGS, [0.9622, 0.9322, 0.8748, 0.6343,
                                         0.1278, 0.3186, 0.4545, 0.7723]))
    heading = 0.0
    output = tmp_path / "vane.json"

    def answer(prompt):
        nonlocal heading
        if "Positions to retry" in prompt:
            assert "'keep'" in prompt
            return "keep"
        heading = next(h for h in CARDINAL_HEADINGS if f"({h:g} deg)" in prompt)
        return ""

    out = io.StringIO()
    assert cli.main(
        ["calibrate", "--output", str(output), "--samples", "3"],
        adc_factory=lambda _: FakeADC({0: lambda: ratios[heading] * 3.3}),
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    ) == 0
    assert "does not prove which value is correct" in out.getvalue()
    data = json.loads(output.read_text())
    assert data["metadata"]["model_inferred_primary_headings_deg"] == []
    assert dict(DirectionTable.from_json(json.dumps(data)).entries)[180.0] == pytest.approx(0.1278)


@pytest.mark.parametrize("fraction, ok", [(0.4, True), (0.6, False)])
def test_calibration_checks_the_lowest_position_against_the_short_threshold(fraction, ok):
    ese = divider_ratio(688, DEFAULT_PULLUP_OHMS)  # lowest ratio; short threshold is half of it
    low = ese - fraction * (ese - ese / 2)
    measured = nominal_measurements(**{"112.5": [ese, ese, ese, low]})
    if ok:
        calibrated_table(measured)
    else:
        with pytest.raises(CalibrationError, match=r"ESE \(112.5\): lowest sample .* short threshold"):
            calibrated_table(measured)


@pytest.mark.parametrize("fraction, ok", [(0.4, True), (0.6, False)])
def test_calibration_checks_the_highest_position_against_the_open_threshold(fraction, ok):
    west = divider_ratio(120_000, DEFAULT_PULLUP_OHMS)  # highest ratio; open threshold is half way to 1
    high = west + fraction * ((west + 1) / 2 - west)
    measured = nominal_measurements(**{"270": [west, west, west, high]})
    if ok:
        calibrated_table(measured)
    else:
        with pytest.raises(CalibrationError, match=r"W \(270\): highest sample .* open threshold"):
            calibrated_table(measured)


def test_cli_calibrate_refuses_to_write_a_table_that_fails_the_checks(tmp_path):
    position = {"heading": 0.0}
    # This vane reads ENE as E: the two positions collapse together.
    def volts():
        heading = 90.0 if position["heading"] == 67.5 else position["heading"]
        return vane_voltage(heading) - (0.002 if position["heading"] == 67.5 else 0.0)
    adc = FakeADC({0: volts})
    headings = iter(h for h, _ in NOMINAL_RESISTANCES)

    def turn_vane(prompt):
        if "Positions to retry" in prompt:
            return ""
        position["heading"] = next(headings)
        return ""

    output = tmp_path / "vane.json"
    out = io.StringIO()
    code = cli.main(["calibrate", "--output", str(output), "--samples", "2", "--all-positions"],
                    adc_factory=lambda args: adc, out=out, input_fn=turn_vane, sleep=lambda _: None)
    assert code == 1
    assert not output.exists()
    assert "ENE (67.5) and E (90) are only 0.0006 apart" in out.getvalue()


@pytest.mark.parametrize("voltage", [0.0, 3.3])
def test_cli_calibrate_labels_fault_readings(tmp_path, voltage):
    headings = iter(h for h, _ in NOMINAL_RESISTANCES)

    def turn_vane(prompt):
        if next(headings) != 0.0:
            raise KeyboardInterrupt
        return ""

    adc = FakeADC({0: voltage})
    output = tmp_path / "vane.json"
    out = io.StringIO()
    assert cli.main(["calibrate", "--output", str(output), "--samples", "2"],
                    adc_factory=lambda args: adc, out=out, input_fn=turn_vane,
                    sleep=lambda _: None) == 130
    assert "(unrotated nominal reference: fault)" in out.getvalue()
    assert "unrotated nominal reference: None" not in out.getvalue()
    assert not output.exists()
    assert adc.closed


def test_cli_calibrate_reports_an_open_circuit_instead_of_crashing(tmp_path):
    output = tmp_path / "vane.json"
    out = io.StringIO()
    code = cli.main(["calibrate", "--output", str(output), "--samples", "2"],
                    adc_factory=lambda args: FakeADC({0: lambda: 3.3}), out=out,
                    input_fn=lambda p: "", sleep=lambda _: None)
    assert code == 1
    assert not output.exists()
    assert "ratios must be between 0 and 1" in out.getvalue()


@pytest.mark.parametrize("argv, message", [
    (["read", "--address", "0x78"], "not a normal 7-bit I2C address"),
    (["read", "--channel", "1", "--supply-channel", "1"], "must differ"),
])
def test_cli_rejects_bad_hardware_options_without_a_traceback(capsys, argv, message):
    with pytest.raises(SystemExit) as exited:
        cli.main(argv, adc_factory=lambda args: pytest.fail("ADC opened"), out=io.StringIO())
    assert exited.value.code == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize(("value", "expected"), [("48", 0x48), ("52", 0x52), ("0x60", 0x60)])
def test_cli_accepts_detected_wide_range_i2c_addresses(value, expected):
    args = cli.build_parser().parse_args(["read", "--address", value, "--count", "1"])
    assert args.address == expected


def test_cli_address_help_distinguishes_board_and_chip(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.build_parser().parse_args(["read", "--help"])
    assert exc.value.code == 0
    help_text = " ".join(capsys.readouterr().out.split())
    assert "DFR0553 switch: 0x48 or 0x49" in help_text
    assert "ADS1115 chip: 0x48-0x4B" in help_text


def test_cli_reports_hardware_errors_in_one_line(tmp_path):
    def missing_bus(args):
        raise FileNotFoundError(2, "No such file or directory: '/dev/i2c-1'")
    out = io.StringIO()
    err = io.StringIO()
    assert cli.main(["read", "--count", "1"], adc_factory=missing_bus, out=out, err=err) == 1
    assert out.getvalue() == ""
    assert "Can't open the ADC" in err.getvalue()

    class NaNADC(FakeADC):
        def read_voltage(self, channel):
            return float("nan")
    err = io.StringIO()
    assert cli.main(["read", "--count", "1"], adc_factory=lambda a: NaNADC({}), out=io.StringIO(), err=err) == 1
    assert "Error: " in err.getvalue()


def test_cli_read_stops_quietly_when_the_output_pipe_closes(tmp_path):
    class ClosedPipe(io.StringIO):
        def write(self, text):
            raise BrokenPipeError
    table = tmp_path / "table.json"
    table.write_text(DirectionTable.from_resistances().to_json())
    err = io.StringIO()
    code = cli.main(["read", "--table", str(table), "--count", "2", "--supply-channel", "1"],
                    adc_factory=lambda a: FakeADC({0: lambda: 1.0, 1: lambda: 3.3}),
                    out=ClosedPipe(), err=err)
    assert code == 0
    assert err.getvalue() == ""


def test_cli_read_warns_when_the_supply_is_assumed(tmp_path, monkeypatch):
    table = tmp_path / "table.json"
    table.write_text(DirectionTable.from_resistances().to_json())
    monkeypatch.setenv("MISOL_VANE_CALIBRATION", str(table))
    err = io.StringIO()
    cli.main(["read", "--count", "1"], adc_factory=lambda a: FakeADC({0: 1.0}),
             out=io.StringIO(), err=err)
    assert (
        "Warning: assuming a 3.3 V supply; an error over 1.35% (±45 mV) misreads headings. "
        "An open circuit can also be missed. Jumper A1 and use --supply-channel 1.\n"
    ) in err.getvalue()


@pytest.mark.parametrize("explicit_nominal", [False, True])
def test_cli_warns_when_using_nominal_without_an_installed_table(tmp_path, monkeypatch, explicit_nominal):
    monkeypatch.setenv("MISOL_VANE_CALIBRATION", str(tmp_path / "missing.json"))
    err = io.StringIO()
    options = ["--nominal"] if explicit_nominal else []
    assert cli.main(
        ["read", "--count", "1", "--supply-channel", "1", *options],
        adc_factory=lambda _: FakeADC({0: vane_voltage(0), 1: 3.3}),
        out=io.StringIO(), err=err,
    ) == 0
    assert "using uncalibrated nominal table" in err.getvalue().lower()
    assert ("No installed calibration" in err.getvalue()) != explicit_nominal


def test_cli_rejects_nominal_with_a_table(tmp_path, capsys):
    with pytest.raises(SystemExit) as exited:
        cli.main(["read", "--nominal", "--table", str(tmp_path / "vane.json")],
                 adc_factory=lambda _: pytest.fail("ADC opened"))
    assert exited.value.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


def test_open_circuit_can_be_missed_without_supply_sensing():
    adc = FakeADC({0: 3.23, 1: 3.23})
    assumed = WindVane(adc, supply_voltage=3.3).read()
    sensed = WindVane(adc, supply_voltage=3.3, supply_channel=1).read()
    assert (assumed.compass, assumed.fault) == ("W", None)
    assert (sensed.heading_deg, sensed.fault) == (None, "open")


def test_cli_read_warns_that_pullup_is_ignored_with_a_table(tmp_path):
    path = tmp_path / "table.json"
    path.write_text(DirectionTable.from_resistances().to_json())
    base = ["read", "--count", "1", "--supply-channel", "1", "--table", str(path)]
    adc = lambda a: FakeADC({0: vane_voltage(90.0), 1: 3.3})
    for extra, warned in (([], False), (["--pullup", "10000"], True)):
        err = io.StringIO()
        assert cli.main(base + extra, adc_factory=adc, out=io.StringIO(), err=err) == 0
        assert ("--pullup is ignored with --table" in err.getvalue()) is warned


@pytest.mark.skipif(sys.platform == "win32", reason="closed-pipe semantics differ; the package targets Linux")
def test_cli_read_into_a_closed_pipe_exits_cleanly_in_a_real_process(tmp_path):
    root = Path(cli.__file__).resolve().parents[1]
    table = tmp_path / "table.json"
    table.write_text(DirectionTable.from_resistances().to_json())
    script = (
        f"import sys; sys.path.insert(0, {str(root)!r})\n"
        "from misol_vane import cli\n"
        "class A:\n"
        "    def read_voltage(self, channel): return 3.3 if channel == 1 else 1.0\n"
        f"sys.exit(cli.main(['read', '--table', {str(table)!r}, '--count', '100000', '--interval', '0',"
        " '--supply-channel', '1'], adc_factory=lambda a: A()))\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", script],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    proc.stdout.readline()
    proc.stdout.close()                 # like `| head -n 1`
    stderr = proc.stderr.read()
    assert proc.wait(timeout=30) == 0
    assert stderr == ""


def test_cli_calibrate_checks_the_output_path_before_prompting(tmp_path):
    for output in (tmp_path / "missing" / "v.json", tmp_path):
        err = io.StringIO()
        code = cli.main(["calibrate", "--output", str(output)],
                        adc_factory=lambda a: pytest.fail("ADC opened"),
                        input_fn=lambda p: pytest.fail("prompted"), out=io.StringIO(), err=err)
        assert code == 1
        assert "Can't write" in err.getvalue()
    assert list(tmp_path.iterdir()) == []


def test_cli_calibrate_checks_symlink_target_directory_before_prompting(tmp_path, monkeypatch):
    target_dir = tmp_path / "target"
    target_dir.mkdir()
    target = target_dir / "v.json"
    target.write_text("original")
    output = tmp_path / "link.json"
    realpath = cli.os.path.realpath
    temporary_file = cli.tempfile.TemporaryFile

    def resolve_output(path, *args, **kwargs):
        if path == output:
            return str(target)
        return realpath(path, *args, **kwargs)

    def deny_target_directory(*args, **kwargs):
        if kwargs.get("dir") == target_dir:
            raise PermissionError("target directory is not writable")
        return temporary_file(*args, **kwargs)

    monkeypatch.setattr(cli.os.path, "realpath", resolve_output)
    monkeypatch.setattr(cli.tempfile, "TemporaryFile", deny_target_directory)
    err = io.StringIO()
    code = cli.main(
        ["calibrate", "--output", str(output)],
        adc_factory=lambda a: pytest.fail("ADC opened"),
        input_fn=lambda p: pytest.fail("prompted"),
        out=io.StringIO(),
        err=err,
    )

    assert code == 1
    assert err.getvalue() == f"Can't write {output}: target directory is not writable\n"
    assert target.read_text() == "original"


@pytest.mark.parametrize("command", ["read", "calibrate"])
def test_cli_rejects_a_full_scale_at_or_below_the_supply(tmp_path, capsys, command):
    argv = [command, "--full-scale", "2.048"]
    if command == "calibrate":
        argv += ["--output", str(tmp_path / "v.json")]
    with pytest.raises(SystemExit) as exited:
        cli.main(argv, adc_factory=lambda a: pytest.fail("ADC opened"))
    assert exited.value.code == 2
    assert "--full-scale 2.048 must exceed --supply-voltage 3.3" in capsys.readouterr().err
    assert cli.main(["read", "--count", "1", "--full-scale", "2.048", "--supply-voltage", "1.8"],
                    adc_factory=lambda a: FakeADC({0: 1.0}), out=io.StringIO(), err=io.StringIO()) == 0


def test_cli_calibrate_handles_closed_stdin(tmp_path):
    def closed(prompt):
        raise EOFError
    err = io.StringIO()
    code = cli.main(["calibrate", "--output", str(tmp_path / "v.json")],
                    adc_factory=lambda a: FakeADC({0: lambda: 1.0}), input_fn=closed,
                    out=io.StringIO(), err=err)
    assert code == 1
    assert "Input closed" in err.getvalue()
    assert not (tmp_path / "v.json").exists()


def test_cli_read_reports_an_unusable_table_file(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"entries": [{"heading_deg": 0}]}')
    err = io.StringIO()
    code = cli.main(["read", "--table", str(bad), "--count", "1"],
                    adc_factory=lambda args: FakeADC({0: lambda: 1.0}), out=io.StringIO(), err=err)
    assert code == 2
    assert "Can't use table" in err.getvalue()


@pytest.mark.parametrize("option, value, reason", [
    ("--samples", "1", "noise checks need at least 2"),
    ("--samples", "0", "noise checks need at least 2"),
    ("--samples", "-5", "noise checks need at least 2"),
    ("--min-separation", "0", "would disable the check"),
    ("--min-separation", "-0.004", "would disable the check"),
    ("--min-separation", "nan", "would disable the check"),
    ("--min-separation", "inf", "would disable the check"),
])
def test_cli_calibrate_rejects_options_that_disable_a_check(tmp_path, capsys, option, value, reason):
    output = tmp_path / "vane.json"
    with pytest.raises(SystemExit) as exited:
        cli.main(["calibrate", "--output", str(output), option, value],
                 adc_factory=lambda args: pytest.fail("ADC opened"), input_fn=lambda p: "")
    assert exited.value.code == 2
    assert reason in capsys.readouterr().err
    assert not output.exists()


def test_cli_setup_requires_three_samples(capsys):
    with pytest.raises(SystemExit) as exited:
        cli.main(["setup", "--samples", "2"], adc_factory=lambda args: pytest.fail("ADC opened"))
    assert exited.value.code == 2
    assert "too few for guided setup; use at least 3" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [
    ["table", "--supply-voltage", "0"],
    ["table", "--supply-voltage", "-3.3"],
    ["table", "--supply-voltage", "nan"],
    ["table", "--pullup", "0"],
    ["table", "--pullup", "-10000"],
    ["table", "--pullup", "inf"],
    ["read", "--interval", "-1"],
    ["read", "--interval", "nan"],
    ["read", "--count", "-1"],
    ["read", "--supply-fault-retries", "-1"],
    ["read", "--io-fault-retries", "-1"],
    ["read", "--retries", "-1"],
    ["read", "--count", "-" + "9" * 400],
    ["read", "--offset", "nan"],
    ["read", "--offset", "inf"],
])
def test_cli_rejects_invalid_numeric_options(capsys, argv):
    with pytest.raises(SystemExit) as exited:
        cli.main(argv, adc_factory=lambda args: pytest.fail("ADC opened"), out=io.StringIO())
    assert exited.value.code == 2
    assert f"argument {argv[1]}: {argv[2]} is not" in capsys.readouterr().err


def test_cli_accepts_huge_counts_and_any_finite_offset():
    huge = "9" * 400                    # far beyond float range; must not raise OverflowError
    args = cli.build_parser().parse_args(["read", "--count", huge, "--offset", "-90"])
    assert args.count == int(huge) and args.offset == -90.0


HUGE = 10 ** 400                        # an int too large for a float


def _cal(heading=None, sample=None):
    measured = nominal_measurements()
    if heading is not None:
        measured[-1] = (heading, measured[-1][1])
    if sample is not None:
        measured[0] = (measured[0][0], [sample] + list(measured[0][1][1:]))
    return lambda: calibrated_table(measured)


@pytest.mark.parametrize("build, name", [
    (lambda: DirectionTable.from_resistances(pullup_ohms=math.nan), "pullup_ohms"),
    (lambda: DirectionTable.from_resistances(pullup_ohms=math.inf), "pullup_ohms"),
    (lambda: DirectionTable.from_resistances(pullup_ohms=0), "pullup_ohms"),
    (lambda: DirectionTable.from_resistances([(0, math.nan), (90, 1_000)]), "resistance"),
    (lambda: DirectionTable([(0, 0.2), (90, math.nan)]), "ratio"),
    (lambda: DirectionTable([(math.nan, 0.2), (90, 0.5)]), "heading_deg"),
    (lambda: DirectionTable([(math.inf, 0.2), (90, 0.5)]), "heading_deg"),
    (lambda: DirectionTable([(HUGE, 0.2), (90, 0.5)]), "heading_deg"),
    (lambda: WindVane(FakeADC({}), supply_voltage=math.nan), "supply_voltage"),
    (lambda: WindVane(FakeADC({}), supply_voltage=math.inf), "supply_voltage"),
    (lambda: WindVane(FakeADC({}), supply_voltage=-3.3), "supply_voltage"),
    (lambda: WindVane(FakeADC({}), offset_deg=math.nan), "offset_deg"),
    (lambda: WindVane(FakeADC({}), offset_deg=-math.inf), "offset_deg"),
    (lambda: WindVane(FakeADC({}), offset_deg=HUGE), "offset_deg"),
    (lambda: calibrated_table(nominal_measurements(), min_separation=HUGE), "min_separation"),
    (_cal(heading=math.nan), "heading_deg"),
    (_cal(sample=math.nan), "sample at"),
    (lambda: DirectionTable([(True, 0.2), (90, 0.5)]), "heading_deg"),
    (lambda: DirectionTable.from_resistances(pullup_ohms=True), "pullup_ohms"),
    (lambda: WindVane(FakeADC({}), supply_voltage=True), "supply_voltage"),
    (lambda: WindVane(FakeADC({}), offset_deg=False), "offset_deg"),
    (lambda: divider_ratio(math.nan, 10_000), "resistance_ohms"),
    (lambda: divider_ratio(-1.0, 10_000), "resistance_ohms"),
    (lambda: divider_ratio(True, 10_000), "resistance_ohms"),
    (lambda: divider_ratio(1_000, 0), "pullup_ohms"),
    (lambda: divider_ratio(1_000, math.inf), "pullup_ohms"),
    (lambda: divider_ratio(HUGE, 10_000), "resistance_ohms"),
])
def test_library_rejects_non_finite_values_with_value_error(build, name):
    with pytest.raises(ValueError, match=name):
        build()


def test_divider_ratio_allows_a_short():
    assert divider_ratio(0, 10_000) == 0.0
    assert divider_ratio(1_000, 10_000) == pytest.approx(1 / 11)


def test_divider_ratio_does_not_overflow_for_huge_finite_values():
    assert divider_ratio(1e308, 1e308) == 0.5
    assert divider_ratio(1e-300, 1e308) == 0.0


def test_cli_read_accepts_zero_interval():
    out = io.StringIO()
    code = cli.main(["read", "--count", "2", "--interval", "0"],
                    adc_factory=lambda args: FakeADC({0: vane_voltage(90.0)}), out=out,
                    sleep=lambda s: None)
    assert code == 0
    assert out.getvalue().count("\n") == 2


def test_calibrated_table_rejects_single_samples_and_bad_min_separation():
    single = [(h, s[:1]) for h, s in nominal_measurements()]
    with pytest.raises(ValueError, match="at least 2 are needed"):
        calibrated_table(single)
    for bad in (0.0, -0.004, math.nan, math.inf):
        with pytest.raises(ValueError, match="finite positive"):
            calibrated_table(nominal_measurements(), min_separation=bad)


@pytest.mark.parametrize("options, west_row, gap, tolerance", [
    ([], "| 270.0 deg |   W |   120,000 ohm | 0.9623 | 3.176 V |", "53.0", "1.35"),
    (["--pullup", "10000"],
     "| 270.0 deg |   W |   120,000 ohm | 0.9231 | 3.046 V |", "30.0", "2.44"),
])
def test_cli_table_prints_all_sixteen_points(options, west_row, gap, tolerance):
    out = io.StringIO()
    assert cli.main(["table", "--supply-voltage", "3.3"] + options, out=out) == 0
    text = out.getvalue()
    assert text.count(" deg |") == 16
    assert west_row in text
    assert f"Closest pair is {gap} mV apart" in text
    assert f"within {tolerance}% of --supply-voltage" in text


def test_cli_read_json_with_offset_and_closes_adc():
    adc = FakeADC({0: vane_voltage(90.0)})
    out = io.StringIO()
    code = cli.main(
        ["read", "--count", "2", "--json", "--offset", "10"],
        adc_factory=lambda args: adc,
        out=out,
        sleep=lambda s: None,
    )
    rows = [json.loads(line) for line in out.getvalue().splitlines()]
    assert code == 0
    assert [r["heading_deg"] for r in rows] == [100.0, 100.0]
    assert rows[0]["raw_heading_deg"] == 90.0
    assert adc.closed


def test_cli_read_reports_faults():
    out = io.StringIO()
    cli.main(["read", "--count", "1"], adc_factory=lambda a: FakeADC({0: 3.3}), out=out)
    assert out.getvalue().startswith("FAULT open")


@pytest.mark.parametrize("extra, warned", [([], True), (["--all-positions"], False)])
def test_cli_calibrate_warns_when_a_measured_mark_is_far_from_published(tmp_path, extra, warned):
    # E reads 10% high: inferred ENE and ESE are suspect, measured ones are not.
    position = {"heading": 0.0}
    adc = FakeADC({0: lambda: vane_voltage(position["heading"]) * (1.10 if position["heading"] == 90 else 1)})

    def turn_vane(prompt):
        if "Positions to retry" in prompt:
            return "keep"
        position["heading"] = float(prompt.split("(")[1].split(" deg")[0])
        return ""

    out = io.StringIO()
    code = cli.main(["calibrate", "--output", str(tmp_path / "v.json"), "--samples", "2"] + extra,
                    adc_factory=lambda args: adc, out=out, input_fn=turn_vane,
                    sleep=lambda _: None)
    assert code == 0
    text = out.getvalue()
    assert ("WARNING: E (90) differ" in text) is warned
    assert ("--all-positions to measure all 16" in text) is warned


@pytest.mark.parametrize("extra, prompts", [
    ([], 8), (["--eight-positions"], 8), (["--all-positions"], 16),
])
def test_cli_calibrate_then_read_with_saved_table(tmp_path, extra, prompts):
    # This vane reads 3% high everywhere; calibration should absorb that.
    position = {"heading": 0.0}
    adc = FakeADC({0: lambda: vane_voltage(position["heading"]) * 1.03, 1: 3.3})
    asked = []

    def turn_vane(prompt):
        position["heading"] = float(prompt.split("(")[1].split(" deg")[0])
        asked.append(position["heading"])
        return ""

    output = tmp_path / "vane.json"
    output.write_text("old table\n")
    cal_out = io.StringIO()
    cli.main(
        ["calibrate", "--output", str(output), "--samples", "3", "--supply-channel", "1"] + extra,
        adc_factory=lambda args: adc,
        out=cal_out,
        input_fn=turn_vane,
        sleep=lambda _: None,
    )
    assert len(asked) == prompts
    assert [p.name for p in tmp_path.iterdir()] == ["vane.json"]     # no temp file left behind
    table = DirectionTable.from_json(output.read_text())
    assert len(table.entries) == 16
    text = cal_out.getvalue()
    assert text.index("compass") < text.index("0.0 deg ratio")
    assert "gently hold the vane's pointer" in text
    assert "by hand" not in text
    rows = [line for line in text.splitlines() if line.startswith("|") and " deg |" in line]
    assert len(rows) == 16
    for row in rows:
        cells = [c.strip() for c in row.strip("|").split("|")]
        heading = float(cells[0].split()[0])
        measured = prompts == 16 or heading % 45 == 0
        assert cells[2] == ("measured" if measured else "inferred")
        percent = float(cells[5].split("(")[1].rstrip("%)"))
        assert percent == pytest.approx(3.0, abs=0.05 if measured else 0.5)
    assert "WARNING" not in text
    # The printed follow-up command reads with the new table and the same supply wiring.
    command = shlex.split(text.split("Read headings with it:\n")[1].splitlines()[0])
    assert command[:2] == ["misol-vane", "read"]
    assert command[2:] == ["--table", str(output), "--supply-channel", "1"]

    for heading, _ in NOMINAL_RESISTANCES:
        position["heading"] = heading
        out = io.StringIO()
        cli.main(
            command[1:] + ["--count", "1", "--json"],
            adc_factory=lambda args: adc,
            out=out,
        )
        assert json.loads(out.getvalue())["heading_deg"] == heading


def test_write_replacing_keeps_mode_and_leaves_no_temp_file(tmp_path):
    import os
    import stat
    from misol_vane.setup_workflow import _write_replacing

    target = tmp_path / "vane.json"
    _write_replacing(target, "one")
    if os.name != "nt":
        assert stat.S_IMODE(target.stat().st_mode) == 0o666 & ~_current_umask()
        os.chmod(target, 0o640)
    _write_replacing(target, "two")
    assert target.read_text() == "two"
    if os.name != "nt":
        assert stat.S_IMODE(target.stat().st_mode) == 0o640
    assert [p.name for p in tmp_path.iterdir()] == ["vane.json"]


def _current_umask():
    import os
    mask = os.umask(0)
    os.umask(mask)
    return mask


def test_write_replacing_follows_a_symlink(tmp_path):
    from misol_vane.setup_workflow import _write_replacing

    real = tmp_path / "real.json"
    real.write_text("old")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    _write_replacing(link, "new")
    assert link.is_symlink() and real.read_text() == "new"
