"""Tests for grouping ASR words into one-speaker statements (pure, no audio)."""

from __future__ import annotations

from pipeline.assemble import group_words_into_segments
from pipeline.expunge import find_command_word_spans


def _w(word, start, end, label, conf=0.9):
    return {
        "word": word,
        "start": start,
        "end": end,
        "label": label,
        "seg_confidence": conf,
        "is_overlap": False,
        "probability": 0.9,
    }


def test_mid_sentence_speaker_flip_uses_majority_not_split():
    # Diarization flips speaker for one word mid-sentence: the statement stays whole
    # and is attributed to whoever spoke most of it (no mid-sentence speaker flip).
    words = [_w("hi", 0.0, 0.5, "A"), _w("there", 0.6, 1.0, "A"), _w("friend", 1.1, 1.5, "B")]
    segs = group_words_into_segments(words)
    assert len(segs) == 1
    assert segs[0]["speaker_label"] == "A"  # A spoke 0.9s vs B 0.4s
    assert segs[0]["text"] == "hi there friend"


def test_adjacent_sentences_each_get_their_majority_speaker():
    words = [
        _w("Okay.", 0.0, 0.6, "A"),
        _w("Sure", 0.8, 1.1, "B"),
        _w("thing.", 1.2, 1.5, "B"),
    ]
    segs = group_words_into_segments(words)
    assert [s["speaker_label"] for s in segs] == ["A", "B"]
    assert [s["text"] for s in segs] == ["Okay.", "Sure thing."]


def test_splits_same_speaker_on_long_gap():
    # Same speaker, but a 2.0s pause between the two words -> two statements.
    words = [_w("first", 0.0, 1.0, "A"), _w("second", 3.0, 3.5, "A")]
    segs = group_words_into_segments(words)
    assert len(segs) == 2
    assert segs[0]["text"] == "first"
    assert segs[1]["text"] == "second"


def test_no_split_on_small_gap():
    # Ordinary within-sentence word spacing must NOT split.
    words = [_w("one", 0.0, 0.4, "A"), _w("two", 0.5, 0.9, "A"), _w("three", 1.0, 1.4, "A")]
    segs = group_words_into_segments(words)
    assert len(segs) == 1
    assert segs[0]["text"] == "one two three"


def test_gap_threshold_is_tunable():
    words = [_w("a", 0.0, 0.5, "A"), _w("b", 1.2, 1.6, "A")]  # 0.7s gap
    assert len(group_words_into_segments(words, max_gap_sec=0.5)) == 2  # 0.7 > 0.5 -> split
    assert len(group_words_into_segments(words, max_gap_sec=1.0)) == 1  # 0.7 < 1.0 -> keep


def test_splits_on_sentence_boundary():
    # Same speaker, no long gap, but two sentences -> two statements.
    words = [_w("Hello.", 0.0, 0.5, "A"), _w("World.", 0.6, 1.0, "A")]
    segs = group_words_into_segments(words)
    assert [s["text"] for s in segs] == ["Hello.", "World."]


def test_isolates_embedded_expunge_command_sentence():
    # The real fix: a blob with a command sentence inside splits so the command is
    # alone (-> only it gets flagged is_command; the rest stays visible).
    words = [
        _w("We", 0.0, 0.2, "A"), _w("shipped", 0.3, 0.6, "A"), _w("it.", 0.7, 0.9, "A"),
        _w("Expunge", 1.0, 1.3, "A"), _w("my", 1.4, 1.5, "A"),
        _w("last", 1.6, 1.8, "A"), _w("statement.", 1.9, 2.2, "A"),
        _w("Moving", 2.3, 2.6, "A"), _w("on.", 2.7, 2.9, "A"),
    ]
    segs = group_words_into_segments(words)
    assert [s["text"] for s in segs] == [
        "We shipped it.",
        "Expunge my last statement.",
        "Moving on.",
    ]


def test_decimal_does_not_split():
    # "3.14" ends in a digit, not sentence punctuation -> no false split.
    words = [_w("version", 0.0, 0.4, "A"), _w("3.14", 0.5, 0.9, "A"), _w("ships.", 1.0, 1.4, "A")]
    segs = group_words_into_segments(words)
    assert len(segs) == 1
    assert segs[0]["text"] == "version 3.14 ships."


def test_command_stays_atomic_across_speaker_change():
    # Diarization dropped a boundary mid-command; it must still be ONE segment so
    # the command is recognised (and hidden) instead of showing as stray text.
    words = [
        _w("Expunge", 0.0, 0.3, "A"),
        _w("last", 0.4, 0.6, "B"),  # <- wrong speaker label mid-command
        _w("statement", 0.7, 0.9, "B"),
        _w("of", 1.0, 1.1, "B"),
        _w("Roger.", 1.2, 1.5, "B"),
        _w("Hello.", 2.0, 2.3, "B"),
    ]
    texts = [s["text"] for s in group_words_into_segments(words)]
    assert "Expunge last statement of Roger." in texts
    assert "Hello." in texts


def test_find_command_word_spans():
    def words_of(sentence):
        return [{"word": tok} for tok in sentence.split()]

    assert find_command_word_spans(words_of("expunge my last statement")) == [(0, 4)]
    # Leading content, then a named command, then trailing content.
    spans = find_command_word_spans(words_of("hello there expunge last statement of Roger. done"))
    assert spans == [(2, 7)]
    assert find_command_word_spans(words_of("no command here at all")) == []


def test_gap_split_applies_to_single_unknown_speaker():
    # ASR-only (label None): a long pause still separates statements, so a spoken
    # "expunge" command lands in its own segment instead of a merged blob.
    words = [
        _w("real", 0.0, 1.0, None),
        _w("statement", 1.1, 2.0, None),
        _w("expunge", 5.0, 5.4, None),
        _w("my", 5.5, 5.7, None),
        _w("last", 5.8, 6.0, None),
        _w("statement", 6.1, 6.5, None),
    ]
    segs = group_words_into_segments(words)
    assert len(segs) == 2
    assert segs[0]["text"] == "real statement"
    assert segs[1]["text"] == "expunge my last statement"


def test_sustained_speaker_change_without_punctuation_splits():
    # B replies with no full stop and only a short pause: a real turn (>= 0.6s),
    # so it must become its own statement instead of being swallowed by A.
    words = [
        _w("we", 0.0, 0.3, "A"), _w("should", 0.35, 0.7, "A"), _w("go", 0.75, 1.0, "A"),
        _w("not", 1.3, 1.6, "B"), _w("yet", 1.65, 2.0, "B"),
    ]
    segs = group_words_into_segments(words)
    assert [s["speaker_label"] for s in segs] == ["A", "B"]
    assert [s["text"] for s in segs] == ["we should go", "not yet"]


def test_brief_speaker_flip_inside_run_does_not_split():
    # A one-word (0.3s) flip to B in the middle of A's run is jitter, not a turn.
    words = [
        _w("we", 0.0, 0.3, "A"), _w("should", 0.35, 0.7, "B"),
        _w("go", 0.75, 1.0, "A"), _w("now", 1.05, 1.4, "A"),
    ]
    segs = group_words_into_segments(words)
    assert len(segs) == 1
    assert segs[0]["speaker_label"] == "A"
