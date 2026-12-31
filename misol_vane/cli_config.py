"""Argument parsing and shared hardware configuration for the command line."""

from __future__ import annotations

import argparse
import math
import os
from pathlib import Path
from typing import Callable, Optional

from . import __version__
from .ads1115 import ADS1115, ADS1115Error, GAINS, MAX_I2C_ADDRESS, MIN_I2C_ADDRESS
from .vane import (
    DEFAULT_CALIBRATION_SAMPLES,
    DEFAULT_MIN_SEPARATION,
    DEFAULT_PULLUP_OHMS,
    MIN_CALIBRATION_SAMPLES,
    DirectionTable,
    WindVane,
)

CLI_DESCRIPTION = """Custom MISOL weather-vane ADS1115 Raspberry Pi integration driver.

Use ``setup`` to detect I2C, select the ADS1115, calibrate every wind direction
and install the calibration used by this driver's ``read`` command.
"""

DEFAULT_IO_RETRIES = 3
PULLUP_CHOICES_OHMS = (2_200.0, 4_700.0, 10_000.0, 22_000.0)


class SupplyFaultError(ADS1115Error):
    """A measured divider supply is outside the configured safety limits."""


def parse_address(value: str) -> int:
    """Parse a normal 7-bit I2C address, including i2cdetect-style hex."""
    text = value.strip().lower()
    # i2cdetect displays two-hex-digit addresses without a 0x prefix.
    base = 16 if len(text) == 2 and not text.startswith("0x") else 0
    try:
        address = int(text, base)
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"{value} is not a 7-bit I2C address") from error
    if not MIN_I2C_ADDRESS <= address <= MAX_I2C_ADDRESS:
        raise argparse.ArgumentTypeError(
            f"{value} is not a normal 7-bit I2C address "
            f"(0x{MIN_I2C_ADDRESS:02x}-0x{MAX_I2C_ADDRESS:02x})"
        )
    return address


def _calibration_samples(value: str) -> int:
    """Parse a calibration sample count and enforce the minimum capture size."""
    count = int(value)
    if count < MIN_CALIBRATION_SAMPLES:
        raise argparse.ArgumentTypeError(
            f"{count} is too few; use at least {MIN_CALIBRATION_SAMPLES} readings "
            f"per position ({DEFAULT_CALIBRATION_SAMPLES} recommended)")
    return count


def _declination_value(value: str) -> float:
    """Parse an explicit magnetic declination; accepted skip values mean zero."""
    if value.strip().lower() in ("none", "skip", "off"):
        return 0.0
    try:
        number = float(value)
    except ValueError:
        number = math.nan
    if not math.isfinite(number) or abs(number) > 180.0:
        raise argparse.ArgumentTypeError(
            f"{value} is not a declination; give degrees east of true north between -180 and 180, "
            "or 'none'"
        )
    return number


def _positive_ratio(value: str) -> float:
    """Parse a finite positive ratio used by calibration options."""
    number = float(value)
    if not (math.isfinite(number) and number > 0):
        raise argparse.ArgumentTypeError(
            f"{value} would disable the check; give a finite ratio greater than 0 "
            f"(default {DEFAULT_MIN_SEPARATION:g})")
    return number


def _finite(convert: Callable[[str], float], minimum: float, inclusive: bool, what: str):
    def parse(value: str):
        number = convert(value)
        # Python ints never overflow, but math.isfinite() converts to float and can.
        finite = isinstance(number, int) or math.isfinite(number)
        ok = number >= minimum if inclusive else number > minimum
        if not (finite and ok):
            raise argparse.ArgumentTypeError(f"{value} is not {what}")
        return number
    return parse


_finite_float = _finite(float, -math.inf, False, "a finite number")

_positive_float = _finite(float, 0, False, "a finite number greater than 0")
_non_negative_float = _finite(float, 0, True, "a finite number of seconds, 0 or more")
_non_negative_int = _finite(int, 0, True, "0 (forever) or a positive whole number")
_positive_int = _finite(int, 0, False, "a positive whole number")


def default_calibration_path() -> Path:
    """Return the configured calibration path or the platform's default location."""
    configured = os.environ.get("MISOL_VANE_CALIBRATION")
    if configured:
        return Path(configured).expanduser()
    config_home = os.environ.get("XDG_CONFIG_HOME")
    root = Path(config_home).expanduser() if config_home else Path.home() / ".config"
    return root / "misol-vane" / "calibration.json"


