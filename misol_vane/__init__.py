"""Configurable Raspberry Pi driver for analogue wind vanes using ADS1115 ADCs.

The package version is the single source used by packaging and release automation.
"""

from .ads1115 import ADS1115, ADS1115Error, ADS1115TimeoutError
from .vane import (
    COMPASS_POINTS,
    NOMINAL_RESISTANCES,
    CalibrationError,
    DirectionTable,
    VaneAverage,
    VaneReading,
    WindVane,
    circular_mean,
    compass_point,
)

__all__ = [
    "ADS1115",
    "ADS1115Error",
    "ADS1115TimeoutError",
    "COMPASS_POINTS",
    "NOMINAL_RESISTANCES",
    "CalibrationError",
    "DirectionTable",
    "VaneAverage",
    "VaneReading",
    "WindVane",
    "circular_mean",
    "compass_point",
]

__version__ = "0.2.12"
