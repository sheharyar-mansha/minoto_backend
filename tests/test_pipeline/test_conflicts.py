"""Unit tests for spoken "keep me out of meetings with X" commands."""

from pipeline.assemble import group_words_into_segments
from pipeline.conflicts import (
    detect_conflict_commands,
    find_conflict_word_spans,
    is_conflict_command,
)
from pipeline.expunge import apply_expunge_commands

PEOPLE = {"c-sara": ["Sara", "Sara Khan"], "c-ahmed": ["Ahmed", "Ahmed Ali"], "c-dan": ["Daniel", "Daniel"]}


def _seg(contact_id, text):
    return {"contact_id": contact_id, "speaker_label": contact_id, "names": PEOPLE.get(contact_id, []), "text": text}


def test_recognises_every_phrase_and_mishearing_style():
    for text in [
        "I don't want to be in a meeting with Ahmed.",
        "I do not want to be part of any meeting with Ahmed",
        "i really dont want to attend meetings with ahmed",
        "I won't attend meetings with Ahmed.",
        "I will not join a meeting with Ahmed",
        "Don't put me in a meeting with Ahmed.",
        "Never invite me to meetings with Ahmed",
        "Keep me away from Ahmed!",
        "I'm okay to meet with Ahmed again.",
        "I am fine with Ahmed again",
        "I'm OK meeting with Ahmed again",
    ]:
        assert is_conflict_command(text), text
    for text in [
        "I want to be in a meeting with Ahmed",
        "Ahmed, keep the meeting short",
        "I'm okay with the plan",
        "we put the meeting with the client on Friday",
    ]:
        assert not is_conflict_command(text), text


def test_add_marks_command_and_targets_named_participant():
    segs = [_seg("c-sara", "the build is broken again"), _seg("c-sara", "Keep me away from Ahmed.")]
    actions = detect_conflict_commands(segs, PEOPLE)
    assert segs[1]["is_command"] is True
    assert not segs[0].get("is_command")
    assert len(actions) == 1
    a = actions[0]
    assert (a.kind, a.said_by_contact_id, a.about_contact_id, a.segment_index) == ("add", "c-sara", "c-ahmed", 1)


def test_first_name_prefix_and_remove():
    segs = [_seg("c-ahmed", "I'm fine with Dan again")]
    actions = detect_conflict_commands(segs, PEOPLE)
    assert actions[0].kind == "remove"
    assert actions[0].about_contact_id == "c-dan"


def test_unknown_target_or_speaker_records_nothing_but_hides_line():
    segs = [_seg("c-sara", "Keep me away from Bilal."), _seg(None, "Keep me away from Ahmed.")]
    actions = detect_conflict_commands(segs, PEOPLE)
    assert actions == []
    assert segs[0]["is_command"] and segs[1]["is_command"]


def test_speaker_cannot_target_themselves():
    segs = [_seg("c-sara", "Don't put me in a meeting with Sara")]
    assert detect_conflict_commands(segs, PEOPLE) == []


def test_expunged_command_is_ignored():
    segs = [
        _seg("c-sara", "Keep me away from Ahmed."),
        _seg("c-sara", "expunge my last statement"),
    ]
    apply_expunge_commands(segs)
    assert detect_conflict_commands(segs, PEOPLE) == []


def _words(text, label="A"):
    out, t = [], 0.0
    for w in text.split():
        out.append({"word": w, "start": t, "end": t + 0.3, "label": label})
        t += 0.35
    return out


def test_spans_include_name_and_again():
    words = _words("Fine. I'm okay to meet with Ahmed again. Next item.")
    (a, b), = find_conflict_word_spans(words)
    assert [w["word"] for w in words[a:b]] == ["I'm", "okay", "to", "meet", "with", "Ahmed", "again."]


def test_assembler_keeps_command_in_one_segment_across_speaker_flip():
    words = _words("Keep me away", "A") + _words("from Ahmed.", "B")
    for i, w in enumerate(words):
        w["start"] = i * 0.35
        w["end"] = w["start"] + 0.3
    segs = group_words_into_segments(words)
    assert any("Keep me away from Ahmed." == s["text"].strip() for s in segs)
