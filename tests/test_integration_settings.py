"""Settings that applications can pass to load_vane()."""

import json

import pytest

from misol_vane import integration
from misol_vane.vane import DirectionTable


class FakeADC:
    def __init__(self, args):
        self.args = args

    def read_voltage(self, channel):
        return 1.0

    def close(self):
        pass


@pytest.fixture(autouse=True)
def fake_hardware(monkeypatch, tmp_path):
    monkeypatch.setenv("MISOL_VANE_CALIBRATION", str(tmp_path / "calibration.json"))
    monkeypatch.setattr(integration, "make_adc", FakeADC)


SETTINGS = {"bus": 3, "full_scale": 6.144, "supply_voltage": 5.0}


def test_settings_are_used_without_a_calibration_file():
    vane, adc = integration.load_vane(**SETTINGS, pullup=4700.0)
    assert {name: getattr(adc.args, name) for name in SETTINGS} == SETTINGS
    assert vane.table.entries == DirectionTable.from_resistances(pullup_ohms=4700.0).entries


def test_saved_settings_and_table_take_precedence():
    saved = DirectionTable.from_resistances()
    data = json.loads(saved.to_json())
    data["metadata"] = {"bus": 1, "full_scale": 4.096, "supply_voltage": 3.3}
    integration.default_calibration_path().write_text(json.dumps(data))

    vane, adc = integration.load_vane(**SETTINGS, pullup=4700.0)
    assert {name: getattr(adc.args, name) for name in SETTINGS} == data["metadata"]
    assert vane.table.entries == DirectionTable.from_json(saved.to_json()).entries


@pytest.mark.parametrize("settings", [
    {"supply_voltage": -1.0}, {"supply_voltage": float("nan")}, {"pullup": -1.0},
])
def test_bad_settings_raise_value_error(settings):
    with pytest.raises(ValueError):
        integration.load_vane(**settings)
