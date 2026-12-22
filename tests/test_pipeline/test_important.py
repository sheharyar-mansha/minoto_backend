"""Spoken "mark … as important" commands."""

from pipeline.expunge import apply_expunge_commands
from pipeline.important import apply_important_commands, find_important_word_spans, is_important_command


def seg(label, text, names=None):
    return {"speaker_label": label, "names": names or [], "label_name": (names or [label])[0], "text": text}


def test_phrases_and_everyday_talk():
    for t in (
        "Mark that as important.",
        "Please flag this as important",
        "mark my last statement as important",
        "Mark my last point as very important.",
        "Mark the last statement of Sara as important",
        "mark the next statement as important",
    ):
        assert is_important_command(t), t
    for t in (
        "It's important that we finish by Friday.",
        "That's important.",
        "This is an important point.",
        "Mark the date in your calendar, it's important.",
        "The most important thing is the budget.",
    ):
        assert not is_important_command(t), t


def test_that_marks_the_statement_before_and_hides_the_command():
    segs = [seg("A", "We ship on the 5th."), seg("B", "Mark that as important.")]
    assert apply_important_commands(segs) == 1
    assert segs[0]["is_important"] and not segs[0].get("is_command")
    assert segs[1]["is_command"] and not segs[1]["is_important"]


def test_my_and_named_pick_the_right_speaker():
    segs = [
        seg("S", "Budget is 40k.", ["Sara Khan"]),
        seg("B", "Fine by me.", ["Bilal"]),
        seg("B", "Mark my last statement as important."),
        seg("B", "Mark the last statement of Sara as important."),
    ]
    assert apply_important_commands(segs) == 2
    assert [s["is_important"] for s in segs] == [True, True, False, False]


def test_next_marks_the_following_statement_skipping_commands():
    segs = [
        seg("A", "Mark the next statement as important."),
        seg("B", "Expunge my last statement."),
        seg("B", "The client meeting moved to Monday."),
    ]
    apply_important_commands(segs)
    assert segs[2]["is_important"] and not segs[1]["is_important"]


def test_unknown_name_marks_nothing_but_hides_the_command():
    segs = [seg("A", "Hello."), seg("A", "Mark the last statement of Zed as important.")]
    assert apply_important_commands(segs) == 0
    assert segs[1]["is_command"] and not segs[0]["is_important"]


def test_expunge_after_it_skips_the_important_command():
    segs = [
        seg("A", "Revenue grew ten percent."),
        seg("A", "Mark that as important."),
        seg("A", "Expunge my last statement."),
    ]
    apply_important_commands(segs)
    apply_expunge_commands(segs)
    # The expunge reaches past the hidden command to the real statement.
    assert segs[0]["is_expunged"] and segs[0]["is_important"]
    assert not segs[1].get("is_expunged")


def test_word_span_keeps_the_command_whole():
    words = [{"word": w} for w in "Okay. Mark the last statement of Sara as important. Thanks".split()]
    assert find_important_word_spans(words) == [(1, 9)]
