import io
import json

import pytest

from misol_vane import __version__, cli
from misol_vane.vane import DirectionTable, divider_ratio


class FakeADC:
    def __init__(self, voltages, config_word=0x8583):
        self.voltages = voltages
        self.config_word = config_word
        self.closed = False

    def read_config_register(self):
        return self.config_word

    def read_voltage(self, channel):
        value = self.voltages[channel]
        return value() if callable(value) else value

    def close(self):
        self.closed = True


def run(argv, adc, monkeypatch, tmp_path, scanner=lambda _: [0x48]):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.delenv("MISOL_VANE_CALIBRATION", raising=False)
    out, err = io.StringIO(), io.StringIO()
    factory = adc if callable(adc) and not isinstance(adc, FakeADC) else (lambda _: adc)
    code = cli.main(
        ["diagnose", "--samples", "4", *argv], adc_factory=factory, address_scanner=scanner,
        sleep=lambda _: None, out=out, err=err,
    )
    return code, out.getvalue(), err.getvalue()


def north_ratio_voltage(supply=3.3):
    return supply * divider_ratio(33_000, 4_700)


def install_calibration(tmp_path, **metadata):
    path = tmp_path / "config" / "misol-vane" / "calibration.json"
    path.parent.mkdir(parents=True)
    data = json.loads(DirectionTable.from_resistances().to_json())
    data["metadata"] = {"bus": 1, "i2c_address": 0x48, "vane_channel": 0,
                        "supply_sensing_channel": 1, "full_scale": 4.096,
                        "supply_voltage": 3.3, **metadata}
    path.write_text(json.dumps(data))
    return path


def test_diagnose_reports_hardware_supply_range_counts_and_calibration_provenance(monkeypatch, tmp_path):
    supply = iter([3.28, 3.30, 3.32, 3.31])
    adc = FakeADC({0: north_ratio_voltage(), 1: lambda: next(supply), 2: 0.0, 3: 0.0})
    install_calibration(
        tmp_path, positions_measured=8, positions_inferred=8, live_verification="not_performed",
        calibration_date="2026-12-21T00:00:00+00:00",
    )
    code, out, _ = run([], adc, monkeypatch, tmp_path)
    assert code == 0
    assert f"misol-vane {__version__}" in out
    assert "I2C bus 1: detected 0x48; selected 0x48" in out
    assert "config register 0x8583 (sanity check OK)" in out
    assert "minimum 3.280 V, maximum 3.320 V" in out
    assert "counts" in out
    assert "decodes as 0 deg N" in out
    assert "positions_inferred: 8" in out
    assert "live_verification: not_performed" in out
    assert "No warnings." in out
    assert adc.closed


def test_diagnose_json_includes_raw_counts(monkeypatch, tmp_path):
    adc = FakeADC({0: 1.024, 1: 3.3, 2: 0.0, 3: 0.0})
    code, out, _ = run(["--json", "--supply-channel", "1"], adc, monkeypatch, tmp_path)
    report = json.loads(out)
    assert code == 0
    assert report["channels"]["A0"]["readings"]["mean_counts"] == 8192
    assert report["supply"]["readings"]["max_volts"] == 3.3
    assert report["i2c"]["detected_addresses"] == ["0x48"]


def test_diagnose_warns_without_stopping_for_hardware_problems(monkeypatch, tmp_path):
    def open_adc(_):
        raise OSError("no such device")

    code, out, _ = run([], open_adc, monkeypatch, tmp_path, scanner=lambda _: [])
    assert code == 0
    assert "No I2C devices answered" in out
    assert "Could not open the ADC: no such device" in out


def test_diagnose_flags_supply_out_of_range_and_faults(monkeypatch, tmp_path):
    adc = FakeADC({0: 3.28, 1: 2.5, 2: 0.0, 3: 0.0}, config_word=0x0000)
    install_calibration(tmp_path)
    code, out, _ = run([], adc, monkeypatch, tmp_path, scanner=lambda _: [0x49])
    assert code == 0
    assert "Supply ranged 2.500-2.500 V; expected 2.9-3.6 V." in out
    assert "Selected address 0x48 did not answer" in out
    assert "config register 0x0000 (sanity check FAILED)" in out


def test_diagnose_reports_a_channel_that_errors(monkeypatch, tmp_path):
    def clipped():
        raise RuntimeError("channel 0 is at full scale")

    adc = FakeADC({0: clipped, 1: 3.3, 2: 0.0, 3: 0.0})
    code, out, _ = run(["--supply-channel", "1"], adc, monkeypatch, tmp_path)
    assert code == 0
    assert "A0 (vane): channel 0 is at full scale" in out


def test_diagnose_reports_an_invalid_calibration_instead_of_failing(monkeypatch, tmp_path):
    path = tmp_path / "config" / "misol-vane" / "calibration.json"
    path.parent.mkdir(parents=True)
    path.write_text("{not json")
    adc = FakeADC({0: north_ratio_voltage(), 1: 3.3, 2: 0.0, 3: 0.0})
    code, out, _ = run([], adc, monkeypatch, tmp_path)
    assert code == 0
    assert "Can't use table" in out
    assert "nominal (uncalibrated)" in out


@pytest.mark.parametrize("option", ["--samples", "--interval"])
def test_diagnose_rejects_bad_sampling_options(option):
    with pytest.raises(SystemExit) as exited:
        cli.main(["diagnose", option, "-1"], adc_factory=lambda _: pytest.fail("ADC opened"))
    assert exited.value.code == 2
