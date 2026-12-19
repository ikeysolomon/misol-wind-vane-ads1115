"""Read a MISOL MS-WH-SP-WD wind vane through a DFRobot Gravity ADS1115."""

from .ads1115 import ADS1115, ADS1115Error
from .vane import (
    COMPASS_POINTS,
    NOMINAL_RESISTANCES,
    CalibrationError,
    DirectionTable,
    VaneAverage,
    VaneReading,
    WindVane,
    calibrated_table,
    calibrated_table_from_cardinals,
    calibrated_table_from_cardinals_with_rotation,
    circular_mean,
    compass_point,
)

__all__ = [
    "ADS1115",
    "ADS1115Error",
    "COMPASS_POINTS",
    "NOMINAL_RESISTANCES",
    "CalibrationError",
    "DirectionTable",
    "VaneAverage",
    "VaneReading",
    "WindVane",
    "calibrated_table",
    "calibrated_table_from_cardinals",
    "calibrated_table_from_cardinals_with_rotation",
    "circular_mean",
    "compass_point",
]

__version__ = "0.1.0"
