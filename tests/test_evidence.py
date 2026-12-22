import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from misol_vane import cli
from misol_vane.setup_workflow import EVIDENCE_FILE_NAME
from misol_vane.vane import DEFAULT_PULLUP_OHMS, NOMINAL_RESISTANCES, DirectionTable, divider_ratio

EXAMPLE = Path(__file__).resolve().parents[1] / "docs" / "examples" / "calibration.example.json"

MARKS = (0.0, 45.0, 90.0, 135.0, 180.0, 225.0, 270.0, 315.0)


class FakeADC:
    def __init__(self, voltages):
        self.voltages = voltages

    def read_config_register(self):
        return 0x8583

    def read_voltage(self, channel):
        value = self.voltages[channel]
        return value() if callable(value) else value

    def close(self):
        pass


def vane_voltage(heading, supply=3.3):
    return supply * divider_ratio(dict(NOMINAL_RESISTANCES)[heading], DEFAULT_PULLUP_OHMS)


def setup(directory, samples, wrong=(), extra=(), install="yes", command="setup", redo="cancel",
          dissenters="n", fix_on_redo=False, measured=None, sense=False):
    """Run one setup attempt where the ``wrong`` marks sit 90 degrees away from where they should.

    ``redo`` and ``dissenters`` answer the two redo prompts; ``fix_on_redo`` puts the wrong
    marks right whenever they are redone. Every mark measured is appended to ``measured``.
    ``sense`` selects A1 supply sensing instead of skipping it.
    """
    heading = 0.0
    wrong = set(wrong)
    measured = [] if measured is None else measured
    output = directory / "calibration.json"
    out = io.StringIO()

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt:
            return "yes"
        if "Install the calibration?" in prompt:
            return install
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "1" if sense else "N"
        if "may not have moved" in prompt:
            return "keep"
        if "Redo the poor marks" in prompt:
            if fix_on_redo:
                wrong.clear()
            return redo
        if "Redo just those" in prompt:
            if fix_on_redo:
                wrong.clear()
            return dissenters
        heading = next(h for h, _ in NOMINAL_RESISTANCES if f"({h:g} deg)" in prompt)
        measured.append(heading)
        return ""

    def voltage():
        actual = heading + 90.0 if heading in wrong else heading
        return vane_voltage((actual + 270.0) % 360)

    argv = [command, "--output", str(output), "--samples", str(samples), *extra]
    result = cli.main(
        argv, adc_factory=lambda _: FakeADC({0: voltage, 1: 3.3}), address_scanner=lambda _: [0x48],
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    )
    return result, output, out.getvalue()


def evidence_file(directory):
    return directory / EVIDENCE_FILE_NAME


def totals(directory):
    data = json.loads(evidence_file(directory).read_text())
    return {
        float(heading): sum(item["counts"].values()) + item["unmatched"] + sum(item["faults"].values())
        for heading, item in data["marks"].items()
    }


WRONG = (45.0, 135.0, 225.0)


def test_a_failed_attempt_keeps_its_samples_for_next_time(tmp_path):
    result, output, text = setup(tmp_path, 3, wrong=WRONG)
    assert result == 1
    assert "Only 5 of 8 marks agree" in text
    assert totals(tmp_path) == dict.fromkeys(MARKS, 3)
    assert not output.exists()


def test_earlier_attempts_are_combined_with_a_new_one_that_would_fail_alone(tmp_path):
    result, _, _ = setup(tmp_path, 9, install="no")
    assert result == 1 and evidence_file(tmp_path).exists()

    result, output, text = setup(tmp_path, 3, wrong=WRONG)
    assert result == 0
    assert "Combining 72 samples from your earlier attempt" in text
    assert "8 of 8 marks agree" in text
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["rotation_estimate"]["earlier_samples_used"] == 72
    assert metadata["nominal_electrical_offset_deg"] == 270
    assert not evidence_file(tmp_path).exists()


def test_the_same_attempt_without_earlier_data_fails(tmp_path):
    result, _, text = setup(tmp_path, 3, wrong=WRONG)
    assert result == 1
    assert "Combining" not in text


def test_fresh_ignores_earlier_attempts_and_starts_over(tmp_path):
    setup(tmp_path, 9, install="no")
    result, _, text = setup(tmp_path, 3, wrong=WRONG, extra=["--fresh"])
    assert result == 1
    assert "Combining" not in text
    assert totals(tmp_path) == dict.fromkeys(MARKS, 3)


