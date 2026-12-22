import pytest

from misol_vane.vane import (
    CARDINAL_HEADINGS,
    DEFAULT_PULLUP_OHMS,
    MarkEvidence,
    NOMINAL_RESISTANCES,
    between_ratio,
    divider_ratio,
    mark_evidence,
    rotated_published_table,
    rotation_estimate,
    table_from_measured_marks,
)

PUBLISHED = {heading: divider_ratio(ohms, DEFAULT_PULLUP_OHMS) for heading, ohms in NOMINAL_RESISTANCES}


def published(position):
    return PUBLISHED[position % 360.0]


def samples_for(heading, rotation, count=40):
    """Samples from a pointer at ``heading`` on a vane rotated by ``rotation`` degrees.

    The pointer's electrical angle is usually between two positions, so samples
    split between the neighbours in proportion, as a hunting pointer's do.
    """
    angle = (heading + rotation) % 360.0
    lower = (angle // 22.5) * 22.5
    upper_share = (angle - lower) / 22.5
    upper = round(count * upper_share)
    return [published(lower + 22.5)] * upper + [published(lower)] * (count - upper)


def evidence(rotation, scatter=None, count=40):
    scatter = scatter or {}
    return [
        mark_evidence(h, samples_for(h, rotation + scatter.get(h, 0.0), count))
        for h in CARDINAL_HEADINGS
    ]


@pytest.mark.parametrize("rotation", [0.0, 22.5, 90.0, 270.0, 281.0, 286.5, 337.5])
def test_any_rotation_of_the_published_table_is_found_including_between_steps(rotation):
    estimate = rotation_estimate(evidence(rotation))
    assert estimate.problems == ()
    assert estimate.rotation == pytest.approx(rotation, abs=1.0)
    assert estimate.agreeing == 8
    assert estimate.table is not None
    # A heading that is a fraction of a step off still decodes to the nearest position.
    for position in PUBLISHED:
        heading = (position - estimate.rotation) % 360.0
        assert estimate.table.match(published(position))[0] == pytest.approx(heading)


def test_marks_between_steps_do_not_need_to_agree_exactly():
    scatter = {45.0: 20.0, 135.0: 17.0, 270.0: -15.0}
    estimate = rotation_estimate(evidence(281.0, scatter))
    assert estimate.rotation is not None
    assert estimate.agreeing == 8
    assert abs(estimate.rotation - 281.0) < 8.0
    assert estimate.standard_error is not None and estimate.spread is not None
    assert estimate.standard_error < estimate.spread


@pytest.mark.parametrize(("wild_marks", "accepted"), [(0, True), (1, True), (2, True), (3, False), (4, False)])
def test_at_least_six_marks_must_agree_within_one_step(wild_marks, accepted):
    scatter = {h: 90.0 for h in CARDINAL_HEADINGS[1:1 + wild_marks]}
    estimate = rotation_estimate(evidence(270.0, scatter))
    assert (estimate.rotation is not None) is accepted
    if accepted:
        assert estimate.agreeing == 8 - wild_marks
        assert set(estimate.disagreeing) == set(scatter)
    else:
        assert estimate.table is None and "Only" in estimate.problems[0]


def test_each_mark_is_judged_independently_of_the_others():
    wild = {h: 90.0 for h in CARDINAL_HEADINGS[1:4]}
    first = rotation_estimate(evidence(270.0, wild))
    assert first.rotation is None
    redone = [
        mark_evidence(h, samples_for(h, 270.0)) if h in wild else item
        for h, item in zip(CARDINAL_HEADINGS, evidence(270.0, wild))
    ]
    second = rotation_estimate(redone)
    assert second.rotation == 270.0
    assert {m.heading: m.centre for m in second.marks if m.heading not in wild} == {
        m.heading: m.centre for m in first.marks if m.heading not in wild
    }


# The median of every capture at each mark in seven attempts on one MISOL vane (4.7 kOhm,
# supply sensing): three earlier runs, then four in one session. Medians stand in for samples.
ATTEMPTS = {
    "A": [0.9622, 0.9321, 0.8748, 0.6343, 0.1754, 0.3188, 0.4545, 0.7496],
    "B": [0.8996, 0.8749, 0.5818, 0.1754, 0.1278, 0.2306, 0.4546, 0.7498],
    "C": [0.8995, 0.8749, 0.5816, 0.1754, 0.1277, 0.4545, 0.4545, 0.7724],
    "D1": [0.8998, 0.8750, 0.5817, 0.1753, 0.1277, 0.3187, 0.4547, 0.7724],
    "D2": [0.9321, 0.8750, 0.8745, 0.1594, 0.1755, None, None, None],
    "D3": [0.9322, 0.8749, None, 0.1754, None, None, None, None],
    "D4": [0.8995, 0.8747, None, 0.1755, None, None, None, None],
}


def pooled(*names):
    totals = {h: MarkEvidence(h) for h in CARDINAL_HEADINGS}
    for name in names:
        for heading, ratio in zip(CARDINAL_HEADINGS, ATTEMPTS[name]):
            if ratio is not None:
                totals[heading] = totals[heading].merged(mark_evidence(heading, [ratio] * 40))
    return list(totals.values())


def test_pooling_every_logged_attempt_finds_the_rotation_between_two_steps():
    estimate = rotation_estimate(pooled(*ATTEMPTS))
    assert estimate.rotation is not None
    assert 278.0 <= estimate.rotation <= 290.0
    assert estimate.agreeing >= 6
    assert estimate.table is not None


def test_pooling_helps_where_one_session_alone_is_split():
    # One attempt at a time, or even the whole session by medians, is a split vote ...
    for names in (("D2",), ("D3",), ("D4",), ("D1", "D2", "D3", "D4")):
        assert rotation_estimate(pooled(*names)).rotation is None, names
    # ... but the same readings pooled with the earlier runs agree.
    combined = rotation_estimate(pooled("A", "B", "C", "D1", "D2", "D3", "D4"))
    assert combined.rotation is not None
    assert combined.agreeing >= 6


def test_a_clean_run_is_exact():
    estimate = rotation_estimate(pooled("A"))
    assert estimate.rotation is not None
    assert 270.0 <= estimate.rotation <= 275.0
    assert estimate.agreeing == 8


def test_samples_that_match_nothing_or_fault_are_counted_but_do_not_point_anywhere():
    item = mark_evidence(0.0, [published(270.0)] * 3 + [0.2031] * 2 + [1.0, 0.0])
    assert dict(item.counts) == {270.0: 3}
    assert item.unmatched == 2
    assert dict(item.faults) == {"open": 1, "short": 1}
    assert item.total == 7


def test_failed_estimate_names_wiring_faults_and_unmatched_marks():
    items = [
        mark_evidence(h, [1.0] * 5) if h == 0.0 else mark_evidence(h, [0.2031] * 5)
        for h in CARDINAL_HEADINGS
    ]
    estimate = rotation_estimate(items)
    assert estimate.rotation is None
    text = " ".join(estimate.problems)
    assert "N (0) reads open" in text
    assert "match no published position" in text
    assert "--supply-channel" in text
    assert estimate.unmatched_count == 8


def test_evidence_adds_up_and_survives_storage():
    first = mark_evidence(45.0, [published(315.0)] * 4 + [0.2031])
    second = mark_evidence(45.0, [published(315.0)] * 2 + [published(337.5)] * 3 + [1.0])
    both = first.merged(second)
    assert dict(both.counts) == {270.0: 6, 292.5: 3}
    assert both.unmatched == 1 and dict(both.faults) == {"open": 1}
    assert MarkEvidence.from_dict(45.0, both.to_dict()) == both


@pytest.mark.parametrize("bad", [
    [], {"counts": []}, {"counts": {"270": -1}}, {"counts": {"270": True}},
    {"counts": {"x": 1}}, {"unmatched": 1.5}, {"faults": {"open": "many"}},
])
def test_malformed_stored_evidence_is_rejected(bad):
    with pytest.raises((ValueError, TypeError)):
        MarkEvidence.from_dict(0.0, bad)


def test_rotated_table_places_each_position_rotation_degrees_back():
    table = rotated_published_table(281.0, 10_000.0)
    entries = dict(table.entries)
    expected = divider_ratio(dict(NOMINAL_RESISTANCES)[0.0], 10_000.0)
    assert entries[(0.0 - 281.0) % 360.0] == pytest.approx(expected)
    assert len(entries) == 16


def test_table_from_measured_marks_infers_in_between_positions_in_parallel():
    ratios = dict(zip(CARDINAL_HEADINGS, [0.2031, 0.2748, 0.3597, 0.427, 0.5182, 0.6093, 0.693, 0.7981]))
    table = table_from_measured_marks([(h, [r] * 5) for h, r in ratios.items()])
    entries = dict(table.entries)
    assert len(entries) == 16
    for heading, ratio in ratios.items():
        assert entries[heading] == pytest.approx(ratio)
        neighbour = ratios[(heading + 45.0) % 360.0]
        assert entries[heading + 22.5] == pytest.approx(between_ratio(ratio, neighbour))


def test_an_exact_tie_goes_to_the_newest_capture():
    # NE read 90 degrees wrong, then right, with equally many readings each time.
    wrong = mark_evidence(45.0, [published(45.0 + 180.0)] * 40)
    right = mark_evidence(45.0, [published(45.0 + 270.0)] * 40)
    others = [mark_evidence(h, samples_for(h, 270.0)) for h in CARDINAL_HEADINGS if h != 45.0]

    def centre(item):
        marks = rotation_estimate([item, *others]).marks
        return next(m.centre for m in marks if m.heading == 45.0)

    assert centre(wrong.merged(right)) == pytest.approx(270.0)
    assert centre(right.merged(wrong)) == pytest.approx(180.0)
    # More readings still beat recency.
    bigger_wrong = mark_evidence(45.0, [published(45.0 + 180.0)] * 60)
    assert centre(bigger_wrong.merged(right)) == pytest.approx(180.0)


def test_evidence_round_trips_the_newest_capture_and_loads_files_without_it():
    item = mark_evidence(45.0, [published(45.0 + 180.0)] * 5).merged(
        mark_evidence(45.0, [published(45.0 + 270.0)] * 3)
    )
    restored = MarkEvidence.from_dict(45.0, item.to_dict())
    assert restored == item and dict(restored.latest) == {270.0: 3}
    older = item.to_dict()
    del older["latest"]
    assert MarkEvidence.from_dict(45.0, older).latest == ()
    older["latest"] = {"270": -1}
    with pytest.raises(ValueError):
        MarkEvidence.from_dict(45.0, older)
