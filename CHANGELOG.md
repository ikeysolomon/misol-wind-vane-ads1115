# Changelog

## 0.2.6

- Added Linux installer support for linked Git worktrees whose `.git` entry
  is a file rather than a directory.

## 0.2.5

- Moved existing-checkout and origin validation before apt, I2C group and
  `raspi-config` changes, preventing rejected installs from modifying the host.

## 0.2.4

- Scheduled calibration samples against absolute monotonic deadlines so ADC
  conversion time no longer extends the nominal three-second sampling window.
- Updated invalid sample-count guidance to show the current default.

## 0.2.3

- Added a three-second countdown and three-second sampling window for each
  calibration and verification mark, using 24 samples by default.
- Retained median decoding and repeated-sample fault protection for setup
  verification.

## 0.2.2

- Made installer diagnostics use the selected I²C bus and reject running the
  whole installer as root or with `sudo`.
- Raised guided setup's minimum sample count to three so median verification
  never averages only two readings.

## 0.2.1

- Made setup verification median-filter multiple ADC readings, while rejecting
  repeated misdecoded samples that can indicate persistent wiring faults.
- Hardened the Linux installer for piped stdin, missing/non-device I2C paths,
  stale group membership, verified checkouts, executable entry points and
  release-pinned source updates.
- Added installer workflow tests, ShellCheck CI, and clearer compatible-board,
  electrical-wiring and physical-validation boundaries.

## 0.2.0

- Added an interactive `setup` workflow for I2C scanning, hardware selection,
  calibration, live verification, and installation.
- `read` now automatically loads installed calibration plus saved bus, address,
  channel, supply-sensing, ADC range, and assumed-supply settings.
- Added normal 7-bit I2C address support, custom pull-up values, config
  sanity checking, and three-point hardware verification including inferred
  WSW.
- Standardized installed calibration on metadata-bearing JSON.
- Added CI and packaging hardening, corrected the limiting supply-tolerance
  pair, and raised the supported Python floor to 3.11.

## 0.1.1

- Initial packaged ADS1115 driver, vane decoder, CLI, wiring documentation and
  simulated test suite.