def test_a_successful_install_forgets_the_evidence(tmp_path):
    result, output, _ = setup(tmp_path, 3)
    assert result == 0 and output.exists()
    assert not evidence_file(tmp_path).exists()


def test_declining_the_install_keeps_the_evidence(tmp_path):
    result, _, _ = setup(tmp_path, 3, install="no")
    assert result == 1
    assert totals(tmp_path) == dict.fromkeys(MARKS, 3)


def _older(data):
    data["updated"] = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()


def _other_pullup(data):
    data["key"]["pullup_ohms"] = 10_000.0


def _other_address(data):
    data["key"]["address"] = 0x49


def _version(data):
    data["version"] = 2


def _missing_mark(data):
    del data["marks"]["90"]


def _bad_count(data):
    data["marks"]["0"]["counts"] = {"270": -4}


@pytest.mark.parametrize("damage", [_older, _other_pullup, _other_address, _version, _missing_mark, _bad_count])
def test_stale_or_mismatched_evidence_is_ignored(tmp_path, damage):
    setup(tmp_path, 9, install="no")
    path = evidence_file(tmp_path)
    data = json.loads(path.read_text())
    damage(data)
    path.write_text(json.dumps(data))
    result, _, text = setup(tmp_path, 3, wrong=WRONG)
    assert result == 1
    assert "Combining" not in text


def test_evidence_taken_without_supply_sensing_is_keyed_on_the_assumed_voltage(tmp_path):
    setup(tmp_path, 9, install="no", extra=["--supply-voltage", "3.3"])
    assert evidence_file(tmp_path).exists()

    result, _, text = setup(tmp_path, 3, wrong=WRONG, extra=["--supply-voltage", "3.25"])
    assert result == 1
    assert "Combining" not in text
    assert totals(tmp_path) == dict.fromkeys(MARKS, 3)

    result, _, text = setup(tmp_path, 3, wrong=WRONG, extra=["--supply-voltage", "3.25"])
    assert "Combining 24 samples" in text


def test_evidence_taken_with_supply_sensing_ignores_the_assumed_voltage(tmp_path):
    setup(tmp_path, 9, install="no", sense=True, extra=["--supply-voltage", "3.3"])
    assert evidence_file(tmp_path).exists()

    result, output, text = setup(
        tmp_path, 3, wrong=WRONG, sense=True, extra=["--supply-voltage", "3.25"],
    )
    assert result == 0
    assert "Combining 72 samples" in text
    assert json.loads(output.read_text())["metadata"]["nominal_electrical_offset_deg"] == 270


def test_corrupt_evidence_is_ignored_not_fatal(tmp_path):
    setup(tmp_path, 9, install="no")
    evidence_file(tmp_path).write_text("{not json")
    result, _, text = setup(tmp_path, 3)
    assert result == 0
    assert "Combining" not in text


def test_the_calibrate_command_keeps_no_evidence(tmp_path):
    result, output, _ = setup(tmp_path, 3, wrong=WRONG, command="calibrate")
    assert result == 1
    assert not evidence_file(tmp_path).exists()
    result, output, _ = setup(tmp_path, 3, command="calibrate")
    assert result == 0 and output.exists()
    assert not evidence_file(tmp_path).exists()


def test_redoing_only_the_poor_marks_adds_to_the_evidence_until_the_rotation_passes(tmp_path):
    measured = []
    result, output, text = setup(
        tmp_path, 3, wrong=WRONG, redo="", fix_on_redo=True, measured=measured, install="yes",
    )
    assert result == 0 and output.exists()
    assert measured[:8] == list(MARKS)
    redone = measured[8:]
    assert redone and set(redone) == set(WRONG)
    assert "Marks to redo: NE (45), SE (135), SW (225)" in text
    assert "8 of 8 marks agree" in text
    assert "Confidence: high, all 8 marks agree" in text
    assert "After redoing NE, SE, SW, agreement improved" in text
    metadata = json.loads(output.read_text())["metadata"]
    history = metadata["rotation_estimate"]["agreement_history"]
    assert history[0] == 5 and history[-1] == 8
    assert metadata["nominal_electrical_offset_deg"] == 270


