# Upstream reference

The original reference for this driver is
[DFRobot/DFRobot_ADS1115](https://github.com/DFRobot/DFRobot_ADS1115/tree/6d3df78d29693bf9e245a223afe0443406bd2980)
at commit `6d3df78d29693bf9e245a223afe0443406bd2980` ("modify python"), the
official driver for the DFRobot Gravity I2C ADS1115 16-bit ADC (SKU DFR0553).
It is MIT licensed.

The Python package in [`misol_vane/`](../misol_vane) reimplements the same
ADS1115 register map from `python/raspberrypi/DFRobot_ADS1115.py`. For the
reasons it doesn't import that file directly, see
[`docs/hardware.md`](../docs/hardware.md#why-the-python-driver-is-not-imported-directly).

To update the reference, inspect the upstream changes and record the new full
commit hash here and in the driver documentation.
