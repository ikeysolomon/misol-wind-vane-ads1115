# Changelog

## 0.2.12

- Add `read --mount-offset` to apply an additional mounting correction on top
  of saved magnetic declination; `--offset` retains its existing replacement
  behaviour.
- Check the ADS1115 ready bit before enforcing the polling deadline, accepting
  a conversion that completed while the host was busy.
- Reject malformed calibration metadata with strict JSON number and integer
  types, rather than coercing strings or other values.
- Keep the installer pinned to the matching v0.2.12 release.

## 0.2.11

- `load_vane()` now accepts `bus`, `full_scale`, `supply_voltage` and `pullup`.
- Moved the runtime configuration shared by the CLI and `load_vane()` into an
  internal module.

## 0.2.10

- Added `misol_vane.integration.calibration_is_nominal()` so applications can
  tell whether the vane is uncalibrated. Like `load_vane()`, it raises
  `ValueError` for a `table_path` that does not exist.

## 0.2.9

- Added `misol_vane.integration.load_vane()` for applications that read the
  vane in-process, such as indi-allsky.
- README links and images now work on PyPI.
- The source package now includes the test configuration, scripts and tools.

## 0.2.8

- The unmoved-vane check now compares each capture with every earlier mark's
  latest reading, not only the previous one. In a v0.2.7 run the NW redo read
  0.8749, the same as NE, and was not caught because SW came just before it.
  At the prompt, `redo` discards the earlier mark's last reading and redoes it
  first (`previous` still works). The prompt names the matching mark.
- When setup offers to redo poor marks, it now prints what each last read and
  what it should read at the estimated rotation, for example
  `SW (225): last read 0.3188; expect 0.2308 or 0.4535.` Marks resting between
  two positions can read either. This is shown only when a rotation was found.

## 0.2.7

- When setup says a capture matches the previous mark, you can now type
  `previous` if the earlier reading was the wrong one (for example the vane was
  still moving). Setup discards that reading, records that mark again, then asks
  for the current mark again. Before, the only options were to re-record the
  current mark or `keep` it, which blamed the wrong mark in that case.

## 0.2.6

- A `measured` table now uses only the latest recording of each mark, so redoing
  a bad mark replaces it instead of being averaged with it.
- Releases are now built and published by GitHub Actions.

## 0.2.5

- `read` now retries I2C errors and conversion timeouts 3 times per result by
  default, so one bus glitch no longer stops continuous reading. Supply-voltage
  faults still stop at once. `--retries 0` restores the old behaviour.
- `setup --pullup` is now what pressing Enter selects at the resistor menu,
  instead of always 4.7 kOhm.
- Redoing a mark with no faults now clears that mark's earlier short or open
  samples, so one glitch no longer blocks installation until setup is restarted.
- `detect_declination(zone="")` no longer falls back to the system time zone.
- Messages say "an open fault", and a perfect agreement no longer prints "-0.0".

## 0.2.4

- Setup now catches an unmoved vane. If a capture matches the previous mark's
  reading (two marks 45° apart can never read the same), it asks you to move
  the vane and record again, or `keep` to keep the reading. Fault readings are
  not checked this way.
- A redo now wins an exact tie against an earlier bad capture, so redoing a
  poor mark with as many readings is enough. Setup evidence stores the newest
  capture's counts (`latest`) for this; files without it still load.
- The hardware-report issue template now asks for the setup output,
  `misol-vane diagnose`, the vane model and how the marks were set.

## 0.2.3

- Evidence from earlier `setup` runs is keyed on the assumed `--supply-voltage`
  only when supply sensing is off. With a supply-sense channel the supply is
  measured on every sample, so changing the assumed voltage no longer discards
  earlier evidence. Evidence saved by 0.2.2 with sensing on has an assumed
  voltage in its key and is ignored once.
- Docs now state that the confidence line describes agreement between the marks
  and one rotation of the published table, not absolute directional accuracy.

## 0.2.2

- Setup now says how much to trust a passing result. After the rotation it
  prints `Confidence:` as high (all 8 marks agree), good (7 of 8) or low (6 of 8,
  the least that can pass). After a redo it says whether agreement improved,
  did not change or got worse, and by how much. The saved metadata gains
  `rotation_estimate.agreement_history`, the number of agreeing marks after
  each evaluation. No calibration algorithm changed.

## 0.2.1

- Evidence kept from an earlier `setup` run is now also keyed on the assumed
  `--supply-voltage`, so readings taken against a different supply assumption
  are not pooled. Evidence saved by 0.2.0 has no supply voltage and is ignored.

## 0.2.0