def test_declining_to_redo_poor_marks_stops_without_writing(tmp_path):
    measured = []
    result, output, text = setup(tmp_path, 3, wrong=WRONG, redo="cancel", measured=measured)
    assert result == 1 and not output.exists()
    assert measured == list(MARKS)
    assert "Calibration cancelled" in text


def run_with_a_vane_left_on_the_previous_mark(tmp_path, answer_to_guard):
    """NE is first read with the pointer still on N's position, as when it was not moved."""
    heading = 0.0
    prompts = []
    moved = False
    output = tmp_path / "calibration.json"

    def answer(prompt):
        nonlocal heading, moved
        if "connected" in prompt:
            return "yes"
        if "Install the calibration?" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Redo just those" in prompt:
            return "n"
        if "matches the previous mark" in prompt:
            prompts.append(prompt)
            moved = answer_to_guard != "keep"
            return answer_to_guard
        heading = next(h for h, _ in NOMINAL_RESISTANCES if f"({h:g} deg)" in prompt)
        return ""

    def voltage():
        actual = 0.0 if heading == 45.0 and not moved else heading
        return vane_voltage((actual + 270.0) % 360)

    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3"],
        adc_factory=lambda _: FakeADC({0: voltage}), address_scanner=lambda _: [0x48],
        input_fn=answer, sleep=lambda _: None, out=io.StringIO(), err=io.StringIO(),
    )
    return result, output, prompts


def test_a_reading_equal_to_the_previous_mark_asks_for_the_vane_to_be_moved(tmp_path):
    result, output, prompts = run_with_a_vane_left_on_the_previous_mark(tmp_path, "")
    assert result == 0
    assert len(prompts) == 1 and "previous mark, N:" in prompts[0]
    metadata = json.loads(output.read_text())["metadata"]
    # The unmoved capture was discarded, so NE has one capture and all marks agree.
    assert metadata["samples_recorded_by_heading"]["45"] == 3
    assert metadata["rotation_estimate"]["agreeing_marks"] == 8


def run_where_an_earlier_mark_was_wrong(tmp_path, answer_to_guard):
    """NE is captured on SE's position (wrong); SE, taken correctly later, then matches NE's reading."""
    heading = 0.0
    seen = []
    prompts = []
    fixed = False
    output = tmp_path / "calibration.json"

    def answer(prompt):
        nonlocal heading, fixed
        if "connected" in prompt or "Install the calibration?" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Redo just those" in prompt:
            return "n"
        if "may not have moved" in prompt:
            prompts.append(prompt)
            fixed = answer_to_guard == "redo"
            return answer_to_guard
        heading = next(h for h, _ in NOMINAL_RESISTANCES if f"({h:g} deg)" in prompt)
        seen.append(heading)
        return ""

    def voltage():
        actual = 135.0 if heading == 45.0 and not fixed else heading
        return vane_voltage((actual + 270.0) % 360)

    out = io.StringIO()
    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3"],
        adc_factory=lambda _: FakeADC({0: voltage}), address_scanner=lambda _: [0x48],
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    )
    return result, output, prompts, seen, out.getvalue()


def test_a_reading_equal_to_an_earlier_mark_not_just_the_previous_one_is_caught(tmp_path):
    result, output, prompts, seen, text = run_where_an_earlier_mark_was_wrong(tmp_path, "redo")
    assert result == 0
    assert len(prompts) == 1 and "matches the NE mark" in prompts[0] and "previous mark" not in prompts[0]
    # NE's wrong reading is discarded and redone, then SE is recorded again.
    assert seen == [0.0, 45.0, 90.0, 135.0, 45.0, 135.0, 180.0, 225.0, 270.0, 315.0]
    assert "Discarded the last NE reading" in text
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["samples_recorded_by_heading"]["45"] == 3
    assert metadata["rotation_estimate"]["agreeing_marks"] == 8


def test_poor_marks_are_shown_with_what_they_read_and_what_they_should(tmp_path):
    result, _, text = setup(tmp_path, 3, wrong=(45.0,), dissenters="n")
    assert result == 0
    assert "At the estimated rotation of 270 deg, a poor mark should read about:" in text
    assert "NE (45): last read 0.6357; expect 0.9325." in text


def test_keeping_a_reading_the_guard_questioned_records_it(tmp_path):
    result, output, prompts = run_with_a_vane_left_on_the_previous_mark(tmp_path, "keep")
    assert result == 0 and len(prompts) == 1
    metadata = json.loads(output.read_text())["metadata"]
    assert metadata["rotation_estimate"]["agreeing_marks"] == 7


