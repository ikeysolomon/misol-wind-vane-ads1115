import pytest

from misol_vane import ads1115
from misol_vane.ads1115 import TIMEOUT_MARGIN, ADS1115, ADS1115Error, ADS1115TimeoutError, code_to_signed


class FakeBus:
    """Simulates the ADS1115 config and conversion registers."""

    def __init__(self, code=0, busy_polls=0):
        self.code = code
        self.busy_polls = busy_polls
        self.writes = []
        self.config_reads = 0
        self.closed = False

    def write_i2c_block_data(self, address, register, data):
        self.writes.append((address, register, list(data)))

    def read_i2c_block_data(self, address, register, length):
        if register == 0x01:
            self.config_reads += 1
            busy = self.config_reads <= self.busy_polls
            return [0x03 if busy else 0x83, 0x83]
        value = self.code & 0xFFFF
        return [value >> 8, value & 0xFF]

    def close(self):
        self.closed = True


def make_adc(bus, **kwargs):
    clock = {"now": 0.0}

    def sleep(seconds):
        clock["now"] += seconds

    return ADS1115(bus=bus, sleep=sleep, monotonic=lambda: clock["now"], **kwargs)


def test_scan_i2c_addresses_reports_only_responding_devices(monkeypatch):
    class ScanBus:
        def __init__(self):
            self.closed = False
            self.reads = []

        def write_quick(self, address):
            if address not in (0x40,):
                raise OSError("no device")

        def read_byte(self, address):
            self.reads.append(address)
            if address not in (0x52,):
                raise OSError("no device")
            return 0

        def close(self):
            self.closed = True

    bus = ScanBus()
    monkeypatch.setattr(ads1115, "open_bus", lambda number: bus)
    assert ads1115.scan_i2c_addresses(1) == [0x40, 0x52]
    assert 0x52 in bus.reads
    assert bus.closed


@pytest.mark.parametrize(
    "channel, full_scale, rate, expected",
    [
        # OS | MUX AIN0 | PGA 4.096 | single-shot | 128 SPS | comparator off
        (0, 4.096, 128, 0xC383),
        (3, 6.144, 860, 0xF1E3),
        (1, 0.256, 8, 0xDB03),
    ],
)
def test_config_word_matches_datasheet_bit_layout(channel, full_scale, rate, expected):
    adc = make_adc(FakeBus(), full_scale=full_scale, data_rate=rate)
    assert adc.config_word(channel) == expected


def test_read_writes_config_then_returns_voltage():
    bus = FakeBus(code=26400)
    adc = make_adc(bus, address=0x49)

    volts = adc.read_voltage(2)

    assert bus.writes == [(0x49, 0x01, [0xE3, 0x83])]
    assert volts == pytest.approx(26400 * 4.096 / 32768)


def test_read_config_register_does_not_write():
    bus = FakeBus()
    adc = make_adc(bus)
    assert adc.read_config_register() == 0x8383
    assert bus.writes == []


@pytest.mark.parametrize("config", [0x8583, 0x8383, 0xC383, 0xD383])
def test_config_sanity_accepts_reset_and_driver_written_values(config):
    assert ads1115.config_sanity_matches(config)


def test_config_sanity_rejects_wrong_stable_fields():
    assert not ads1115.config_sanity_matches(0x1234)


def test_nonstandard_i2c_address_is_supported():
    bus = FakeBus(code=1000)
    adc = make_adc(bus, address=0x52)
    adc.read_voltage(0)
    assert bus.writes[0][0] == 0x52


def test_negative_codes_use_twos_complement():
    assert code_to_signed(0xFF, 0xFF) == -1
    assert code_to_signed(0x80, 0x00) == -32768
    assert code_to_signed(0x7F, 0xFF) == 32767
    assert make_adc(FakeBus(code=-1)).read_raw(0) == -1


def test_full_scale_code_is_reported_as_clipped():
    adc = make_adc(FakeBus(code=32767))
    assert adc.read_raw(0) == 32767
    with pytest.raises(ADS1115Error, match="channel 0 is at full scale"):
        adc.read_voltage(0)
    assert make_adc(FakeBus(code=32766)).read_voltage(0) == pytest.approx(32766 * 4.096 / 32768)


def test_negative_full_scale_code_is_reported_as_clipped():
    with pytest.raises(ADS1115Error, match="at full scale"):
        make_adc(FakeBus(code=-32768)).read_voltage(0)


def test_waits_for_conversion_to_finish():
    bus = FakeBus(code=100, busy_polls=3)
    assert make_adc(bus).read_raw(0) == 100
    assert bus.config_reads == 4


def test_times_out_when_conversion_never_finishes():
    adc = make_adc(FakeBus(busy_polls=10**9), timeout=0.05)
    with pytest.raises(ADS1115TimeoutError, match="not observed ready"):
        adc.read_raw(0)