def build_parser() -> argparse.ArgumentParser:
    """Define CLI options and defaults shared by normal commands and setup."""
    parser = argparse.ArgumentParser(
        prog="misol-vane", description=CLI_DESCRIPTION, allow_abbrev=False
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    hw = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    hw.add_argument("--bus", type=int, default=1, help="I2C bus number (default 1)")
    hw.add_argument(
        "--address",
        type=parse_address,
        default=0x48,
        help=f"7-bit I2C address (0x{MIN_I2C_ADDRESS:02x}-0x{MAX_I2C_ADDRESS:02x}; default 0x48); "
             "DFR0553 switch: 0x48 or 0x49; ADS1115 chip: 0x48-0x4B; "
             "other addresses require a register-compatible device",
    )
    hw.add_argument("--channel", type=int, default=0, choices=range(4), help="vane input (default A0)")
    hw.add_argument("--full-scale", type=float, default=4.096, choices=sorted(GAINS),
                    help="ADC range in volts; must exceed --supply-voltage (default 4.096 for the Pi's 3.3 V)")
    hw.add_argument("--supply-channel", type=int, choices=range(4),
                    help="input tied to the divider supply, measured on every read")

    divider = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    divider.add_argument("--supply-voltage", type=_positive_float, default=3.3,
                         help="divider supply when --supply-channel isn't used (default 3.3)")
    divider.add_argument("--pullup", type=_positive_float,
                         help=f"pull-up resistor in ohms (default {DEFAULT_PULLUP_OHMS:g})")

    read = sub.add_parser(
        "read", parents=[hw, divider], help="print vane readings", allow_abbrev=False
    )
    read.add_argument("--offset", type=_finite_float, default=0.0,
                      help="replace the saved declination with this heading correction")
    read.add_argument("--mount-offset", type=_finite_float, default=0.0,
                      help="additional degrees added to the saved declination or --offset")
    table_options = read.add_mutually_exclusive_group()
    table_options.add_argument("--table", type=Path, help="calibration JSON from 'misol-vane calibrate'")
    table_options.add_argument("--nominal", action="store_true",
                               help="ignore the installed calibration and use the nominal table")
    read.add_argument("--interval", type=_non_negative_float, default=1.0,
                      help="seconds between readings")
    read.add_argument("--count", type=_non_negative_int, default=0,
                      help="number of readings (0 = forever)")
    read.add_argument("--json", action="store_true", help="print one JSON object per reading")
    read.add_argument("--average", type=_positive_int, metavar="SAMPLES",
                      help="output a circular average of this many readings per result")
    read.add_argument("--sample-interval", type=_non_negative_float, default=0.1,
                      help="seconds between samples when averaging (default 0.1)")
    read.add_argument("--retries",
                      type=_finite(int, 0, True, "a non-negative whole number"), metavar="N",
                      help="retry each supply and I2C fault up to N times per result "
                           f"(default {DEFAULT_IO_RETRIES} for I2C faults, 0 for supply faults)")
    read.add_argument("--supply-fault-retries",
                      type=_finite(int, 0, True, "a non-negative whole number"), metavar="N",
                      help="override --retries for supply voltage faults")
    read.add_argument("--io-fault-retries",
                      type=_finite(int, 0, True, "a non-negative whole number"), metavar="N",
                      help="override --retries for I2C errors or conversion timeouts")

    diagnose = sub.add_parser(
        "diagnose", parents=[hw, divider], allow_abbrev=False,
        help="print a hardware and calibration report to include in bug reports",
    )
    diagnose_table = diagnose.add_mutually_exclusive_group()
    diagnose_table.add_argument("--table", type=Path,
                                help="calibration JSON to report on (default: the installed one)")
    diagnose_table.add_argument("--nominal", action="store_true",
                                help="ignore the installed calibration and use the nominal table")
    diagnose.add_argument("--samples", type=_positive_int, default=20,
                          help="readings taken from each channel (default 20)")
    diagnose.add_argument("--interval", type=_non_negative_float, default=0.05,
                          help="seconds between readings (default 0.05)")
    diagnose.add_argument("--json", action="store_true", help="print the report as JSON")

    sub.add_parser(
        "table",
        parents=[divider],
        help="print expected voltages for the nominal table",
        allow_abbrev=False,
    )

    defaults = sub.add_parser(
        "install-defaults",
        help="install an uncalibrated reference table without opening the ADC",
        allow_abbrev=False,
    )
    defaults.add_argument("--bus", type=_non_negative_int, default=1, help="I2C bus number (default 1)")

    cal = sub.add_parser(
        "calibrate",
        parents=[hw, divider],
        help="record a table for your vane",
        allow_abbrev=False,
    )
    cal.add_argument("--output", type=Path, required=True, help="where to write the JSON table")
    cal.add_argument("--samples", type=_calibration_samples, default=DEFAULT_CALIBRATION_SAMPLES,
                     help=f"readings per position; at least {MIN_CALIBRATION_SAMPLES} "
                          f"(default {DEFAULT_CALIBRATION_SAMPLES})")
    cal.add_argument("--min-separation", type=_positive_ratio, default=DEFAULT_MIN_SEPARATION,
                     help=f"smallest ratio gap allowed between neighbouring positions "
                          f"(default {DEFAULT_MIN_SEPARATION:g})")

    setup = sub.add_parser(
        "setup", parents=[divider],
        help="detect the ADS1115, calibrate it, and install the driver calibration",
        allow_abbrev=False,
    )
    setup.add_argument("--bus", type=int, default=1, help="I2C bus number (default 1)")
    setup.add_argument("--channel", type=int, default=0, choices=range(4),
                       help="vane input (default A0)")
    setup.add_argument("--full-scale", type=float, default=4.096, choices=sorted(GAINS),
                       help="ADC range in volts; must exceed --supply-voltage (default 4.096)")
    setup.add_argument("--supply-channel", type=int, choices=range(4),
                       help="input tied to the divider supply, measured on every read")
    setup.add_argument("--output", type=Path, default=default_calibration_path(),
                       help=f"installed calibration file (default {default_calibration_path()})")
    setup.add_argument("--samples", type=_calibration_samples, default=DEFAULT_CALIBRATION_SAMPLES,
                       help=f"readings per position; at least {MIN_CALIBRATION_SAMPLES} "
                            f"(default {DEFAULT_CALIBRATION_SAMPLES})")
    setup.add_argument("--min-separation", type=_positive_ratio, default=DEFAULT_MIN_SEPARATION,
                       help=f"smallest allowed ratio gap, used only when building a table from "
                            f"the 8 marks (default {DEFAULT_MIN_SEPARATION:g})")
    setup.add_argument("--verify", action="store_true",
                       help="revisit measured directions for live verification before installation")
    setup.add_argument("--fresh", action="store_true",
                       help="ignore samples kept from earlier setup attempts and start over")
    setup.add_argument("--declination", type=_declination_value, default=None, metavar="DEGREES",
                       help="magnetic declination in degrees east of true north, or 'none' to skip; "
                            "by default setup offers the value for this Pi's time zone")

    return parser


def make_adc(args: argparse.Namespace) -> ADS1115:
    """Create an ADC from parsed hardware options."""
    return ADS1115(bus=args.bus, address=args.address, full_scale=args.full_scale)


def pullup_ohms(args: argparse.Namespace) -> float:
    """Return the pull-up used by the electrical model, in ohms.

    None means the user did not choose a value, which matters because the
    pull-up option is not applicable once a measured calibration table is loaded.
    """
    # --pullup defaults to None so cmd_read can tell whether it was given.
    return DEFAULT_PULLUP_OHMS if args.pullup is None else args.pullup


def make_vane(args: argparse.Namespace, adc, table: Optional[DirectionTable] = None) -> WindVane:
    """Build the reader from one parsed set of hardware and calibration choices.

    Keeping this construction in one place prevents the CLI and guided setup
    from quietly using different channel, supply or offset settings.
    """
    return WindVane(
        adc,
        channel=args.channel,
        supply_voltage=args.supply_voltage,
        supply_channel=args.supply_channel,
        table=table or DirectionTable.from_resistances(pullup_ohms=pullup_ohms(args)),
        offset_deg=getattr(args, "offset", 0.0) + getattr(args, "mount_offset", 0.0),
    )
