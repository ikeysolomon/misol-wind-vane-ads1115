"""ADS1115 driver for the DFRobot Gravity I2C ADS1115 (DFR0553).

The register map and constants follow DFRobot's Raspberry Pi driver in
``vendor/DFRobot_ADS1115/python/raspberrypi/DFRobot_ADS1115.py``. Differences
from that driver:

- the I2C bus is opened by the instance, not at import time, and can be injected;
- state is per instance instead of module globals, so two boards (0x48 and 0x49)
  can be used together;
- conversions use single-shot mode and poll the OS bit instead of sleeping 100 ms;
- negative codes use the correct two's complement (65536, not 65535);
- voltages are returned in volts as floats instead of truncated millivolts.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Protocol

ADDRESS_0x48 = 0x48
ADDRESS_0x49 = 0x49

REG_CONVERSION = 0x00
REG_CONFIG = 0x01

OS_SINGLE = 0x8000
MUX_SINGLE = (0x4000, 0x5000, 0x6000, 0x7000)
MODE_SINGLE_SHOT = 0x0100
COMP_QUEUE_DISABLE = 0x0003

# Full-scale range in volts -> PGA bits.
GAINS = {
    6.144: 0x0000,
    4.096: 0x0200,
    2.048: 0x0400,
    1.024: 0x0600,
    0.512: 0x0800,
    0.256: 0x0A00,
}

# Samples per second -> DR bits.
DATA_RATES = {
    8: 0x0000,
    16: 0x0020,
    32: 0x0040,
    64: 0x0060,
    128: 0x0080,
    250: 0x00A0,
    475: 0x00C0,
    860: 0x00E0,
}

# Allowance beyond one conversion period for sleep overshoot and status-register reads.
TIMEOUT_MARGIN = 0.005


class I2CBus(Protocol):
    def write_i2c_block_data(self, address: int, register: int, data: list) -> None: ...

    def read_i2c_block_data(self, address: int, register: int, length: int) -> list: ...


class ADS1115Error(RuntimeError):
    pass


def open_bus(bus_number: int) -> I2CBus:
    try:
        from smbus2 import SMBus
    except ImportError:
        try:
            from smbus import SMBus  # type: ignore[no-redef]
        except ImportError as exc:
            raise ADS1115Error(
                "I2C support is unavailable; install smbus2 (`pip install smbus2`) "
                "or python3-smbus"
            ) from exc
    return SMBus(bus_number)


def code_to_signed(msb: int, lsb: int) -> int:
    value = (msb << 8) | lsb
    return value - 0x10000 if value & 0x8000 else value


def _validate_channel(channel: int, name: str = "channel") -> int:
    if isinstance(channel, bool) or not isinstance(channel, int) or channel not in range(4):
        raise ValueError(f"{name} must be an ADS1115 input number from 0 to 3")
    return channel


class ADS1115:
    """Single-ended reader for one ADS1115.

    ``full_scale`` must exceed the highest voltage expected on any input. Whatever
    range is chosen, no input may exceed the board supply by more than 0.3 V.
    """

    def __init__(
        self,
        bus: int | I2CBus = 1,
        address: int = ADDRESS_0x48,
        full_scale: float = 4.096,
        data_rate: int = 128,
        timeout: float = 0.5,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        if (isinstance(full_scale, bool) or not isinstance(full_scale, (int, float))
                or full_scale not in GAINS):
            raise ValueError(
                f"full_scale must be one of {sorted(GAINS)}; choose an ADC range that "
                "exceeds the highest expected input voltage"
            )
        if isinstance(data_rate, bool) or not isinstance(data_rate, int) or data_rate not in DATA_RATES:
            raise ValueError(
                f"data_rate must be one of {sorted(DATA_RATES)}; choose a supported "
                "ADS1115 sample rate"
            )
        if (isinstance(address, bool) or not isinstance(address, int)
                or address not in (0x48, 0x49, 0x4A, 0x4B)):
            raise ValueError("address must be 0x48-0x4B; set it to match the ADDR pins")

        if isinstance(bus, bool) or (
            isinstance(bus, int) and bus < 0
        ) or (
            not isinstance(bus, int)
            and not all(callable(getattr(bus, method, None)) for method in (
                "write_i2c_block_data", "read_i2c_block_data"
            ))
        ):
            raise ValueError("bus must be a non-negative bus number or an I2C bus object")

        try:
            finite = (isinstance(timeout, (int, float)) and not isinstance(timeout, bool)
                      and 0 < float(timeout) < float("inf"))
        except OverflowError:
            finite = False
        if not finite:
            raise ValueError("timeout must be a finite positive number of seconds")
        min_timeout = 1.0 / data_rate + TIMEOUT_MARGIN
        if timeout < min_timeout:
            raise ValueError(
                f"timeout must be at least {min_timeout:g} s at {data_rate} SPS: one "
                f"conversion period ({1.0 / data_rate:g} s) plus a {TIMEOUT_MARGIN:g} s "
                "margin; increase timeout to this value or choose a higher data rate"
            )

        self._owns_bus = isinstance(bus, int)
        self._bus: I2CBus | None = open_bus(bus) if isinstance(bus, int) else bus
        self.address = address
        self.full_scale = full_scale
        self.data_rate = data_rate
        self.timeout = float(timeout)
        self._sleep = sleep
        self._monotonic = monotonic

    def config_word(self, channel: int) -> int:
        _validate_channel(channel)
        return (
            OS_SINGLE
            | MUX_SINGLE[channel]
            | GAINS[self.full_scale]
            | MODE_SINGLE_SHOT
            | DATA_RATES[self.data_rate]
            | COMP_QUEUE_DISABLE
        )

    def read_raw(self, channel: int) -> int:
        """Read a conversion with a timeout that includes the initial conversion wait."""
        bus = self._require_bus()
        config = self.config_word(channel)
        bus.write_i2c_block_data(self.address, REG_CONFIG, [config >> 8, config & 0xFF])

        # A conversion takes 1/DR. The OS bit reads 1 again once it has finished.
        deadline = self._monotonic() + self.timeout
        self._sleep(1.0 / self.data_rate)
        while True:
            status = bus.read_i2c_block_data(self.address, REG_CONFIG, 2)
            if self._monotonic() >= deadline:
                raise ADS1115Error(f"ADS1115 at 0x{self.address:02x} did not finish a conversion")
            if status[0] & 0x80:
                break
            self._sleep(0.001)

        data = bus.read_i2c_block_data(self.address, REG_CONVERSION, 2)
        return code_to_signed(data[0], data[1])

    def read_voltage(self, channel: int) -> float:
        """Return the input voltage; raises ADS1115Error if the input is at or beyond full scale."""
        code = self.read_raw(channel)
        if code >= 32767 or code <= -32768:
            # A clipped code would be decoded as a real, wrong voltage.
            raise ADS1115Error(
                f"channel {channel} is at full scale ({self.full_scale:g} V); "
                "the input is clipped; use a larger full_scale or lower the input voltage"
            )
        return code * self.full_scale / 32768.0

    def close(self) -> None:
        if self._bus is not None and self._owns_bus:
            close = getattr(self._bus, "close", None)
            if close is not None:
                close()
        self._bus = None

    def __enter__(self) -> "ADS1115":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _require_bus(self) -> I2CBus:
        if self._bus is None:
            raise ADS1115Error("ADS1115 is closed")
        return self._bus
