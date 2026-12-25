"""One-command hardware and calibration report for reproducing and reporting problems."""

from __future__ import annotations

import argparse
import json
import platform
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import __version__
from .ads1115 import ADS1115Error, config_sanity_matches
from .cli_config import pullup_ohms
from .vane import DEFAULT_MIN_SEPARATION, DirectionTable, compass_point

ADC_COUNTS_AT_FULL_SCALE = 32768.0

# Calibration metadata worth quoting in a bug report, in reading order.
PROVENANCE_KEYS = (
    "table_source",
    "calibration_date",
    "positions_measured",
    "positions_inferred",
    "nominal_electrical_offset_deg",
    "samples_per_position",
    "live_verification",
    "pullup_resistor_ohms",
    "supply_sensing_channel",
    "declination_deg",
    "declination_source",
)


def _sample_channels(
    adc, samples: int, interval: float, sleep: Callable[[float], None],
) -> tuple[dict[int, list[float]], dict[int, str]]:
    """Sample each ADC channel, stopping only the channel that encounters an error."""
    volts: dict[int, list[float]] = {channel: [] for channel in range(4)}
    errors: dict[int, str] = {}
    for index in range(samples):
        for channel in range(4):
            if channel in errors:
                continue
            try:
                volts[channel].append(adc.read_voltage(channel))
            except (OSError, RuntimeError) as error:
                errors[channel] = str(error)
        if interval > 0 and index + 1 < samples:
            sleep(interval)
    return volts, errors


def _summary(values: list[float], full_scale: float) -> dict | None:
    """Summarise usable voltage samples, or return None when there are none.

    Keeping empty channels explicit lets the report distinguish an unmeasured
    input from one that consistently reads zero.
    """
    if not values:
        return None
    mean = sum(values) / len(values)

    def counts(volts: float) -> int:
        """Convert a voltage to approximate ADS1115 counts for diagnostic context.

        The count estimate helps compare a reading with the converter's resolution;
        it is not used for vane decoding.
        """
        return round(volts * ADC_COUNTS_AT_FULL_SCALE / full_scale)

    return {
        "samples": len(values),
        "min_volts": round(min(values), 5),
        "max_volts": round(max(values), 5),
        "mean_volts": round(mean, 5),
        "min_counts": counts(min(values)),
        "max_counts": counts(max(values)),
        "mean_counts": counts(mean),
    }


def _calibration_section(table: DirectionTable, table_path: Path | None, warnings: list[str]) -> dict:
    """Summarise the active table and include provenance when its file is readable."""
    section: dict = {
        "path": None if table_path is None else str(table_path),
        "source": "nominal (uncalibrated)" if table_path is None else "calibration file",
        "positions_in_table": len(table.entries),
        "min_separation": round(table.min_separation, 5),
        "open_threshold": round(table.open_threshold, 5),
        "short_threshold": round(table.short_threshold, 5),
        "provenance": {},
    }
    if table_path is not None:
        try:
            data = json.loads(table_path.read_text())
            metadata = data.get("metadata", {}) if isinstance(data, dict) else {}
            section["provenance"] = {
                key: metadata[key] for key in PROVENANCE_KEYS if key in metadata
            }
        except (OSError, ValueError, AttributeError):
            warnings.append(f"Could not read calibration metadata from {table_path}.")
    if table.min_separation < DEFAULT_MIN_SEPARATION:
        warnings.append(
            f"Closest calibrated pair is only {table.min_separation:.4f} apart in ratio "
            f"(usual minimum {DEFAULT_MIN_SEPARATION:g})."
        )
    return section


