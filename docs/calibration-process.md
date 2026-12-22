# Calibration process

This guide covers the physical setup and guided calibration of the analogue wind vane. Complete the wiring and installation in the [README quick start](../README.md#raspberry-pi-quick-start) first.

## Prepare the physical reference marks

Keep the vane housing fixed in its final installed orientation. Establish north with a compass, away from metal weights, reinforced concrete and electronics that could affect the compass. Mark the eight primary directions around the vane: north, north-east, east, south-east, south, south-west, west and north-west.

The chalk marks give you a visible reference for each direction while you work around the vane. The photograph below shows the marked ground and vane arrangement.

![Wind vane positioned beside chalk compass marks on the ground](calibration-chalk-marks.png)

Do not move the housing after marking the directions. Account for magnetic declination if the final headings need to be relative to true north rather than the compass.

## Keep the Pi terminal within reach

Calibration is driven by prompts in the Raspberry Pi terminal. You can sit beside the vane with the terminal open on the Pi, or use **Termius**, an Android SSH client (an app for securely opening a command-line session on another computer), on your phone to connect to the Pi. This lets you keep the prompts in your hand while positioning the vane outside.

Termius is optional; it does not perform the calibration or communicate with the ADS1115 directly. The calibration command still runs on the Raspberry Pi. Make sure the phone can reach the Pi over your local network and that SSH is enabled and configured before starting. Keep the SSH session open throughout calibration. Any SSH client works; this project has not been tested with Termius specifically.

## Run guided setup

Start setup on the Pi:

```sh
misol-vane setup --bus 1
```

Answer the setup prompts:

1. Confirm that the vane and ADS1115 are connected and powered.
2. Select the detected I²C address. The DFR0553 normally uses `0x48`, or `0x49` when its address switch is changed.
3. Select the pull-up resistance actually fitted to the vane input. The default reference build uses 4.7 kΩ.
4. Select the ADS1115 channel connected to the supply-sense jumper. A1 is the recommended default. If no supply-sense jumper is fitted, choose the no-sensing option and ensure the assumed supply voltage is correct.
5. Accept, override or skip the magnetic-declination value if setup offers one.

Do not guess the pull-up or supply channel. Incorrect electrical settings can make otherwise good physical marks appear inconsistent.

## Capture the eight directions

Setup measures the eight main marks in order: N, NE, E, SE, S, SW, W and NW. At each prompt:

1. Find the requested direction using the compass and the corresponding chalk mark.
2. Blow steady air **from** that mark toward the vane, or gently hold the vane pointer facing that direction.
3. Keep the housing fixed and do not force the shaft.
4. Press Enter when the vane is steady.
5. Wait through the three-second countdown while the program takes 40 readings over five seconds.

The default is 40 readings per mark. Every reading contributes to the estimate, including readings where the vane moves between adjacent positions. Work around the marks in order and take care not to swap or mislabel directions. Move the vane to each new mark before pressing Enter: marks at least 45 degrees apart can never give the same reading, so if a capture matches any earlier mark's reading, setup asks what to do. Press Enter to move the vane and record again. If the *earlier* mark's reading was the wrong one (for example the vane was still moving when it was taken), type `redo` and setup discards that reading and redoes that mark first. Type `keep` to keep the new reading as it is. (`previous` also works for the mark just before.)

## Understand the result and retries

For the common published resistor ladder used by MISOL, Argent 80422, SparkFun and Fine Offset vanes, setup estimates the rotation of the published table relative to your physical marks. At least six of the eight marks must agree within 22.5 degrees. Setup reports the per-mark estimates, agreement, overall rotation and uncertainty before asking to install the result. It also prints a confidence line: **high** when all eight marks agree, **good** when seven do, and **low** when only six do, which is the least that can pass. A low result is still installed if you accept it, but check it against a known mark afterwards. Confidence here describes agreement: how well your eight marks fit one rotation of the published table. It is not a measure of absolute directional accuracy, which only checking the vane against known directions can show (see the [validation history](validation-history.md)).

If some marks disagree, setup identifies them, shows what each last read and what it should read at the estimated rotation (for example "SW (225): last read 0.3188; expect 0.2308 or 0.4535"), and offers to repeat only those marks. A vane resting between two positions can read either value. Press Enter to redo the named marks, moving the vane away from its last position and back to each mark first. More readings from the same wrong place only make the wrong answer firmer, so compare the readings with the expected values and move the vane to where they would come from. New readings are added to the earlier readings; they do not replace them, but an exact tie goes to the newest capture, so a redo with at least as many readings as the bad one wins. After each redo setup says whether agreement improved, did not change or got worse (for example "from 5 to 8 of 8 marks"). If six or more marks already agree, setup asks whether to redo the rest; answer `n` to install without redoing them.

If most marks do not match the published table, first check the selected pull-up, supply-sense jumper and physical mark placement. A vane with a different resistor ladder may use the measured-table option offered by setup. That option measures the eight primary marks and infers the eight intermediate positions; those inferred positions should be checked after installation.

If setup is interrupted or cancelled, evidence can be retained for up to seven days and combined with the next run using the same hardware settings (and, if supply sensing is off, the same assumed supply voltage). Use `--fresh` to discard earlier evidence and start again, for example after changing the physical marks.

## Magnetic declination

A magnetic compass points to magnetic north, not true north. When the Pi's time zone identifies a location, setup can offer a locally calculated declination. Press Enter to accept it, enter a different value in degrees (east positive), or enter `N` to skip it. The accepted value is saved separately and applied to readings so they can be expressed relative to true north.

Skip declination if the physical marks were already established relative to true north. You can also provide `--declination DEGREES` or `--declination none` to avoid the prompt.

## Verify the installed calibration

After setup, read several directions:

```sh
misol-vane read --count 20
```

Turn the vane to a few known marks and compare the displayed compass points with the physical references. Calibration checks cannot detect every incorrectly labelled mark; a consistent mistake in the physical marks can still produce a result that passes the software checks.

For an additional guided check before installation, run setup with `--verify`:

```sh
misol-vane setup --bus 1 --verify
```

Setup then asks you to revisit the eight directions and checks the decoded headings against the requested marks. A mismatch or electrical fault can be retried; declining a retry prevents installation.

## Example of a successful result

[`examples/calibration.example.json`](examples/calibration.example.json) shows what a passing setup writes. It is the calibration file saved by the 22 December 2026 run on a Pi 3B+ (see the [validation history](validation-history.md#end-to-end-guided-setup-22-december-2026)), copied unchanged from `~/.config/misol-vane/calibration.json`: a first pass with 6 of 8 marks agreeing, a redo of N and SE that brought it to 8 of 8, a rotation of 290°, A1 supply sensing, and a +11.1° declination for Brisbane. The Pi was running v0.2.3.

The table entries are the published table rotated by 290°, so they are not individual measurements. A test checks that the file still loads and has the same fields that setup writes today. The fields to look at are:

- `entries`: the 16 headings and ratios `read` decodes against.
- `metadata.nominal_electrical_offset_deg` and `metadata.rotation_estimate`: the rotation, its standard error and spread, how many marks agreed, and `agreement_history` (here `[6, 8]`, a redo that helped).
- `metadata.declination_deg`: the accepted magnetic declination, applied by `read`.

For detailed electrical checks, calibration metadata, command options and troubleshooting, see [Hardware notes](hardware.md#calibration-and-mounting).
