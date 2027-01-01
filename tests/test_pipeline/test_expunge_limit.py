"""Anti-spam: a person can strike off at most N of OTHER people's statements."""

from pipeline.expunge import apply_expunge_commands


def _seg(label, text, names):
    return {"speaker_label": label, "names": names, "text": text}


def _spam(times):
    """Sara talks, Bilal keeps saying "expunge last statement of Sara"."""
    segs = []
    for k in range(times):
        segs.append(_seg("S", f"Point number {k}.", ["Sara"]))
    for _ in range(times):
        segs.append(_seg("B", "expunge last statement of Sara", ["Bilal"]))
    return segs


def test_third_command_on_someone_else_does_nothing():
    segs = _spam(4)
    apply_expunge_commands(segs, others_limit=2)
    struck = [s["text"] for s in segs if s["is_expunged"]]
    assert struck == ["Point number 2.", "Point number 3."]  # only the two most recent
    assert all(s["is_command"] for s in segs[4:])  # every command still hidden


def test_no_limit_keeps_old_behaviour():
    segs = _spam(4)
    apply_expunge_commands(segs, others_limit=None)
    assert sum(s["is_expunged"] for s in segs) == 4


def test_own_statements_are_never_limited():
    segs = [_seg("S", f"Line {k}.", ["Sara"]) for k in range(4)]
    segs += [_seg("S", "expunge my last statement", ["Sara"]) for _ in range(4)]
    apply_expunge_commands(segs, others_limit=2)
    assert sum(s["is_expunged"] for s in segs) == 4


def test_naming_yourself_counts_as_your_own():
    segs = [_seg("S", f"Line {k}.", ["Sara"]) for k in range(3)]
    segs += [_seg("S", "expunge last statement of Sara", ["Sara"]) for _ in range(3)]
    apply_expunge_commands(segs, others_limit=2)
    assert sum(s["is_expunged"] for s in segs) == 3


def test_limit_is_per_person():
    segs = [_seg("S", f"Line {k}.", ["Sara"]) for k in range(4)]
    segs += [
        _seg("B", "expunge last statement of Sara", ["Bilal"]),
        _seg("B", "expunge last statement of Sara", ["Bilal"]),
        _seg("B", "expunge last statement of Sara", ["Bilal"]),  # over Bilal's limit
        _seg("K", "expunge last statement of Sara", ["Kashf"]),  # Kashf still can
    ]
    apply_expunge_commands(segs, others_limit=2)
    assert [s["text"] for s in segs if s["is_expunged"]] == ["Line 1.", "Line 2.", "Line 3."]


def test_limit_zero_blocks_expunging_others():
    segs = [_seg("S", "Hello.", ["Sara"]), _seg("B", "expunge last statement of Sara", ["Bilal"])]
    apply_expunge_commands(segs, others_limit=0)
    assert segs[0]["is_expunged"] is False and segs[1]["is_command"] is True
