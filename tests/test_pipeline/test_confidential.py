"""Spoken confidential commands ("off the record" …) — detection and splitting."""

import pytest

from pipeline.assemble import group_words_into_segments
from pipeline.confidential import (
    apply_confidential_commands,
    find_confidential_word_spans,
    is_confidential_command,
)


def seg(text, start, who="ahmed"):
    toks = text.split()
    ws = [{"word": t, "start": start + i * 0.4, "end": start + i * 0.4 + 0.35} for i, t in enumerate(toks)]
    return {
        "text": text, "start": ws[0]["start"], "end": ws[-1]["end"], "words": ws,
        "speaker_label": who, "label_name": who.title(), "names": [who.title()],
    }


def view(out):
    return [("cmd" if p.get("is_command") else "conf" if p["is_confidential"] else "pub", p["text"]) for p in out]


def test_off_the_record_until_back_on_the_record():
    out, n = apply_confidential_commands([
        seg("Let's start.", 0),
        seg("Off the record, the bonus is five million.", 2, "sara"),
        seg("Nobody else knows.", 6),
        seg("Back on the record.", 9, "sara"),
        seg("Next item is the budget.", 12),
    ])
    assert view(out) == [
        ("pub", "Let's start."),
        ("cmd", "Off the record,"),
        ("conf", "the bonus is five million."),
        ("conf", "Nobody else knows."),
        ("cmd", "Back on the record."),
        ("pub", "Next item is the budget."),
    ]
    assert n == 2
    # Pieces keep their own timing.
    assert out[2]["start"] > out[1]["start"] and out[2]["end"] == out[1 + 1]["end"]


def test_no_end_command_lasts_to_the_end():
    out, _ = apply_confidential_commands([seg("This is confidential. We are buying company X.", 0), seg("It closes Friday.", 5, "sara")])
    assert view(out) == [("cmd", "This is confidential."), ("conf", "We are buying company X."), ("conf", "It closes Friday.")]


@pytest.mark.parametrize("command", ["Start confidential.", "Going confidential now.", "Confidential from here on."])
def test_other_start_phrases(command):
    out, _ = apply_confidential_commands([seg(command, 0), seg("Secret plan.", 3), seg("End confidential.", 5), seg("Public.", 7)])
    assert [k for k, _ in view(out)][-3:] == ["conf", "cmd", "pub"]


def test_mark_my_last_statement():
    out, _ = apply_confidential_commands([
        seg("My salary is two lakh.", 0, "bilal"),
        seg("Sara said hi.", 2, "sara"),
        seg("Mark my last statement as confidential.", 4, "bilal"),
    ])
    assert view(out) == [("conf", "My salary is two lakh."), ("pub", "Sara said hi."), ("cmd", "Mark my last statement as confidential.")]


def test_mark_named_statement():
    out, _ = apply_confidential_commands([
        seg("The client is leaving us.", 0, "sara"),
        seg("Hmm.", 3, "bilal"),
        seg("Mark the last statement of Sara as confidential.", 4, "ahmed"),
    ])
    assert view(out)[0] == ("conf", "The client is leaving us.")
    assert view(out)[1] == ("pub", "Hmm.")


def test_that_was_confidential_marks_the_statement_before():
    out, _ = apply_confidential_commands([seg("The password is tiger.", 0, "sara"), seg("That's confidential.", 3), seg("Moving on.", 5)])
    assert view(out) == [("conf", "The password is tiger."), ("cmd", "That's confidential."), ("pub", "Moving on.")]


def test_ordinary_talk_is_untouched():
    segs = [seg("We keep the client list confidential by policy.", 0), seg("The record shows growth.", 3)]
    out, n = apply_confidential_commands(segs)
    assert n == 0 and all(not p["is_confidential"] and not p.get("is_command") for p in out)
    assert not is_confidential_command("We keep the client list confidential by policy.")


def test_assembler_keeps_a_command_whole():
    words = [
        {"word": w, "start": i * 0.4, "end": i * 0.4 + 0.35, "speaker": "A" if i < 3 else "B"}
        for i, w in enumerate("Mark my last. statement as confidential. Okay.".split())
    ]
    assert find_confidential_word_spans(words) == [(0, 6)]
    texts = [s["text"] for s in group_words_into_segments(words)]
    assert "Mark my last. statement as confidential." in texts
