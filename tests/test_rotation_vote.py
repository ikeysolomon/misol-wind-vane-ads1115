import pytest

from misol_vane.vane import (
    CARDINAL_HEADINGS,
    NOMINAL_RESISTANCES,
    DEFAULT_PULLUP_OHMS,
    divider_ratio,
    rotated_published_table,
    rotation_vote,
)


def published(rotation, heading):
    return divider_ratio(dict(NOMINAL_RESISTANCES)[(heading + rotation) % 360.0], DEFAULT_PULLUP_OHMS)


def marks(rotation, wrong=()):
    """Eight marks on a vane rotated by ``rotation``; ``wrong`` marks sit half a step away."""
    return [
        (heading, [published(rotation, heading + (22.5 if heading in wrong else 0.0))] * 5)
        for heading in CARDINAL_HEADINGS
    ]


@pytest.mark.parametrize("rotation", [0.0, 22.5, 90.0, 270.0, 337.5])
def test_every_rotation_of_the_published_table_is_found(rotation):
    vote = rotation_vote(marks(rotation))
    assert (vote.rotation, vote.agreeing, vote.problems) == (rotation, 8, ())
    assert vote.table is not None
    for heading, _ in NOMINAL_RESISTANCES:
        assert vote.table.match(published(rotation, heading))[0] == heading


@pytest.mark.parametrize(("wrong_count", "accepted"), [
    (0, True), (1, True), (2, True), (3, False), (4, False),
])
def test_vote_needs_the_minimum_number_of_agreeing_marks(wrong_count, accepted):
    wrong = CARDINAL_HEADINGS[1:1 + wrong_count]
    vote = rotation_vote(marks(270.0, wrong))
    assert (vote.rotation is not None) is accepted
    assert vote.agreeing == 8 - wrong_count
    assert set(vote.disagreeing) == set(wrong)
    if not accepted:
        assert vote.table is None
        assert "Only" in vote.problems[0]


def test_each_mark_votes_independently_of_the_others():
    first = rotation_vote(marks(270.0, wrong=CARDINAL_HEADINGS[1:4]))
    assert first.rotation is None
    corrected = dict(marks(270.0))
    again = rotation_vote([
        (h, corrected[h] if h in CARDINAL_HEADINGS[1:4] else dict(marks(270.0, CARDINAL_HEADINGS[1:4]))[h])
        for h in CARDINAL_HEADINGS
    ])
    assert again.rotation == 270.0
    # The five marks that were right are unchanged.
    assert {m.heading: m.offset for m in again.marks if m.heading not in CARDINAL_HEADINGS[1:4]} == {
        m.heading: m.offset for m in first.marks if m.heading not in CARDINAL_HEADINGS[1:4]
    }


@pytest.mark.parametrize(("run", "ratios", "rotation", "agreeing"), [
    # First capture of each mark in three runs on one MISOL vane, with 4.7 kOhm and supply sensing.
    ("A", [0.9622, 0.9321, 0.8748, 0.6343, 0.1754, 0.3188, 0.4545, 0.7496], 270.0, 7),
    ("B", [0.8996, 0.8749, 0.5818, 0.1754, 0.1278, 0.2306, 0.4546, 0.7498], None, 5),
    ("C", [0.8995, 0.8749, 0.5816, 0.1754, 0.1277, 0.4545, 0.4545, 0.7724], None, 3),
])
def test_field_runs_from_one_vane(run, ratios, rotation, agreeing):
    vote = rotation_vote([(h, [r] * 40) for h, r in zip(CARDINAL_HEADINGS, ratios)])
    assert vote.rotation == rotation, run
    assert vote.agreeing == agreeing, run
    if rotation is not None:
        assert vote.max_difference is not None and vote.max_difference < 0.002
        assert vote.disagreeing == (315.0,)


def test_marks_that_match_nothing_do_not_vote_but_do_not_block_a_majority():
    ratios = dict(marks(0.0))
    ratios[90.0] = [0.2031] * 5
    vote = rotation_vote(list(ratios.items()))
    assert vote.rotation == 0.0
    assert vote.disagreeing == (90.0,)
    assert next(m for m in vote.marks if m.heading == 90.0).offset is None


def test_failed_vote_names_wiring_faults_and_unmatched_marks():
    ratios = [(h, [1.0] * 5) if h == 0.0 else (h, [0.2031] * 5) for h in CARDINAL_HEADINGS]
    vote = rotation_vote(ratios)
    assert vote.rotation is None
    text = " ".join(vote.problems)
    assert "N (0) reads open" in text
    assert "matches no published position" in text
    assert "--supply-channel" in text


def test_runner_up_rotation_is_reported():
    vote = rotation_vote(marks(270.0, wrong=CARDINAL_HEADINGS[1:3]))
    assert vote.rotation == 270.0
    assert vote.runner_up == (292.5, 2)


def test_rotated_table_matches_published_values_for_the_pull_up():
    table = rotated_published_table(90.0, 10_000.0)
    expected = divider_ratio(dict(NOMINAL_RESISTANCES)[90.0], 10_000.0)
    assert dict(table.entries)[0.0] == pytest.approx(expected)


def test_table_from_measured_marks_infers_in_between_positions_in_parallel():
    from misol_vane.vane import between_ratio, table_from_measured_marks

    ratios = dict(zip(CARDINAL_HEADINGS, [0.2031, 0.2748, 0.3597, 0.427, 0.5182, 0.6093, 0.693, 0.7981]))
    table = table_from_measured_marks([(h, [r] * 5) for h, r in ratios.items()])
    entries = dict(table.entries)
    assert len(entries) == 16
    for heading, ratio in ratios.items():
        assert entries[heading] == pytest.approx(ratio)
        neighbour = ratios[(heading + 45.0) % 360.0]
        assert entries[heading + 22.5] == pytest.approx(between_ratio(ratio, neighbour))


def test_unmatched_count_reports_marks_that_do_not_vote():
    ratios = [(h, [0.2031] * 5) for h in CARDINAL_HEADINGS[:5]] + marks(0.0)[5:]
    assert rotation_vote(ratios).unmatched_count == 5
