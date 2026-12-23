import json

import pytest

from misol_vane import integration
from misol_vane.vane import DirectionTable


class FakeADC:
    def __init__(self, args):
        self.args = args

    def read_voltage(self, channel):
        table = DirectionTable.from_resistances()
        ratio = dict(table.entries)[90.0]
        return 3.3 if channel == self.args.supply_channel else 3.3 * ratio

    def close(self):
        pass


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    monkeypatch.setenv("MISOL_VANE_CALIBRATION", str(tmp_path / "calibration.json"))
    monkeypatch.setattr(integration, "make_adc", FakeADC)


def write(tmp_path, **metadata):
    data = json.loads(DirectionTable.from_resistances().to_json())
    data["metadata"] = metadata
    (tmp_path / "calibration.json").write_text(json.dumps(data))


def test_calibration_is_nominal_when_file_is_missing():
    assert integration.calibration_is_nominal()


def test_calibration_provenance_of_a_missing_explicit_table_raises(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        integration.calibration_is_nominal(tmp_path / "missing.json")


def test_calibration_provenance_is_interpreted_by_integration_api(tmp_path):
    write(tmp_path, table_source="nominal")
    assert integration.calibration_is_nominal()

    write(tmp_path, table_source="published_rotated")
    assert not integration.calibration_is_nominal()

    write(tmp_path)
    assert not integration.calibration_is_nominal()


def test_malformed_calibration_provenance_raises(tmp_path):
    (tmp_path / "calibration.json").write_text("{")
    with pytest.raises(json.JSONDecodeError):
        integration.calibration_is_nominal()


def test_without_calibration_uses_arguments_and_nominal_table():
    vane, adc = integration.load_vane(address=0x49, channel=2)
    assert (adc.args.address, adc.args.channel) == (0x49, 2)
    assert vane.read().heading_deg == 90.0


def test_saved_settings_and_declination_are_applied(tmp_path):
    write(tmp_path, i2c_address=73, vane_channel=2, supply_sensing_channel=3, declination_deg=11.0)
    vane, adc = integration.load_vane()
    assert (adc.args.address, adc.args.channel, adc.args.supply_channel) == (73, 2, 3)
    assert vane.read().heading_deg == 101.0


def test_bad_calibration_raises(tmp_path):
    (tmp_path / "calibration.json").write_text("{")
    with pytest.raises(ValueError):
        integration.load_vane()


def test_supply_channel_must_differ():
    with pytest.raises(ValueError):
        integration.load_vane(channel=1, supply_channel=1)
