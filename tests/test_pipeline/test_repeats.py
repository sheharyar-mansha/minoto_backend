"""A word-for-word repeat by the same speaker right after the original is dropped."""

from pipeline.repeats import drop_repeated_statements, normalise


def seg(who, text, start=0.0):
    return {"speaker_label": who, "label_name": who, "text": text, "start": start, "end": start + 1}


def texts(segs):
    return [f"{s['label_name']}: {s['text']}" for s in segs]


def test_users_example():
    kept, n = drop_repeated_statements([
        seg("Shery", "Hi Guys", 0), seg("Shery", "Hi Guys", 1),
        seg("Ali", "Hi Guys", 2), seg("Hamza", "Hi Shery. Hi Ali", 3),
    ])
    assert n == 1
    assert texts(kept) == ["Shery: Hi Guys", "Ali: Hi Guys", "Hamza: Hi Shery. Hi Ali"]


def test_case_spaces_and_punctuation_are_ignored():
    assert normalise("Hi,  guys!") == normalise("hi guys") == "hi guys"
    kept, n = drop_repeated_statements([seg("Sara", "Hi guys."), seg("Sara", "hi,  GUYS")])
    assert n == 1 and texts(kept) == ["Sara: Hi guys."]


def test_three_in_a_row_keep_one():
    kept, n = drop_repeated_statements([seg("Sara", "Okay")] * 3)
    assert n == 2 and len(kept) == 1


def test_not_back_to_back_or_different_words_stay():
    kept, n = drop_repeated_statements([
        seg("Sara", "Okay"), seg("Ali", "Sure"), seg("Sara", "Okay"),
        seg("Sara", "Okay then"),
    ])
    assert n == 0 and len(kept) == 4


def test_commands_are_never_dropped():
    kept, n = drop_repeated_statements([
        seg("Sara", "Expunge my last statement"), seg("Sara", "Expunge my last statement"),
    ])
    assert n == 0 and len(kept) == 2


def test_empty_text_is_left_alone():
    kept, n = drop_repeated_statements([seg("Sara", ""), seg("Sara", "")])
    assert n == 0 and len(kept) == 2
