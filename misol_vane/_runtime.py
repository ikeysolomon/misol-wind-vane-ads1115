"""Runtime configuration shared by the command line and the application hook."""

from __future__ import annotations

import argparse
import json
import math
from typing import Sequence

from .ads1115 import GAINS, MAX_I2C_ADDRESS, MIN_I2C_ADDRESS
from .cli_config import SupplyFaultError, default_calibration_path
from .validation import validate_channel
from .vane import DirectionTable, finite_number

REFERENCE_SUPPLY_MIN_VOLTS = 2.9
REFERENCE_SUPPLY_MAX_VOLTS = 3.6
REFERENCE_SUPPLY_VOLTS = 3.3


def _metadata_integer(value, name: str) -> int:
    """Read an integer setting without accepting bools, floats or numeric strings."""
    if type(value) is not int:
        raise ValueError(f"{name} must be an integer")
    return value


def _metadata_number(value, name: str) -> float:
    """Read a finite JSON number without accepting bools or numeric strings."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a number")
    try:
        number = float(value)
    except OverflowError as error:
        raise ValueError(f"{name} must be finite") from error
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite")
    return number


class _SupplyCheckedADC:
    """Add a voltage-range check to the ADC channel used to sense the divider supply.
    
    The wrapper lets reads fail early when the supply jumper is misplaced or the
    measured rail is outside the expected range, without changing the ADC driver.
    """
    def __init__(self, adc, supply_channel: int, expected_supply: float) -> None:
        self.adc = adc
        self.supply_channel = supply_channel
        self.minimum = expected_supply * (REFERENCE_SUPPLY_MIN_VOLTS / REFERENCE_SUPPLY_VOLTS)
        self.maximum = expected_supply * (REFERENCE_SUPPLY_MAX_VOLTS / REFERENCE_SUPPLY_VOLTS)

    def read_config_register(self) -> int:
        """Expose the register read used by diagnostics without bypassing this wrapper.

        The supply check belongs on voltage reads; register inspection is still
        needed to tell whether the ADC is responding like an ADS1115.
        """
        return self.adc.read_config_register()

    def read_voltage(self, channel: int) -> float:
        """Read a channel and validate the supply channel against its allowed range."""
        voltage = self.adc.read_voltage(channel)
        if channel == self.supply_channel:
            expected = f"{self.minimum:g}-{self.maximum:g} V"
            try:
                voltage = finite_number(voltage, f"A{channel} supply")
            except ValueError as error:
                raise SupplyFaultError(
                    f"A{channel} supply must read {expected}; check the supply jumper and voltage."
                ) from error
            if not self.minimum <= voltage <= self.maximum:
                raise SupplyFaultError(
                    f"A{channel} supply reads {voltage:.3f} V, expected {expected}; "
                    "check the supply jumper and voltage."
                )
        return voltage


def _option_supplied(argv: Sequence[str], option: str) -> bool:
    """Tell whether the user explicitly set an option, including --name=value.

    Calibration metadata supplies defaults, but an explicit command-line choice
    must win even when it happens to equal the parser's normal default.
    """
    return any(value == option or value.startswith(option + "=") for value in argv)


def prepare_read(args: argparse.Namespace, argv: Sequence[str], err) -> bool:
    """Load calibration and apply saved hardware settings unless CLI options override them.
    
    A missing table falls back to the nominal table with a warning. Invalid
    calibration or settings are reported to ``err`` and return False.
    """
    table_path = args.table
    installed = default_calibration_path()
    if table_path is None and not args.nominal and installed.is_file():
        table_path = installed
    try:
        if table_path is None:
            args._loaded_table = None
            args._table_path = None
            if not args.nominal:
                err.write(f"No installed calibration file found at {installed}.\n")
            err.write(
                "Warning: using uncalibrated nominal table; headings may be rotated. "
                "Verify headings and run misol-vane setup.\n"
            )
            return True
        data = json.loads(table_path.read_text())
        table = DirectionTable.from_json(json.dumps(data))
        metadata = data.get("metadata", {}) if isinstance(data, dict) else {}
        if not isinstance(metadata, dict):
            raise ValueError("metadata must be an object")
    except (OSError, ValueError, KeyError, TypeError) as error:
        err.write(
            f"Can't use table {table_path}: {error!r}\n"
            "Check that it is valid JSON created by `misol-vane setup` or "
            "`misol-vane calibrate`, then retry.\n"
        )
        return False

    settings = (
        ("bus", "bus", _metadata_integer),
        ("address", "i2c_address", _metadata_integer),
        ("channel", "vane_channel", _metadata_integer),
        ("supply_channel", "supply_sensing_channel", _metadata_integer),
        ("full_scale", "full_scale", _metadata_number),
        ("supply_voltage", "supply_voltage", _metadata_number),
    )
    for attribute, key, convert in settings:
        if key not in metadata or _option_supplied(argv, "--" + attribute.replace("_", "-")):
            continue
        try:
            value = metadata[key]
            if attribute == "supply_channel" and value is None:
                setattr(args, attribute, None)
            else:
                setattr(args, attribute, convert(value, key))
        except (TypeError, ValueError) as error:
            err.write(f"Can't use table {table_path}: invalid {key}: {error}\n")
            return False
    if args.bus < 0:
        err.write(f"Can't use table {table_path}: bus must be 0 or greater\n")
        return False
    if not MIN_I2C_ADDRESS <= args.address <= MAX_I2C_ADDRESS:
        err.write(
            f"Can't use table {table_path}: i2c_address is outside "
            f"0x{MIN_I2C_ADDRESS:02x}-0x{MAX_I2C_ADDRESS:02x}\n"
        )
        return False
    try:
        validate_channel(args.channel, "vane_channel")
        if args.supply_channel is not None:
            validate_channel(args.supply_channel, "supply_sensing_channel")
    except ValueError as error:
        err.write(f"Can't use table {table_path}: {error}\n")
        return False
    if args.full_scale not in GAINS:
        err.write(f"Can't use table {table_path}: full_scale is not supported\n")
        return False
    if not math.isfinite(args.supply_voltage) or args.supply_voltage <= 0:
        err.write(f"Can't use table {table_path}: supply_voltage must be finite and positive\n")
        return False
    if "declination_deg" in metadata and not _option_supplied(argv, "--offset"):
        try:
            declination = _metadata_number(metadata["declination_deg"], "declination_deg")
        except ValueError as error:
            err.write(f"Can't use table {table_path}: invalid declination_deg: {error}\n")
            return False
        args.offset = declination
        err.write(
            f"Applying the saved magnetic declination {declination:+.1f} deg, so headings are relative "
            "to true north. Pass --offset to use a different value.\n"
        )
    args._loaded_table = table
    args._table_path = table_path
    if table_path == installed:
        err.write(f"Using installed calibration {table_path}\n")
    if metadata.get("table_source") == "nominal":
        err.write(
            "Warning: this table is uncalibrated; headings may be rotated. "
            "Verify headings and run misol-vane setup.\n"
        )
        if args.supply_channel is not None:
            err.write(f"Supply sensing uses A{args.supply_channel}; ensure its supply jumper is fitted.\n")
    if args.pullup is not None:
        err.write("Warning: --pullup is ignored with --table; the table already reflects the fitted resistor.\n")
    return True
