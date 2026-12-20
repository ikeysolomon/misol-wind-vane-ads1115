"""Shared validation helpers for vane and ADC configuration."""


def validate_channel(channel: int, name: str = "channel") -> int:
    """Return a valid ADS1115 input number, rejecting booleans and non-integers."""
    if isinstance(channel, bool) or not isinstance(channel, int) or channel not in range(4):
        raise ValueError(f"{name} must be an ADS1115 input number from 0 to 3")
    return channel
