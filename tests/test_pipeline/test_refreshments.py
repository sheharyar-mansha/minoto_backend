"""Tea/coffee interruptions by OutSiders are tagged as side talk (is_chatter)."""

import pytest

from pipeline.refreshments import is_refreshment_offer, mark_refreshment_chatter


def drop_refreshment_chatter(segs):
    """What the transcript shows with side talk hidden, and how many sentences were tagged."""
    marked, tagged = mark_refreshment_chatter(segs)
    return [s for s in marked if not s["is_chatter"]], tagged


def seg(text, start, *, who="outsider", words=True):
    toks = text.split()
    ws = [{"word": t, "start": start + i * 0.4, "end": start + i * 0.4 + 0.35} for i, t in enumerate(toks)]
    matched = who != "outsider"
    return {
        "speaker_label": who if matched else "SPEAKER_09",
        "label_name": who.title() if matched else "OutSider 1",
        "match_status": "matched" if matched else "unknown",
        "text": text,
        "start": ws[0]["start"],
        "end": ws[-1]["end"],
        "words": ws if words else [],
    }


def texts(segs):
    return [s["text"] for s in segs]


# --- the three cases from the brief --------------------------------------------

def test_case1_real_message_is_kept():
    s = seg("Excuse me Sir, there is a guest who wants to meet you.", 10)
    kept, removed = drop_refreshment_chatter([s])
    assert texts(kept) == ["Excuse me Sir, there is a guest who wants to meet you."]
    assert removed == 0


def test_case2_tea_offer_is_dropped_entirely():
    kept, removed = drop_refreshment_chatter([seg("Excuse me Sir, would you like to have tea or coffee?", 10)])
    assert kept == []
    assert removed == 1


def test_case3_only_the_real_message_is_kept():
    s = seg(
        "Excuse me Sir, there is a guest who wants to meet you. "
        "Also i wanted to ask if you would like to have a cup of tea or coffee.",
        10,
    )
    kept, _ = drop_refreshment_chatter([s])
    assert texts(kept) == ["Excuse me Sir, there is a guest who wants to meet you."]
    # Timing shrinks to the kept words, so tap-to-play plays only that part.
    assert kept[0]["end"] < s["end"]
    assert len(kept[0]["words"]) == 12


# --- variations ------------------------------------------------------------------

def test_same_sentence_with_and_clause():
    s = seg("Sir, there is a guest waiting for you, and would you like some tea?", 0)
    kept, _ = drop_refreshment_chatter([s])
    assert texts(kept) == ["Sir, there is a guest waiting for you."]


def test_excuse_me_split_by_the_speech_model_goes_too():
    # Same statement split at the full stop.
    kept, _ = drop_refreshment_chatter([seg("Excuse me, sir. Would you like tea?", 0)])
    assert kept == []
    # Or "Excuse me, sir." as its own line just before the offer.
    kept, _ = drop_refreshment_chatter([seg("Excuse me, sir.", 0), seg("Would you like tea or coffee?", 2)])
    assert kept == []


def test_quick_answers_to_the_offer_are_dropped_and_meeting_resumes():
    segs = [
        seg("Let's look at the budget for Q3.", 0, who="ahmed"),
        seg("Sir, chai lenge?", 5),
        seg("Yes please, two teas.", 7, who="ahmed"),
        seg("No thanks.", 9, who="sara"),
        seg("Okay sir.", 10),
        seg("So the budget is twelve lakh.", 12, who="ahmed"),
    ]
    kept, removed = drop_refreshment_chatter(segs)
    assert texts(kept) == ["Let's look at the budget for Q3.", "So the budget is twelve lakh."]
    assert removed == 4


def test_answer_with_real_talk_keeps_the_real_talk():
    segs = [seg("Would anyone like coffee?", 0), seg("No thanks. Let's continue with the roadmap.", 2, who="ahmed")]
    kept, _ = drop_refreshment_chatter(segs)
    assert texts(kept) == ["Let's continue with the roadmap."]


def test_members_talking_about_tea_are_never_touched():
    segs = [seg("Would you like tea or coffee?", 0, who="ahmed"), seg("The tea stall budget is approved.", 3, who="sara")]
    kept, removed = drop_refreshment_chatter(segs)
    assert texts(kept) == texts(segs)
    assert removed == 0


def test_short_member_reply_long_after_the_offer_is_kept():
    segs = [seg("Would you like tea?", 0), seg("Yes.", 60, who="ahmed")]
    kept, _ = drop_refreshment_chatter(segs)
    assert texts(kept) == ["Yes."]


def test_works_without_word_timings():
    s = seg(
        "Excuse me Sir, there is a guest who wants to meet you. Would you like tea?", 0, words=False
    )
    kept, _ = drop_refreshment_chatter([s])
    assert texts(kept) == ["Excuse me Sir, there is a guest who wants to meet you."]
    assert kept[0]["words"] == []