def test_ready_conversion_is_accepted_even_if_the_status_read_finishes_after_deadline():
    # Simulate the host being descheduled while the I2C status read is in progress.
    clock = {"now": 0.0}

    class DelayedReadyBus(FakeBus):
        def read_i2c_block_data(self, address, register, length):
            if register == ads1115.REG_CONFIG:
                clock["now"] = 1 / 128 + TIMEOUT_MARGIN + 0.001
            return super().read_i2c_block_data(address, register, length)

    bus = DelayedReadyBus(code=100)
    adc = ADS1115(
        bus=bus,
        sleep=lambda seconds: None,
        monotonic=lambda: clock["now"],
        timeout=1 / 128 + TIMEOUT_MARGIN,
    )

    assert adc.read_raw(0) == 100


@pytest.mark.parametrize(
    "observation_time, busy, succeeds",
    [(0.249, False, True), (0.25, False, True), (0.251, False, True),
     (0.25, True, False)],
)
def test_conversion_deadline_is_checked_after_status_read(observation_time, busy, succeeds):
    clock = {"now": 0.0}

    class TimedBus(FakeBus):
        def __init__(self):
            super().__init__(code=100, busy_polls=int(busy))
            self.conversion_reads = 0
            self.status_read_started = None

        def read_i2c_block_data(self, address, register, length):
            if register == ads1115.REG_CONFIG:
                self.status_read_started = clock["now"]
                clock["now"] = observation_time
            else:
                self.conversion_reads += 1
            return super().read_i2c_block_data(address, register, length)

    def sleep(seconds):
        clock["now"] += seconds

    bus = TimedBus()
    adc = ADS1115(bus=bus, data_rate=8, timeout=0.25,
                  sleep=sleep, monotonic=lambda: clock["now"])

    if succeeds:
        assert adc.read_raw(0) == 100
        assert bus.conversion_reads == 1
    else:
        with pytest.raises(ADS1115TimeoutError, match="not observed ready"):
            adc.read_raw(0)
        assert bus.conversion_reads == 0
    assert bus.status_read_started == 0.125
    assert bus.config_reads == 1


@pytest.mark.parametrize(
    "data_rate, timeout",
    [(128, 0.001), (128, 1 / 128), (8, 0.125), (8, 0.1251), (860, 1 / 860 + 0.004)],
)
def test_rejects_timeout_without_margin_over_conversion_period(data_rate, timeout):
    with pytest.raises(ValueError, match="conversion period"):
        make_adc(FakeBus(), data_rate=data_rate, timeout=timeout)

    make_adc(FakeBus(), data_rate=data_rate, timeout=1 / data_rate + TIMEOUT_MARGIN)


@pytest.mark.parametrize("data_rate", [8, 128, 860])
def test_timeout_includes_initial_conversion_wait(data_rate):
    elapsed = 0.0

    def sleep(seconds):
        nonlocal elapsed
        elapsed += seconds

    adc = ADS1115(
        bus=FakeBus(busy_polls=10**9),
        data_rate=data_rate,
        sleep=sleep,
        monotonic=lambda: elapsed,
    )

    with pytest.raises(ADS1115TimeoutError, match="not observed ready"):
        adc.read_raw(0)

    assert 0.5 <= elapsed < 0.501


@pytest.mark.parametrize(
    "kwargs",
    [{"full_scale": 5.0}, {"data_rate": 100}, {"address": 0x78},
     {"timeout": 0}, {"timeout": True}, {"timeout": 10**400}, {"timeout": "0.5"}, {"timeout": None}, {"timeout": -1}, {"timeout": float("nan")}, {"timeout": float("inf")}],
)
def test_rejects_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        make_adc(FakeBus(), **kwargs)


@pytest.mark.parametrize("field, value", [
    ("full_scale", []), ("full_scale", True), ("full_scale", "4.096"),
    ("data_rate", 128.0), ("data_rate", True), ("data_rate", []),
    ("address", 72.0), ("address", True), ("address", []),
])
def test_rejects_invalid_configuration_types_before_opening_bus(monkeypatch, field, value):
    monkeypatch.setattr("misol_vane.ads1115.open_bus", lambda number: pytest.fail("bus opened"))
    with pytest.raises(ValueError, match=field):
        ADS1115(bus=1, **{field: value})


@pytest.mark.parametrize("bus", [True, False, -1, 1.0, None, object()])
def test_rejects_invalid_bus_before_opening(bus, monkeypatch):
    monkeypatch.setattr("misol_vane.ads1115.open_bus", lambda number: pytest.fail("bus opened"))
    with pytest.raises(ValueError, match="bus"):
        ADS1115(bus=bus)


@pytest.mark.parametrize("channel", [-1, 4, True, False, 1.0, "1", [], None])
def test_rejects_invalid_channel_before_writing(channel):
    bus = FakeBus()
    adc = make_adc(bus)
    with pytest.raises(ValueError, match="channel"):
        adc.config_word(channel)
    with pytest.raises(ValueError, match="channel"):
        adc.read_raw(channel)
    assert bus.writes == []


def test_close_leaves_injected_bus_open_and_blocks_reads():
    bus = FakeBus()
    adc = make_adc(bus)
    adc.close()
    assert not bus.closed
    with pytest.raises(ADS1115Error, match="closed"):
        adc.read_raw(0)


def test_close_closes_bus_it_opened(monkeypatch):
    bus = FakeBus()
    monkeypatch.setattr("misol_vane.ads1115.open_bus", lambda number: bus)
    with ADS1115(bus=1):
        pass
    assert bus.closed
