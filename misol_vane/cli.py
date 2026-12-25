"""Custom MISOL weather-vane ADS1115 Raspberry Pi integration driver.

Use ``setup`` to detect I2C, select the ADS1115, calibrate every wind direction
and install the calibration used by this driver's ``read`` command.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from pathlib import Path

from . import setup_display
from ._runtime import (
    REFERENCE_SUPPLY_MAX_VOLTS, REFERENCE_SUPPLY_MIN_VOLTS, REFERENCE_SUPPLY_VOLTS,
    _SupplyCheckedADC, prepare_read,
)
from .ads1115 import (
    ADS1115Error, ADS1115TimeoutError, scan_i2c_addresses,
)
from .cli_config import DEFAULT_IO_RETRIES, SupplyFaultError, build_parser, default_calibration_path, make_adc, make_vane, pullup_ohms
from .diagnose import collect_diagnostics, format_report
from .setup_workflow import (
    check_setup_connection,
    cmd_calibrate,
    cmd_setup,
    confirm_setup_calibration,
    confirm_setup_installation,
)
from .vane import (
    DEFAULT_PULLUP_OHMS, NOMINAL_RESISTANCES, DirectionTable, VaneReading,
    compass_point, divider_ratio,
)

READ_RETRY_DELAY_SECONDS = 0.1


def cmd_table(args: argparse.Namespace, out) -> int:
    """Show the nominal ladder and how much electrical separation it provides.

    This is a reference for checking the expected resistor values and seeing
    why a small ratio gap makes two adjacent directions harder to distinguish.
    It is not a substitute for a table measured from the user's own vane.
    """
    pullup = pullup_ohms(args)
    out.write(f"Pull-up {pullup:g} ohm, supply {args.supply_voltage:g} V\n\n")
    out.write("|   Heading | Point | Vane resistance |  Ratio | Voltage |\n")
    out.write("|----------:|:-----:|----------------:|-------:|--------:|\n")
    for heading, ohms in NOMINAL_RESISTANCES:
        ratio = divider_ratio(ohms, pullup)
        out.write(
            f"| {heading:5.1f} deg | {compass_point(heading):>3} | {ohms:>9,.0f} ohm "
            f"| {ratio:.4f} | {ratio * args.supply_voltage:.3f} V |\n"
        )
    table = DirectionTable.from_resistances(pullup_ohms=pullup)
    out.write(
        f"\nClosest pair is {table.min_separation * args.supply_voltage * 1000:.1f} mV apart; "
        f"open circuit above {table.open_threshold * args.supply_voltage:.3f} V, "
        f"short below {table.short_threshold * args.supply_voltage:.3f} V.\n"
        f"Without --supply-channel the real supply must be within "
        f"{table.supply_tolerance * 100:.2f}% of --supply-voltage.\n"
    )
    return 0


def cmd_install_defaults(args: argparse.Namespace, out, err) -> int:
    """Install the nominal table only when no calibration file already exists."""
    path = default_calibration_path()
    data = json.loads(DirectionTable.from_resistances().to_json())
    data["metadata"] = {
        "table_source": "nominal",
        "bus": args.bus,
        "i2c_address": 0x48,
        "vane_channel": 0,
        "pullup_resistor_ohms": DEFAULT_PULLUP_OHMS,
        "supply_sensing_channel": 1,
        "full_scale": 4.096,
        "supply_voltage": REFERENCE_SUPPLY_VOLTS,
    }
    created = False
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as output:
            created = True
            json.dump(data, output, indent=2)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
    except OSError as error:
        if isinstance(error, FileExistsError) and not created and os.path.lexists(path) and not path.is_dir():
            read_args = build_parser().parse_args(["read", f"--table={path}"])
            diagnostics = io.StringIO()
            valid = prepare_read(read_args, ["read"], diagnostics)
            if valid and read_args.supply_channel == read_args.channel:
                diagnostics.write("Supply channel must differ from the vane channel.\n")
                valid = False
            if valid and read_args.full_scale <= read_args.supply_voltage:
                diagnostics.write("ADC full-scale range must exceed the configured supply voltage.\n")
                valid = False
            if not valid:
                err.write(diagnostics.getvalue())
                err.write(f"Existing calibration at {path} is invalid and was not overwritten; "
                          "inspect or restore it before retrying.\n")
                return 1
            out.write(f"Existing calibration at {path} was not overwritten.\n")
            return 0
        err.write(f"Can't install default table at {path}: {error}\n")
        if created:
            err.write("The new file may be incomplete; inspect and remove it before retrying.\n")
        return 1
    out.write(
        f"Installed uncalibrated nominal table at {path}. Headings may be rotated; "
        "verify them and run misol-vane setup to calibrate.\n"
    )
    return 0


def _read_with_retries(vane, args, sleep: Callable[[float], None], err):
    """Retry supply and I/O faults using their separately configured retry limits."""
    supply_attempts = 0
    io_attempts = 0
    # A bad supply voltage points at wiring, so it fails at once unless retries are asked for.
    supply_retries = 0 if args.retries is None else args.retries
    io_retries = DEFAULT_IO_RETRIES if args.retries is None else args.retries
    if args.supply_fault_retries is not None:
        supply_retries = args.supply_fault_retries
    if args.io_fault_retries is not None:
        io_retries = args.io_fault_retries
    while True:
        try:
            if args.average is not None:
                return vane.read_average_with_counts(args.average, sleep=sleep, interval=args.sample_interval)
            return vane.read()
        except SupplyFaultError as error:
            if supply_attempts >= supply_retries:
                raise
            supply_attempts += 1
            err.write(f"Warning: {error} Retry {supply_attempts}/{supply_retries}.\n")
        except (OSError, ADS1115TimeoutError) as error:
            if io_attempts >= io_retries:
                raise
            io_attempts += 1
            err.write(f"Warning: {error} Retry {io_attempts}/{io_retries}.\n")
        sleep(READ_RETRY_DELAY_SECONDS)


def _format_reading(reading: VaneReading) -> str:
    """Format one reading consistently for the human-readable CLI output."""
    if reading.fault:
        return f"FAULT {reading.fault:5}  ratio {reading.ratio:.4f}  {reading.voltage:.3f} V"
    return (
        f"{reading.heading_deg:6.1f} deg {reading.compass:>3}  "
        f"ratio {reading.ratio:.4f}  {reading.voltage:.3f} V"
    )


def cmd_read(args, adc, out, sleep: Callable[[float], None], err) -> int:
    """Read the vane and report each result in the requested output format.

    The warning about an assumed supply is important: a wrong supply voltage
    scales every divider ratio and can move a reading across a direction
    boundary even when the vane and pull-up are otherwise correct.
    """
    vane = make_vane(args, adc, args._loaded_table)
    if args.supply_channel is None:
        tolerance = vane.table.supply_tolerance
        err.write(
            f"Warning: assuming a {args.supply_voltage:g} V supply; an error over "
            f"{tolerance * 100:.2f}% (±{tolerance * args.supply_voltage * 1000:.0f} mV) "
            "misreads headings. An open circuit can also be missed. "
            "Jumper A1 and use --supply-channel 1.\n"
        )
    index = 0
    while args.count == 0 or index < args.count:
        if args.average is not None:
            average = _read_with_retries(vane, args, sleep, err)
            point = None if average.heading_deg is None else compass_point(average.heading_deg)
            if args.json:
                out.write(json.dumps({
                    "heading_deg": average.heading_deg,
                    "compass": point,
                    "good_samples": average.good_samples,
                    "total_samples": average.total_samples,
                }) + "\n")
            elif average.heading_deg is None:
                out.write(f"NO DIRECTION  {average.good_samples}/{average.total_samples} good samples\n")
            else:
                out.write(
                    f"{average.heading_deg:6.1f} deg {compass_point(average.heading_deg):>3}  "
                    f"{average.good_samples}/{average.total_samples} good samples\n"
                )
        else:
            reading = _read_with_retries(vane, args, sleep, err)
            if args.json:
                out.write(json.dumps(reading.as_dict()) + "\n")
            else:
                out.write(_format_reading(reading) + "\n")
        out.flush()
        index += 1
        if args.count == 0 or index < args.count:
            sleep(args.interval)
    return 0


def cmd_diagnose(
    args: argparse.Namespace, argv: Sequence[str], adc_factory, address_scanner,
    sleep: Callable[[float], None], out,
) -> int:
    """Run diagnostics even when the installed calibration cannot be loaded.

    A damaged calibration is one of the things this command is meant to expose,
    so it is recorded as a problem while the remaining hardware checks continue.
    """
    notes = io.StringIO()
    problems: list[str] = []
    if not prepare_read(args, argv, notes):
        # A broken calibration file is itself something to report.
        problems.append(notes.getvalue().strip())
        notes = io.StringIO()
        args._loaded_table = None
        args._table_path = None
    ratio_to_supply = args.supply_voltage / REFERENCE_SUPPLY_VOLTS
    limits = (REFERENCE_SUPPLY_MIN_VOLTS * ratio_to_supply, REFERENCE_SUPPLY_MAX_VOLTS * ratio_to_supply)
    report = collect_diagnostics(
        args, adc_factory, address_scanner, sleep, limits,
        [line for line in notes.getvalue().splitlines() if line],
    )
    report["warnings"] = problems + report["warnings"]
    out.write(json.dumps(report, indent=2) + "\n" if args.json else format_report(report))
    return 0


def main(
    argv: Sequence[str] | None = None,
    adc_factory: Callable[[argparse.Namespace], object] = make_adc,
    out=None,
    input_fn: Callable[[str], str] = input,
    sleep: Callable[[float], None] = time.sleep,
    err=None,
    address_scanner: Callable[[int], list[int]] = scan_i2c_addresses,
) -> int:
    """Dispatch one CLI command and keep ADC cleanup in the command boundary.

    Centralising cleanup means commands that open hardware release it on both
    normal completion and errors, rather than relying on every caller to do so.
    """
    out = out or sys.stdout
    err = err or sys.stderr
    raw_argv = list(argv) if argv is not None else sys.argv[1:]
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if args.command == "table":
        return cmd_table(args, out)
    if args.command == "install-defaults":
        return cmd_install_defaults(args, out, err)
    if args.command == "read" and not prepare_read(args, raw_argv, err):
        return 2
    if args.supply_channel == args.channel:
        parser.error("--supply-channel must differ from --channel")
    if args.full_scale <= args.supply_voltage:
        parser.error(
            f"--full-scale {args.full_scale:g} must exceed --supply-voltage {args.supply_voltage:g}; "
            "otherwise the ADC clips"
        )

    if args.command == "diagnose":
        return cmd_diagnose(args, raw_argv, adc_factory, address_scanner, sleep, out)

    if args.command == "setup":
        try:
            if not cmd_setup(args, out, input_fn, address_scanner, err):
                return 1
        except KeyboardInterrupt:
            return 130
        except EOFError:
            err.write("Input closed before setup finished; nothing written.\n")
            return 1

    if args.command == "calibrate":
        # Fail now rather than after the whole 16-position procedure. Probe the
        # real target directory with an anonymous temp file, leaving the output untouched.
        try:
            if args.output.is_dir():
                raise IsADirectoryError(f"{args.output} is a directory")
            with tempfile.TemporaryFile(dir=Path(os.path.realpath(args.output)).parent):
                pass
        except OSError as error:
            err.write(f"Can't write {args.output}: {error}\n")
            return 1

    try:
        adc = adc_factory(args)
    except (ADS1115Error, OSError) as error:
        err.write(f"Can't open the ADC: {error}\n")
        if args.command == "setup":
            setup_display.error_hint(
                out, err,
                "Check the selected bus and address, I2C permissions, power and wiring.",
            )
        return 1
    try:
        checked_adc = adc
        if args.supply_channel is not None:
            checked_supply_adc = _SupplyCheckedADC(adc, args.supply_channel, args.supply_voltage)
            if args.command == "calibrate":
                checked_supply_adc.read_voltage(args.supply_channel)
            checked_adc = checked_supply_adc
        if args.command == "read":
            return cmd_read(args, checked_adc, out, sleep, err)
        if args.command == "setup":
            setup_display.heading(out, 2, "Check connection", 5 if args.verify else 4)
        if args.command == "setup" and not check_setup_connection(
            args, checked_adc, out, err, input_fn
        ):
            return 1
        if args.command == "setup":
            setup_display.status(out, "Vane connection checked")
        confirm_install = None
        if args.command == "setup":
            if args.verify:
                confirm_install = lambda table: confirm_setup_calibration(
                    args, checked_adc, table, out, input_fn, sleep,
                )
            else:
                confirm_install = lambda table: confirm_setup_installation(out, input_fn)
        result = cmd_calibrate(args, checked_adc, out, input_fn, sleep, confirm_install)
        if result == 0 and args.command == "setup":
            out.write(f"Installed calibration for the driver at {args.output}\n")
            setup_display.status(out, "Setup complete")
        return result
    except KeyboardInterrupt:
        return 130
    except RecursionError:
        raise
    except EOFError:
        err.write("Input closed before calibration finished; nothing written.\n")
        return 1
    except BrokenPipeError:
        # The reader of our output (e.g. `| head`) went away; that's a normal stop.
        # Point stdout at /dev/null so the flush at interpreter exit can't fail again.
        if out is sys.stdout:
            try:
                os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
            except (OSError, ValueError):
                pass
        return 0
    except (ADS1115Error, OSError, RuntimeError) as error:
        err.write(f"Error: {error}\n")
        return 1
    finally:
        close = getattr(adc, "close", None)
        if close is not None:
            close()


if __name__ == "__main__":
    sys.exit(main())
