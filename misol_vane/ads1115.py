"""ADS1115 ADC driver; the DFRobot Gravity DFR0553 is the reference breakout.

The register map follows DFRobot's Raspberry Pi driver; see
``docs/hardware.md#why-the-python-driver-is-not-imported-directly`` for the
pinned commit and the differences.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Protocol

from .validation import validate_channel

ADDRESS_0x48 = 0x48
ADDRESS_0x49 = 0x49

REG_CONVERSION = 0x00
REG_CONFIG = 0x01
RESET_CONFIG = 0x8583
CONFIG_SANITY_MASK = 0x011F
CONFIG_SANITY_VALUE = RESET_CONFIG & CONFIG_SANITY_MASK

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
MIN_I2C_ADDRESS = 0x03
MAX_I2C_ADDRESS = 0x77


class I2CBus(Protocol):
    """The small SMBus surface used here, also implemented by test doubles."""

    def write_quick(self, address: int) -> None: ...

    def read_byte(self, address: int) -> int: ...

    def write_i2c_block_data(self, address: int, register: int, data: list) -> None: ...

    def read_i2c_block_data(self, address: int, register: int, length: int) -> list: ...


class ADS1115Error(RuntimeError):
    """The ADC reader is unavailable, times out or detects a clipped input."""


class ADS1115TimeoutError(ADS1115Error):
    """Conversion readiness was not observed before the polling deadline."""


def open_bus(bus_number: int) -> I2CBus:
    """Open an SMBus using smbus2 or the Raspberry Pi OS smbus package."""
    try:
        from smbus2 import SMBus
    except ImportError:
        try:
            from smbus import SMBus  # type: ignore[no-redef]
        except ImportError as exc:
            raise ADS1115Error(
                "I2C support is unavailable; install smbus2 (pip install smbus2) "
                "or python3-smbus"
            ) from exc
    return SMBus(bus_number)


def scan_i2c_addresses(bus_number: int) -> list[int]:
    """Probe the normal 7-bit address range and return addresses that answer."""
    bus = open_bus(bus_number)
    found = []
    try:
        for address in range(MIN_I2C_ADDRESS, MAX_I2C_ADDRESS + 1):
            try:
                # Match i2cdetect: read probes avoid disturbing EEPROM-like
                # devices in the reserved ranges.
                if 0x30 <= address <= 0x37 or 0x50 <= address <= 0x5F:
                    bus.read_byte(address)
                else:
                    bus.write_quick(address)
            except OSError:
                continue
            found.append(address)
    finally:
        close = getattr(bus, "close", None)
        if close is not None:
            close()
    return found


def config_sanity_matches(config: int) -> bool:
    """Sanity-check the config fields this driver normally leaves unchanged."""
    return config & CONFIG_SANITY_MASK == CONFIG_SANITY_VALUE


def code_to_signed(msb: int, lsb: int) -> int:
    """Decode two ADS1115 conversion bytes as a signed 16-bit value."""
    value = (msb << 8) | lsb
    return value - 0x10000 if value & 0x8000 else value


class ADS1115:
    """Single-ended reader for an ADS1115 or register-compatible device.

    The ADS1115 chip uses 0x48-0x4B (the DFR0553 switch selects 0x48 or 0x49).
    Other 7-bit addresses are accepted for register-compatible devices;
    accepting an address does not verify the device's identity or compatibility.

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
        """Configure a single-shot reader.
        
        An integer ``bus`` is opened and owned by this instance; an injected bus
        object remains caller-owned. ``sleep`` and ``monotonic`` are injectable so
        conversion timing can be tested without real delays.
        """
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
        if (
            not isinstance(address, int)
            or isinstance(address, bool)
            or not MIN_I2C_ADDRESS <= address <= MAX_I2C_ADDRESS
        ):
            raise ValueError(
                f"address must be a 7-bit I2C address "
                f"(0x{MIN_I2C_ADDRESS:02x}-0x{MAX_I2C_ADDRESS:02x})"
            )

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
        """Build the single-shot config register value for an input channel."""
        validate_channel(channel)
        return (
            OS_SINGLE
            | MUX_SINGLE[channel]
            | GAINS[self.full_scale]
            | MODE_SINGLE_SHOT
            | DATA_RATES[self.data_rate]
            | COMP_QUEUE_DISABLE
        )

    def read_config_register(self) -> int:
        """Read the config register without writing config or conversion data.

        SMBus still sends the register-pointer byte as part of the read.
        """
        data = self._require_bus().read_i2c_block_data(self.address, REG_CONFIG, 2)
        return (data[0] << 8) | data[1]

    def read_raw(self, channel: int) -> int:
        """Read one signed conversion, waiting for the chip rather than guessing its timing.

        The initial wait covers one conversion period; the OS-ready bit then
        confirms completion. Returning before that bit is set can expose the
        previous conversion and silently report the wrong vane direction.
        """
        bus = self._require_bus()
        config = self.config_word(channel)
        bus.write_i2c_block_data(self.address, REG_CONFIG, [config >> 8, config & 0xFF])

        # A conversion takes 1/DR. The OS bit reads 1 again once it has finished.
        deadline = self._monotonic() + self.timeout
        self._sleep(1.0 / self.data_rate)
        while True:
            status = bus.read_i2c_block_data(self.address, REG_CONFIG, 2)
            if self._monotonic() >= deadline:
                raise ADS1115TimeoutError(
                    f"ADS1115 at 0x{self.address:02x} was not observed ready before the timeout; "
                    "check the I2C connection or increase the timeout"
                )
            if status[0] & 0x80:
                break
            self._sleep(0.001)

        data = bus.read_i2c_block_data(self.address, REG_CONVERSION, 2)
        return code_to_signed(data[0], data[1])

    def read_voltage(self, channel: int) -> float:
        """Convert one ADC result to volts and reject a saturated reading.

        A full-scale code is not a trustworthy voltage measurement. Treating it
        as a real value could make a clipped input look like a valid vane
        resistance, so callers get an explicit hardware error instead.
        """
        code = self.read_raw(channel)
        if code >= 32767 or code <= -32768:
            # A clipped code would be decoded as a real, wrong voltage.
            raise ADS1115Error(
                f"channel {channel} is at full scale ({self.full_scale:g} V); "
                "the input is clipped; use a larger full_scale or lower the input voltage"
            )
        return code * self.full_scale / 32768.0

    def close(self) -> None:
        """Close an owned bus and mark this reader closed; injected buses remain open."""
        if self._bus is not None and self._owns_bus:
            close = getattr(self._bus, "close", None)
            if close is not None:
                close()
        self._bus = None

    def __enter__(self) -> "ADS1115":
        """Return this reader for use as a context manager."""
        return self

    def __exit__(self, *exc: object) -> None:
        """Close the reader when leaving the context, including after an exception."""
        self.close()

    def _require_bus(self) -> I2CBus:
        """Return the active bus or raise if this reader has been closed."""
        if self._bus is None:
            raise ADS1115Error("ADS1115 is closed")
        return self._bus
