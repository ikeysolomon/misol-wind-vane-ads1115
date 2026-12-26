"""Strict validation of hardware settings loaded from calibration metadata."""

import io
import json
from argparse import Namespace

import pytest

from misol_vane._runtime import prepare_read
from misol_vane.vane import DirectionTable


def _run(tmp_path, monkeypatch, metadata, argv=()):
    table_path = tmp_path / "calibration.json"
    data = json.loads(DirectionTable.from_resistances().to_json())
    data["metadata"] = metadata
    table_path.write_text(json.dumps(data))
    monkeypatch.setattr("misol_vane._runtime.default_calibration_path", lambda: table_path)
    args = Namespace(
        table=table_path,
        nominal=False,
        bus=1,
        address=0x48,
        channel=0,
        supply_channel=None,
        full_scale=6.144,
        supply_voltage=3.3,
        offset=0.0,
        pullup=None,
    )
    if "--bus=2" in argv:
        args.bus = 2
    error = io.StringIO()
    ok = prepare_read(args, argv, error)
    return ok, args, error.getvalue()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("bus", 1.5),
        ("bus", True),
        ("bus", "1"),
        ("bus", -1),
        ("i2c_address", 72.5),
        ("i2c_address", True),
        ("i2c_address", 0x02),
        ("i2c_address", 0x78),
        ("i2c_address", 0x80),
        ("vane_channel", 1.5),
        ("vane_channel", True),
        ("vane_channel", "1"),
        ("vane_channel", 4),
        ("supply_sensing_channel", 1.5),
        ("supply_sensing_channel", True),
        ("supply_sensing_channel", 4),
        ("full_scale", True),
        ("full_scale", "6.144"),
        ("full_scale", 2.0),
        ("full_scale", 10**400),
        ("supply_voltage", True),
        ("supply_voltage", "3.3"),
        ("supply_voltage", 0),
        ("supply_voltage", float("nan")),
        ("declination_deg", True),
        ("declination_deg", "10"),
        ("declination_deg", float("inf")),
    ],
)
def test_invalid_saved_hardware_metadata_is_rejected(tmp_path, monkeypatch, key, value):
    ok, _, error = _run(tmp_path, monkeypatch, {key: value})

    assert not ok
    assert key in error
    assert error.endswith("\n")
    assert "\\n" not in error


def test_saved_supply_channel_can_be_explicitly_disabled(tmp_path, monkeypatch):
    ok, args, _ = _run(tmp_path, monkeypatch, {"supply_sensing_channel": None})

    assert ok
    assert args.supply_channel is None


def test_valid_saved_hardware_metadata_is_applied(tmp_path, monkeypatch):
    metadata = {
        "bus": 3,
        "i2c_address": 0x49,
        "vane_channel": 2,
        "supply_sensing_channel": 1,
        "full_scale": 4.096,
        "supply_voltage": 5.0,
        "declination_deg": 11.5,
    }
    ok, args, _ = _run(tmp_path, monkeypatch, metadata)

    assert ok
    assert (args.bus, args.address, args.channel, args.supply_channel) == (3, 0x49, 2, 1)
    assert (args.full_scale, args.supply_voltage, args.offset) == (4.096, 5.0, 11.5)


def test_explicit_cli_setting_overrides_invalid_saved_metadata(tmp_path, monkeypatch):
    ok, args, _ = _run(tmp_path, monkeypatch, {"bus": 1.5}, argv=("--bus=2",))

    assert ok
    assert args.bus == 2
