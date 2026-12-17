"""Unit tests for "remind us of this …" (meeting time capsule)."""

from datetime import datetime

import pytest

from pipeline.assemble import group_words_into_segments
from pipeline.reminders import (
    detect_reminder_commands,
    find_reminder_word_spans,
    is_reminder_command,
    resolve_when,
)

SAID = datetime(2026, 12, 17, 15, 12, 40)  # Thursday 17 Dec, 3:12 pm


@pytest.mark.parametrize(
    "words, expected",
    [
        # date + time -> exactly then
        ("on 23rd Dec at 10 am", datetime(2026, 12, 23, 10, 0)),
        ("at 10 am on December 23", datetime(2026, 12, 23, 10, 0)),
        # date only -> that date at the meeting time
        ("on 23rd Dec", datetime(2026, 12, 23, 15, 12)),
        ("on the twenty third of december", datetime(2026, 12, 23, 15, 12)),
        # time only -> today if still to come, otherwise tomorrow
        ("at 5 pm", datetime(2026, 12, 17, 17, 0)),
        ("at 9 am", datetime(2026, 12, 18, 9, 0)),
        ("at 3 pm", datetime(2026, 12, 18, 15, 0)),  # 3:00 already passed at 3:12
        ("at five thirty pm", datetime(2026, 12, 17, 17, 30)),
        ("at 5", datetime(2026, 12, 17, 17, 0)),  # no am/pm: 1-6 -> pm
        ("at noon", datetime(2026, 12, 18, 12, 0)),
        # relative days -> that day at the meeting time
        ("tomorrow", datetime(2026, 12, 18, 15, 12)),
        ("next Monday", datetime(2026, 12, 21, 15, 12)),
        ("on Thursday", datetime(2026, 12, 24, 15, 12)),  # never today
        ("in 3 months", datetime(2027, 3, 17, 15, 12)),
        ("in two weeks", datetime(2026, 12, 31, 15, 12)),
        ("in a month at 11 am", datetime(2027, 1, 17, 11, 0)),
        # a date already passed this year -> next year
        ("on 5th Dec", datetime(2027, 12, 5, 15, 12)),
        # nothing usable
        ("sometime", None),
        ("", None),
    ],
)
def test_resolve_when(words, expected):
    assert resolve_when(words, SAID) == expected


def test_trigger_phrases():
    for t in [
        "Remind us of this on 23rd Dec.",
        "remind me about this tomorrow",
        "Please remind everyone of that in 3 months",
        "Remind the team about it next Monday.",
    ]:
        assert is_reminder_command(t), t
    for t in ["remind me to buy milk", "this reminds us of the old menu", "remind him later"]:
        assert not is_reminder_command(t), t


def _seg(text, start, **kw):
    return {"text": text, "start": start, "label_name": "Sara", **kw}


def test_detect_targets_previous_line_and_uses_moment_said():
    segs = [
        _seg("The main menu will be done next week.", 600),
        _seg("Remind us of this on 23rd Dec.", 720),  # 12 min in
    ]
    (a,) = detect_reminder_commands(segs, datetime(2026, 12, 17, 15, 0))
    assert segs[1]["is_command"] is True and not segs[0].get("is_command")
    assert a.target_index == 0 and a.segment_index == 1
    assert a.said_at == datetime(2026, 12, 17, 15, 12)
    assert a.fire_at == datetime(2026, 12, 23, 15, 12)


def test_skips_commands_and_expunged_when_finding_this():
    segs = [
        _seg("Ship it on Friday.", 10),
        _seg("Something rude.", 20, is_expunged=True),
        _seg("Keep me away from Ahmed.", 30, is_command=True),
        _seg("Remind us of this tomorrow.", 40),
    ]
    (a,) = detect_reminder_commands(segs, datetime(2026, 12, 17, 15, 0))
    assert a.target_index == 0


def test_no_time_and_expunged_command():
    segs = [_seg("x", 0), _seg("Remind us of this sometime.", 5)]
    (a,) = detect_reminder_commands(segs, datetime(2026, 12, 17, 15, 0))
    assert a.fire_at is None
    segs = [_seg("x", 0), _seg("Remind us of this tomorrow.", 5, is_expunged=True)]
    assert detect_reminder_commands(segs, datetime(2026, 12, 17, 15, 0)) == []


def _words(text, label="A", t0=0.0):
    out = []
    for i, w in enumerate(text.split()):
        out.append({"word": w, "start": t0 + i * 0.35, "end": t0 + i * 0.35 + 0.3, "label": label})
    return out


def test_span_runs_to_end_of_sentence():
    words = _words("Done. Remind us of this on 23rd Dec at 10 am. Next.")
    (a, b), = find_reminder_word_spans(words)
    assert " ".join(w["word"] for w in words[a:b]) == "Remind us of this on 23rd Dec at 10 am."


def test_assembler_keeps_command_with_its_date():
    words = _words("Remind us of this", "A") + _words("on 23rd Dec.", "B", t0=4 * 0.35)
    segs = group_words_into_segments(words)
    assert any(s["text"].strip() == "Remind us of this on 23rd Dec." for s in segs)