@pytest.mark.parametrize(
    "sentence, expected",
    [
        ("Would you like to have tea or coffee?", True),
        ("Sir, your chai.", True),
        ("Should I bring some water for everyone?", True),
        ("Sir chai lenge ya coffee?", True),
        ("Tea is ready in the conference room.", True),
        ("There is a guest who wants to meet you.", False),
        ("The water supply project is delayed because the contractor has not sent the revised estimate yet.", False),
    ],
)
def test_offer_detection(sentence, expected):
    assert is_refreshment_offer(sentence) is expected


def test_answers_inside_the_same_statement_go_with_the_offer():
    # Far-field audio can lump several voices into one statement.
    s = seg(
        "I'll only refresh the task list. Sorry to interrupt. Anyone want tea? "
        "Yes, please. Milk, no sugar. Same for me. Thanks. Okay, where were we?",
        0,
    )
    kept, _ = drop_refreshment_chatter([s])
    # Meeting talk either side of the tea break becomes two lines (side talk between).
    assert texts(kept) == ["I'll only refresh the task list.", "Okay, where were we?"]


@pytest.mark.parametrize(
    "sentence, expected",
    [
        ("Would you like some samosas?", True),  # plural from the plain list
        ("Shall I bring two sandwiches?", True),  # "es" plural
        ("Sir, doodhpati lenge?", True),  # phrase without its space
        ("The team is ready for the demo on Friday at the main office.", False),  # "tea" ≠ "team"
    ],
)
def test_plain_word_list_matching(sentence, expected):
    assert is_refreshment_offer(sentence) is expected



# --- tagging (side talk is kept, flagged, and split out of mixed statements) ------

def test_case3_is_split_into_meeting_talk_and_side_talk():
    s = seg(
        "Excuse me Sir, there is a guest who wants to meet you. "
        "Also i wanted to ask if you would like to have a cup of tea or coffee.",
        10,
    )
    marked, _ = mark_refreshment_chatter([s])
    assert [(m["text"], m["is_chatter"]) for m in marked] == [
        ("Excuse me Sir, there is a guest who wants to meet you.", False),
        ("Also i wanted to ask if you would like to have a cup of tea or coffee.", True),
    ]
    # Each piece has its own words and timing, back to back.
    assert marked[0]["end"] <= marked[1]["start"]
    assert marked[1]["end"] == s["end"]
    assert len(marked[0]["words"]) + len(marked[1]["words"]) == len(s["words"])


def test_whole_offer_is_one_tagged_line_and_nothing_is_lost():
    segs = [
        seg("Let's look at the budget.", 0, who="ahmed"),
        seg("Sir, chai lenge?", 3),
        seg("Yes please.", 5, who="ahmed"),
        seg("So the budget is twelve lakh.", 8, who="ahmed"),
    ]
    marked, tagged = mark_refreshment_chatter(segs)
    assert [m["text"] for m in marked] == [x["text"] for x in segs]
    assert [m["is_chatter"] for m in marked] == [False, True, True, False]
    assert tagged == 2


def test_excuse_me_line_before_the_offer_is_tagged():
    marked, _ = mark_refreshment_chatter([seg("Excuse me, sir.", 0), seg("Would you like tea or coffee?", 2)])
    assert [m["is_chatter"] for m in marked] == [True, True]


def test_every_statement_gets_the_flag():
    marked, tagged = mark_refreshment_chatter([seg("Hello team.", 0, who="ahmed")])
    assert marked[0]["is_chatter"] is False
    assert tagged == 0


# --- CHATTER_INCLUDE_MEMBERS: members' own tea offers count too -------------------

def test_member_tea_break_is_tagged_when_members_are_included():
    segs = [
        seg("I'll only refresh the task list.", 0, who="harry"),
        seg("Anyone want tea?", 3, who="harry"),
        seg("Yes, please.", 5, who="roger"),
        seg("Milk, no sugar.", 7, who="roger"),
        seg("There's enough for one cup, I think.", 9, who="ali"),
        seg("Okay, where were we?", 12, who="bella"),
    ]
    marked, _ = mark_refreshment_chatter(segs, include_members=True)
    assert [m["is_chatter"] for m in marked] == [False, True, True, True, True, False]
    # Off: members are never checked.
    marked, tagged = mark_refreshment_chatter(segs, include_members=False)
    assert tagged == 0


def test_members_need_an_offer_phrase_or_a_very_short_line():
    segs = [
        seg("The water project budget is approved.", 0, who="sara"),  # 6 words, no offer
        seg("We need more cups for the expo stand next week.", 5, who="ahmed"),
        seg("Would anyone like coffee?", 60, who="sara"),
    ]
    marked, _ = mark_refreshment_chatter(segs, include_members=True)
    assert [m["is_chatter"] for m in marked] == [False, False, True]
