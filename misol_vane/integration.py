"""Hook for applications that read the vane in-process (for example indi-allsky).

It adds no behaviour of its own: the vane is configured exactly as
``misol-vane read`` configures it, by calling the same functions.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

from .ads1115 import ADS1115
from ._runtime import _SupplyCheckedADC, prepare_read
from .cli_config import build_parser, default_calibration_path, make_adc, make_vane
from .vane import WindVane

__all__ = ["calibration_is_nominal", "default_calibration_path", "load_vane"]


def calibration_is_nominal(table_path: Path | None = None) -> bool:
    """Return whether the installed calibration uses the nominal reference table.

    A missing calibration file means the built-in nominal table is in use.
    Existing files without nominal provenance are treated as calibrated or
    externally supplied, matching the calibration format's provenance rules.
    Raises ValueError for a ``table_path`` that does not exist, or a file that
    is not valid JSON.
    """
    path = default_calibration_path() if table_path is None else Path(table_path)
    if not path.is_file():
        if table_path is None:
            return True
        raise ValueError(f"calibration file {path} does not exist")

    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return False
    metadata = data.get("metadata", {})
    if not isinstance(metadata, dict):
        return False
    return metadata.get("table_source") == "nominal"


def load_vane(
    *,
    address: int = 0x48,
    channel: int = 0,
    supply_channel: int | None = None,
    table_path: Path | None = None,
    bus: int | None = None,
    full_scale: float | None = None,
    supply_voltage: float | None = None,
    pullup: float | None = None,
) -> tuple[WindVane, ADS1115]:
    """Return ``(vane, adc)`` ready for ``vane.read()``; call ``adc.close()`` when done.

    The arguments are defaults. Settings saved in the calibration file replace
    them, as they do for ``misol-vane read``. ``None`` keeps the command's
    default. ``pullup`` (ohms) only affects the built-in nominal table: a
    calibration file already reflects the fitted resistor. Raises ValueError for an unusable
    calibration or settings, and OSError or ADS1115Error if the bus can't open.
    """
    argv = ["read"]
    args = build_parser().parse_args(argv)
    args.address = address
    args.channel = channel
    args.supply_channel = supply_channel
    args.table = table_path
    for name, value in (
        ("bus", bus), ("full_scale", full_scale),
        ("supply_voltage", supply_voltage), ("pullup", pullup),
    ):
        if value is not None:
            setattr(args, name, value)
    messages = io.StringIO()
    if not prepare_read(args, argv, messages):
        raise ValueError(messages.getvalue().strip())
    if args.supply_channel == args.channel:
        raise ValueError("supply channel must differ from the vane channel")
    if args.full_scale <= args.supply_voltage:
        raise ValueError("full_scale must exceed supply_voltage")

    adc = make_adc(args)
    reader: ADS1115 | _SupplyCheckedADC = adc
    if args.supply_channel is not None:
        reader = _SupplyCheckedADC(adc, args.supply_channel, args.supply_voltage)
    try:
        return make_vane(args, reader, args._loaded_table), adc
    except Exception:
        adc.close()
        raise
