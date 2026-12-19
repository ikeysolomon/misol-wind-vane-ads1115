# Changelog

## 0.2.0

- Added an interactive `setup` workflow for I2C scanning, hardware selection,
  calibration, live verification, and installation.
- `read` now automatically loads installed calibration plus saved bus, address,
  channel, supply-sensing, ADC range, and assumed-supply settings.
- Added normal 7-bit I2C address support, custom pull-up values, stable-field
  identity checking, and three-point hardware verification including inferred
  WSW.
- Standardized installed calibration on metadata-bearing JSON.
- Added CI and packaging hardening, corrected the limiting supply-tolerance
  pair, and raised the supported Python floor to 3.11.

## 0.1.1

- Initial packaged ADS1115 driver, vane decoder, CLI, wiring documentation and
  simulated test suite.