- Setup now goes with the rotation estimate only, and poor marks are redone on
  their own. A mark outside the agreeing group is offered for redo (Enter), and
  the new readings are added to that mark's earlier readings; the other marks
  are untouched. When at least 6 marks agree and some do not, the same redo is
  offered before installing (`n` installs without it).
- Removed the older calibration paths: `--all-positions` and `--eight-positions`
  (eight marks is the only mode), the retry choices `all`, `infer`, `keep` and
  individual marks, the noise-margin and nominal-fit checks, automatic
  recapture, and the 16-position results table. The `measured` fallback for a
  vane that is not the published type remains.
- Removed the library functions `calibrated_table`,
  `calibrated_table_from_cardinals` and
  `calibrated_table_from_cardinals_with_rotation`, and their helpers.
- `--samples` must now be at least 3 for both `calibrate` and `setup`.
- Calibration metadata no longer includes `noise_transient_budget_per_position`,
  `model_inferred_primary_headings_deg`, `samples_used_by_heading` or
  `noise_transient_budgets_by_heading`. Older files still load.
- A fault reading at a mark is labelled `(short fault)` or `(open fault)`.

## 0.1.15

- Eight-position setup now estimates the rotation of the published table from
  every sample rather than from each mark's median. A mark placed between two
  positions makes the vane hop between them, and that information used to be
  discarded. The rotation is a continuous value (rounded to 0.5°) when at
  least 6 of the 8 marks agree within 22.5°; a wide spread is warned about but
  does not block. Metadata key `rotation_vote` is replaced by
  `rotation_estimate`.
- Evidence now builds up across `setup` runs: a run that does not pass keeps
  its per-mark counts in `setup-evidence.json` beside `--output` (same ADC
  settings, up to 7 days) and the next run pools them. A successful install
  deletes the file; `--fresh` discards it. Eight-position mode no longer
  recaptures automatically; that stays in `--all-positions`.
- Setup offers the local magnetic declination (east positive), computed
  offline from the Pi's time zone and the WMM2025 model. Enter accepts, a
  number overrides, `N` skips, and `--declination DEGREES|none` skips the
  prompt. It is saved as `declination_deg` and `read` applies it unless
  `--offset` is given. Without a recognisable time zone setup only prints a note.
- `--verify` accepts a rotation that is not a multiple of 22.5°.
- `diagnose` reports the saved declination.

## 0.1.14

- A vane that is not the published type no longer has to measure all 16
  positions. When most of the eight marks match no published position, setup
  offers `measured`: the table is built from the 8 measured marks and each
  in-between position is inferred as its two neighbouring switches in parallel
  (valid for any eight-switch vane). Only separation and short/open faults are
  checked; the saved metadata records the inferred positions.
- Rotation-vote wording now points to `measured` instead of only
  `--all-positions`.

## 0.1.13

- Eight-position calibration now finds the rotation of the published resistor
  ladder by a per-mark vote instead of fitting a model to your readings. Each
  mark matches its median to the nearest published position and votes for the
  rotation that implies; with at least 6 of 8 in agreement, setup installs the
  published table rotated to match, prints every mark's vote and names the
  marks that disagreed. Marks are judged independently, so redoing one never
  re-judges the others. Noise, close pairs and model-fit rejections no longer
  apply in this mode; a short or open reading still stops setup. The `infer`
  and `keep` retry options are removed. Use `--all-positions` for a vane that
  is not the published type.
- Add `misol-vane diagnose`: one command that reports versions, I²C addresses,
  ADC configuration, per-channel voltages with raw counts, the measured supply
  minimum and maximum, and calibration provenance, with a warnings list, for bug
  reports and reproducing a build. `--json` gives a machine-readable report.
- Print the installed version at the start of `setup` and `calibrate`, so a
  stale installation is obvious in pasted output.

## 0.1.12

- Allow an eight-position calibration to continue by measuring the other eight
  positions without restarting or repeating the original measurements.

## 0.1.11

- Allow up to 37.5% of samples (15 of 40) as calibration noise transients;
  all samples still contribute to the median and short/open fault checks.

## 0.1.10

- Install after successful calibration checks and confirmation without a
  second pass by default; `setup --verify` retains optional live verification.
- Limit optional verification to at most 25% mismatched readings, including
  10 of the default 40; any short/open fault still fails.
- Show the observed and calibrated ratios when setup verification fails.
- Update the provisional single-device field table with the latest run.

## 0.1.9

- Allow up to half of verification readings to decode differently, while
  requiring the median to match and rejecting every short or open fault.
- Offer immediate realignment when automatic captures disagree, improve targeted
  retry suggestions, and clarify provisional-table fault diagnostics.