def collect_diagnostics(
    args: argparse.Namespace,
    adc_factory: Callable[[argparse.Namespace], Any],
    address_scanner: Callable[[int], list[int]],
    sleep: Callable[[float], None],
    supply_limits: tuple[float, float],
    notes: list[str],
) -> dict:
    """Gather a report without stopping at the first problem.

    Diagnostics should still show the rest of the hardware state when one
    channel or the saved calibration is faulty; collecting independent checks
    gives the user enough context to fix the setup in one visit.
    """
    warnings: list[str] = []
    report: dict = {
        "software_version": __version__,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "notes": notes,
    }

    addresses: list[int] | None = None
    try:
        addresses = address_scanner(args.bus)
    except (ADS1115Error, OSError) as error:
        warnings.append(f"Could not scan I2C bus {args.bus}: {error}")
    report["i2c"] = {
        "bus": args.bus,
        "detected_addresses": None if addresses is None else [f"0x{a:02x}" for a in addresses],
        "selected_address": f"0x{args.address:02x}",
    }
    if addresses is not None and not addresses:
        warnings.append("No I2C devices answered; check power, wiring and that I2C is enabled.")
    elif addresses is not None and args.address not in addresses:
        warnings.append(f"Selected address 0x{args.address:02x} did not answer on bus {args.bus}.")

    table = getattr(args, "_loaded_table", None) or DirectionTable.from_resistances(
        pullup_ohms=pullup_ohms(args)
    )
    report["calibration"] = _calibration_section(
        table, getattr(args, "_table_path", None), warnings
    )

    adc_section: dict = {"full_scale_volts": args.full_scale, "config_register": None}
    report["adc"] = adc_section
    report["channels"] = {}
    report["supply"] = {}
    report["vane"] = None
    report["warnings"] = warnings

    try:
        adc = adc_factory(args)
    except (ADS1115Error, OSError, ValueError) as error:
        warnings.append(f"Could not open the ADC: {error}")
        return report

    try:
        try:
            config = adc.read_config_register()
            adc_section["config_register"] = f"0x{config:04x}"
            adc_section["config_sanity_check"] = config_sanity_matches(config)
            if not config_sanity_matches(config):
                warnings.append(
                    f"ADC config register 0x{config:04x} fails the ADS1115 sanity check; "
                    "another process may have changed it, or the device is not register-compatible."
                )
        except (ADS1115Error, OSError) as error:
            warnings.append(f"Could not read the ADC config register: {error}")

        volts, errors = _sample_channels(adc, args.samples, args.interval, sleep)
    finally:
        close = getattr(adc, "close", None)
        if close is not None:
            close()

    channels = report["channels"]
    for channel in range(4):
        role = "vane" if channel == args.channel else (
            "supply" if channel == args.supply_channel else "unused"
        )
        channels[f"A{channel}"] = {
            "role": role,
            "readings": _summary(volts[channel], args.full_scale),
            "error": errors.get(channel),
        }
        if channel in errors and role != "unused":
            warnings.append(f"A{channel} ({role}): {errors[channel]}")

    supply_mean = args.supply_voltage
    supply = report["supply"]
    if args.supply_channel is None:
        supply.update({"source": "assumed", "volts": args.supply_voltage})
        warnings.append(
            "Supply voltage is assumed, not measured; use --supply-channel with the A1 jumper."
        )
    else:
        supply_summary = _summary(volts[args.supply_channel], args.full_scale)
        supply.update({"source": f"A{args.supply_channel}", "readings": supply_summary})
        if supply_summary is not None:
            supply_mean = supply_summary["mean_volts"]
            low, high = supply_limits
            if supply_summary["min_volts"] < low or supply_summary["max_volts"] > high:
                warnings.append(
                    f"Supply ranged {supply_summary['min_volts']:.3f}-"
                    f"{supply_summary['max_volts']:.3f} V; expected {low:g}-{high:g} V."
                )

    vane_summary = _summary(volts[args.channel], args.full_scale)
    if vane_summary is not None and supply_mean > 0.1:
        ratio = vane_summary["mean_volts"] / supply_mean
        heading, fault = table.match(ratio)
        spread = (vane_summary["max_volts"] - vane_summary["min_volts"]) / supply_mean
        report["vane"] = {
            "mean_ratio": round(ratio, 5),
            "ratio_spread": round(spread, 5),
            "raw_heading_deg": heading,
            "compass": None if heading is None else compass_point(heading),
            "fault": fault,
        }
        if fault:
            warnings.append(f"Vane input reports {'an' if fault == 'open' else 'a'} {fault} fault (ratio {ratio:.4f}); check the wiring.")
    return report


def format_report(report: dict) -> str:
    """Render the structured diagnostic report as a human-readable text summary."""
    lines = [
        "misol-vane diagnostics",
        f"Software: misol-vane {report['software_version']}",
        f"Python: {report['python_version']} on {report['platform']}",
    ]
    i2c = report["i2c"]
    found = i2c["detected_addresses"]
    lines.append(
        f"I2C bus {i2c['bus']}: detected "
        f"{'scan failed' if found is None else (', '.join(found) or 'none')}; "
        f"selected {i2c['selected_address']}"
    )
    adc = report["adc"]
    sanity = adc.get("config_sanity_check")
    lines.append(
        f"ADC: config register {adc['config_register'] or 'unavailable'}"
        f"{'' if sanity is None else (' (sanity check OK)' if sanity else ' (sanity check FAILED)')}, "
        f"full scale {adc['full_scale_volts']:g} V"
    )
    for name, channel in report["channels"].items():
        readings = channel["readings"]
        if readings is None:
            detail = f"no readings ({channel['error']})" if channel["error"] else "no readings"
        else:
            detail = (
                f"{readings['min_volts']:.4f} to {readings['max_volts']:.4f} V "
                f"(mean {readings['mean_volts']:.4f}); counts {readings['min_counts']} to "
                f"{readings['max_counts']} (mean {readings['mean_counts']})"
            )
        lines.append(f"  {name} {channel['role']:<6} {detail}")
    supply = report["supply"]
    if supply:
        if supply["source"] == "assumed":
            lines.append(f"Supply: assumed {supply['volts']:g} V")
        elif supply.get("readings"):
            r = supply["readings"]
            lines.append(
                f"Supply: measured on {supply['source']}, minimum {r['min_volts']:.3f} V, "
                f"maximum {r['max_volts']:.3f} V"
            )
        else:
            lines.append(f"Supply: {supply['source']} produced no readings")
    vane = report["vane"]
    if vane:
        decoded = f"fault {vane['fault']}" if vane["fault"] else (
            f"{vane['raw_heading_deg']:g} deg {vane['compass']}"
        )
        lines.append(
            f"Vane: mean ratio {vane['mean_ratio']:.4f}, spread {vane['ratio_spread']:.4f}; "
            f"decodes as {decoded} (before any --offset)"
        )
    calibration = report["calibration"]
    lines.append(f"Calibration: {calibration['source']}"
                 + (f" at {calibration['path']}" if calibration["path"] else ""))
    lines.append(
        f"  {calibration['positions_in_table']} positions; closest pair "
        f"{calibration['min_separation']:.4f} apart; short below "
        f"{calibration['short_threshold']:.4f}, open above {calibration['open_threshold']:.4f}"
    )
    for key, value in calibration["provenance"].items():
        lines.append(f"  {key}: {value}")
    for note in report["notes"]:
        lines.append(f"Note: {note.removeprefix('Warning: ')}")
    if report["warnings"]:
        lines.append("Warnings:")
        lines.extend(f"  - {warning}" for warning in report["warnings"])
    else:
        lines.append("No warnings.")
    return "\n".join(lines) + "\n"
