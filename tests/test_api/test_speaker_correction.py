"""Pure tests for choosing which statements a speaker correction relabels."""

from types import SimpleNamespace as S

from services.speaker_correction import display_name, segments_to_relabel


def _seg(i, contact, label, cmd=False):
    return S(id=i, matched_contact_id=contact, label_name=label, is_command=cmd)


SEGS = [
    _seg("1", "jawad", "Jawad"),
    _seg("2", "shery", "Sherry"),
    _seg("3", "jawad", "Jawad"),
    _seg("4", None, "Speaker 2"),
    _seg("5", None, "Speaker 2"),
    _seg("6", None, "Unknown speaker"),
    _seg("7", "jawad", "Jawad", cmd=True),  # "expunge…" command, never relabelled
]


def ids(xs):
    return [x.id for x in xs]


def test_single_statement_only_by_default():
    assert ids(segments_to_relabel(SEGS, SEGS[0], apply_to_matching=False)) == ["1"]


def test_apply_to_matching_contact_skips_commands():
    assert ids(segments_to_relabel(SEGS, SEGS[0], apply_to_matching=True)) == ["1", "3"]


def test_apply_to_matching_unidentified_uses_the_label():
    assert ids(segments_to_relabel(SEGS, SEGS[3], apply_to_matching=True)) == ["4", "5"]


def test_display_name_prefers_spoken_name():
    assert display_name(S(spoken_name="Sherry", name="Shery")) == "Sherry"
    assert display_name(S(spoken_name=None, name="Shery")) == "Shery"
