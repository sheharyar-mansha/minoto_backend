"""Spoken "revert the expunge": brings back the last expunged statement."""

from pipeline.expunge import apply_expunge_commands, find_command_word_spans, is_revert_command


def _seg(label, text, names=None):
    return {"speaker_label": label, "names": names or [], "text": text}


def test_revert_phrases():
    for t in [
        "Revert the expunge.",
        "undo the last expunge",
        "Cancel my last expunge please",
        "revert last expunged",
        "Unexpunge.",
        "reverse the explain",  # common mishearing of "expunge"
    ]:
        assert is_revert_command(t), t
    for t in ["cancel the expense report", "let's revert to the old design", "undo that change"]:
        assert not is_revert_command(t), t


def test_revert_brings_back_the_last_expunged_statement():
    segs = [
        _seg("A", "the budget is forty thousand", ["Daniel"]),
        _seg("B", "I can start next week", ["Jessica"]),
        _seg("A", "expunge my last statement", ["Daniel"]),
        _seg("A", "expunge last statement of Jessica", ["Daniel"]),
        _seg("B", "revert the expunge", ["Jessica"]),
    ]
    apply_expunge_commands(segs)
    assert segs[1]["is_expunged"] is False  # Jessica's line came back (last expunge)
    assert segs[0]["is_expunged"] is True   # the earlier expunge still stands
    assert segs[4]["is_command"] is True


def test_revert_twice_goes_back_further_and_extra_reverts_do_nothing():
    segs = [
        _seg("A", "one", ["Daniel"]),
        _seg("A", "expunge my last statement", ["Daniel"]),
        _seg("B", "two", ["Jessica"]),
        _seg("B", "expunge my last statement", ["Jessica"]),
        _seg("A", "undo the last expunge", ["Daniel"]),
        _seg("A", "undo the last expunge", ["Daniel"]),
        _seg("A", "undo the last expunge", ["Daniel"]),
    ]
    apply_expunge_commands(segs)
    assert segs[0]["is_expunged"] is False and segs[2]["is_expunged"] is False
    assert all(s["is_command"] for s in segs[4:])


def test_revert_with_nothing_expunged_is_hidden_but_harmless():
    segs = [_seg("A", "hello", ["Daniel"]), _seg("A", "revert the expunge", ["Daniel"])]
    apply_expunge_commands(segs)
    assert segs[0]["is_expunged"] is False and segs[1]["is_command"] is True


def test_switch_off_keeps_revert_as_normal_talk():
    segs = [
        _seg("A", "one", ["Daniel"]),
        _seg("A", "expunge my last statement", ["Daniel"]),
        _seg("A", "revert the expunge", ["Daniel"]),
    ]
    apply_expunge_commands(segs, allow_revert=False)
    assert segs[0]["is_expunged"] is True
    assert segs[2]["is_command"] is False


def test_revert_command_words_stay_in_one_segment():
    words = [{"word": w} for w in "okay undo the last expunge thanks".split()]
    assert find_command_word_spans(words) == [(1, 5)]
