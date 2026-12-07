# Vendored upstream code

`DFRobot_ADS1115/` is an unmodified copy of
[DFRobot/DFRobot_ADS1115](https://github.com/DFRobot/DFRobot_ADS1115) at commit
`6d3df78` ("modify python"), the official driver for the DFRobot Gravity I2C
ADS1115 16-bit ADC (SKU DFR0553). It is MIT licensed; see
[`DFRobot_ADS1115/LICENSE`](DFRobot_ADS1115/LICENSE).

It is the start state for this repository:

- The Arduino sketch in [`arduino/`](../arduino) uses this library directly.
- The Python package in [`misol_vane/`](../misol_vane) reimplements the same
  ADS1115 register map from `python/raspberrypi/DFRobot_ADS1115.py`. For the
  reasons it doesn't import that file directly, see
  [`docs/hardware.md`](../docs/hardware.md#why-the-python-driver-is-not-imported-directly).

Don't edit files under `DFRobot_ADS1115/`. To update it, replace the folder with a
newer upstream checkout and record the new commit here.