- Update the one-unit field averages with the latest reported captures.

## 0.1.8

- Tolerate a bounded 20% of transient samples in calibration noise bounds,
  while retaining fault checks and the stricter live verification limit.
- Automatically capture a severely unstable position once more before moving on.
- Suggest more specific retries for inferred-position failures and combine
  compatible earlier samples with retries, without hiding unstable new captures.
- Document one unit's provisional field averages and a quick polling command;
  the field observations do not change the driver's nominal table. Add a
  chalk-mark calibration example.

## 0.1.7

- Improve one-pass calibration with clearer positioning and sample-range
  feedback, bounded transient tolerance, and a model warning for a suspect
  primary median even when the table passes its ordinary checks.
- Increase the default to 40 samples over five seconds; continue to reject
  short/open faults and require verification before guided setup installs a table.

## 0.1.6

- Suggest targeted retries for poor eight-mark fits and offer an explicitly
  confirmed model estimate for one primary position when the other seven
  support it; retain all calibration checks and record the estimate's source.

## 0.1.5

- Retry selected failed calibration measurements and verification positions
  without repeating successful readings.
- Compare all-position calibrations against a fitted nominal electrical
  rotation when the fit is sufficiently clear; report uncertain fits.

## 0.1.4

- Add explicit `--eight-positions` setup and calibration options; the existing
  eight-position default and `--all-positions` behavior are unchanged.
- Fix a possible hang when fitting an eight-position calibration.
- Warn when reading with an uncalibrated nominal table or when an assumed
  supply could mask an open circuit; reject combining `--nominal` with `--table`.
- Validate public heading inputs and provide field-specific errors for malformed
  direction-table JSON.
- Check release references and test built distributions and the console script.

## 0.1.3

- Move channel validation into a shared module, decoupling the vane decoder
  from the ADS1115 driver.
- Clarify that DFR0553 is the reference breakout for the ADS1115 driver.
- Skip the installed-package version test when running from an uninstalled
  checkout, while retaining the version comparison when metadata is present.

## 0.1.2

- Reject Boolean, non-integer and out-of-range vane and supply channels at the
  public API boundary; validate saved supply-channel settings before opening the ADC.
- Reject invalid ADC configuration and bus types before opening the bus.
- Clarify configuration errors and separate reading formatting from hardware access.
- Streamline the first-use guide and add troubleshooting and release guidance.

## 0.1.1

- Add `read --retries` as a shortcut for the independent supply and I²C retry
  budgets; fault-specific options override it.
- Add optional bounded CLI read retries for I²C errors and ADS1115 conversion
  timeouts, separate from the supply-fault retry budget.
- Retry a complete calibration or verification position up to twice after a
  supply fault, discarding the partial sample window.
- Add optional bounded retries for transient supply faults during CLI reads.
- Check the selected supply channel before and throughout guided setup and
  calibration, preventing out-of-range samples from entering a saved table.
- Reject invalid existing calibration files during driver-only installation
  without overwriting them, including files left by interrupted writes.
- Check the configured supply channel on every CLI read, including calibrated
  tables, with voltage limits scaled to the configured supply.
- Check the driver-only A1 supply reading is 2.9–3.6 V on every sample and
  report an error outside that range. A floating input can still appear valid.
- Clarify nominal-table rotation and bench-sweep limitations.
- Honor the umask and avoid hard-link requirements when creating a nominal
  table, and report installer failures.
- Add a Linux `--driver-only` install option with a provisional nominal table,
  DFR0553 address `0x48`, vane input A0 and A1 supply sensing. Existing
  calibration is preserved and the setup tool can replace the nominal table.
- Fit rotated nominal electrical patterns during eight-mark calibration,
  record the fitted offset and recommend all-position calibration for poor fits.
- Add circular averaging to `read`, a `--version` flag and an installer check
  for Python 3.11 or newer.
- Improve the terminal setup workflow, installer health checks, documentation,
  hardware reporting and automated checks.

## 0.1.0

- Initial packaged ADS1115 driver, MISOL wind-vane decoder, command-line
  interface, wiring documentation and simulated tests.
- Guided Raspberry Pi setup with I2C discovery, hardware metadata,
  eight-primary or all-position calibration, timed 24-sample recording,
  median verification and installed calibration loading.
- Hardened Linux bootstrap installer with release pinning, safe existing-checkout
  and worktree handling, preflight before host changes, I2C-group guidance,
  terminal-safe interactive setup and executable checks.
- CI, mypy, ShellCheck, packaging, typed-package support and installer workflow
  coverage.