def test_previous_redoes_the_earlier_mark_when_that_was_the_bad_capture(tmp_path):
    # S was captured with the pointer already on SW's position; SW is then (rightly) the same reading.
    heading = 0.0
    seen = []
    prompts = []
    output = tmp_path / "calibration.json"

    def answer(prompt):
        nonlocal heading
        if "connected" in prompt or "Install the calibration?" in prompt:
            return "yes"
        if "address" in prompt or "Pull-up resistor number" in prompt:
            return ""
        if "Supply-sense jumper channel" in prompt:
            return "N"
        if "Redo just those" in prompt:
            return "n"
        if "matches the previous mark" in prompt:
            prompts.append(prompt)
            return "previous"
        heading = next(h for h, _ in NOMINAL_RESISTANCES if f"({h:g} deg)" in prompt)
        seen.append(heading)
        return ""

    def voltage():
        actual = 225.0 if heading == 180.0 and seen.count(180.0) == 1 else heading
        return vane_voltage((actual + 270.0) % 360)

    out = io.StringIO()
    result = cli.main(
        ["setup", "--output", str(output), "--samples", "3"],
        adc_factory=lambda _: FakeADC({0: voltage, 1: 3.3}), address_scanner=lambda _: [0x48],
        input_fn=answer, sleep=lambda _: None, out=out, err=io.StringIO(),
    )
    assert result == 0
    assert len(prompts) == 1 and "previous mark, S:" in prompts[0] and "'redo'" in prompts[0]
    assert seen == [0.0, 45.0, 90.0, 135.0, 180.0, 225.0, 180.0, 225.0, 270.0, 315.0]
    assert "Discarded the last S reading" in out.getvalue()
    metadata = json.loads(output.read_text())["metadata"]
    # The bad S capture is gone, so S and SW each hold one capture and all marks agree.
    assert metadata["samples_recorded_by_heading"]["180"] == 3
    assert metadata["samples_recorded_by_heading"]["225"] == 3
    assert metadata["rotation_estimate"]["agreeing_marks"] == 8

def test_when_enough_marks_agree_the_dissenters_can_be_redone_or_left(tmp_path):
    measured = []
    result, output, text = setup(tmp_path, 3, wrong=(45.0,), dissenters="", fix_on_redo=True, measured=measured)
    assert result == 0
    assert measured[8:] and set(measured[8:]) == {45.0}
    assert "7 of 8 marks agree" in text

    measured = []
    result, output, text = setup(tmp_path, 3, wrong=(45.0,), dissenters="n", measured=measured, command="calibrate")
    assert result == 0
    assert measured == list(MARKS)
    assert "7 of 8 marks agree" in text
    assert "Confidence: good, 7 of 8 agree" in text


def test_a_pass_with_the_minimum_six_marks_is_reported_as_low_confidence(tmp_path):
    result, output, text = setup(tmp_path, 3, wrong=(45.0, 135.0), dissenters="n")
    assert result == 0
    assert "6 of 8 marks agree" in text
    assert "Confidence: low, only 6 of 8 agree" in text
    history = json.loads(output.read_text())["metadata"]["rotation_estimate"]["agreement_history"]
    assert history == [6]


def test_the_example_calibration_loads_and_matches_what_setup_writes(tmp_path):
    example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    table = DirectionTable.from_json(EXAMPLE.read_text(encoding="utf-8"))
    assert len(table.entries) == 16

    result, output, _ = setup(tmp_path, 3, sense=True)
    assert result == 0
    written = json.loads(output.read_text())
    assert set(example) == set(written)
    # The test host has no time zone, so declination keys are the only extras.
    declination = {"declination_deg", "declination_source"}
    assert set(example["metadata"]) - declination == set(written["metadata"])
    assert set(example["metadata"]["rotation_estimate"]) == set(written["metadata"]["rotation_estimate"])
    assert example["metadata"]["table_source"] == "published_rotated"
    assert example["metadata"]["nominal_electrical_offset_deg"] == example["metadata"]["rotation_estimate"]["rotation_deg"]
    nominal = dict(NOMINAL_RESISTANCES)
    for heading, ratio in table.entries:
        expected = divider_ratio(nominal[(heading + 290.0) % 360.0], DEFAULT_PULLUP_OHMS)
        assert ratio == pytest.approx(expected, abs=1e-5)
