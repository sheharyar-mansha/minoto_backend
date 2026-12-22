"""Stitch ASR words and diarized turns into one-speaker transcript segments.

The ASR and diarization run independently, so we reconcile them at the *word*
level: each transcribed word is attributed to the diarized turn it overlaps most
(or, if it overlaps none, the nearest turn by midpoint). Consecutive words sharing
a speaker are then grouped into a single segment. This gives clean speaker turns
even when one ASR segment spans a speaker change.

All functions here are pure (lists/dicts in, lists/dicts out) so they can be
reasoned about and tested without audio.
"""

from __future__ import annotations

import logging
import re

from pipeline.confidential import find_confidential_word_spans
from pipeline.conflicts import find_conflict_word_spans
from pipeline.expunge import find_command_word_spans
from pipeline.important import find_important_word_spans
from pipeline.reminders import find_reminder_word_spans

log = logging.getLogger(__name__)

# A word token ending a sentence (., ! or ?, maybe trailing quote/bracket). Used to
# break a speaker's run into one statement per sentence — so per-statement features
# (spoken "expunge" commands, redaction) act on a single sentence, not on a blob a
# diarizer merged from many turns.
_SENTENCE_END_RE = re.compile(r"[.!?][\"'”’)\]]*$")


def _ends_sentence(token: str) -> bool:
    return bool(_SENTENCE_END_RE.search((token or "").strip()))

__all__ = [
    "flatten_words",
    "assign_words_to_turns",
    "group_words_into_segments",
    "format_merged_text",
    "format_timestamp",
]


def flatten_words(asr_segments: list[dict]) -> list[dict]:
    """Flatten ASR segments into an ordered word stream.

    Each word carries its parent segment's confidence/no_speech so grouped
    segments can report a sensible aggregate confidence. Words without timestamps
    (rare) are skipped.
    """
    words: list[dict] = []
    for seg in asr_segments:
        seg_conf = float(seg.get("confidence") or 0.0)
        for w in seg.get("words") or []:
            if w.get("start") is None or w.get("end") is None:
                continue
            words.append(
                {
                    "word": w["word"],
                    "start": float(w["start"]),
                    "end": float(w["end"]),
                    "probability": float(w.get("probability") or 0.0),
                    "seg_confidence": seg_conf,
                }
            )
    words.sort(key=lambda w: (w["start"], w["end"]))
    return words


def _overlap(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    return max(0.0, min(a_end, b_end) - max(a_start, b_start))


def assign_words_to_turns(words: list[dict], turns: list[dict]) -> list[dict]:
    """Attach ``label`` and ``is_overlap`` to each word from the best-matching turn.

    Best match = maximum temporal overlap; ties/no-overlap fall back to the turn
    whose midpoint is nearest the word's midpoint. With no turns, every word is
    labelled ``None`` (caller treats as a single unknown speaker).
    """
    if not turns:
        for w in words:
            w["label"] = None
            w["is_overlap"] = False
        return words

    for w in words:
        w_mid = (w["start"] + w["end"]) / 2.0
        best_turn = None
        best_overlap = 0.0
        for t in turns:
            ov = _overlap(w["start"], w["end"], t["start"], t["end"])
            if ov > best_overlap:
                best_overlap = ov
                best_turn = t

        if best_turn is None:
            # No overlap with any turn — snap to nearest by midpoint.
            best_turn = min(
                turns,
                key=lambda t: abs(((t["start"] + t["end"]) / 2.0) - w_mid),
            )

        w["label"] = best_turn["speaker_label"]
        w["is_overlap"] = bool(best_turn.get("is_overlap", False))
    return words


# A pause longer than this between consecutive words of the SAME speaker starts a
# new statement. Without it, one speaker's long turn (or several turns a diarizer
# wrongly merged into one speaker) collapses into a single giant segment — which
# breaks per-statement features: a spoken "expunge" command buried in the blob
# would hide/redact the whole thing instead of just one statement.
GAP_SPLIT_SEC = 1.2

# A speaker change starts a new statement only when the new speaker then talks for
# at least this long. Shorter runs are diarization boundary jitter (a word or two
# mislabelled) and stay in the statement, which takes its majority speaker. Without
# this, a quick reply ("Not yet.") with no full stop and no long pause before it
# got swallowed into the previous speaker's sentence.
SPEAKER_SPLIT_MIN_SEC = 0.6


def _sustained_run_starts(words: list[dict], min_sec: float) -> set[int]:
    """Indexes where a run of same-label words of >= ``min_sec`` begins."""
    starts: set[int] = set()
    i = 0
    while i < len(words):
        j = i
        while j + 1 < len(words) and words[j + 1].get("label") == words[i].get("label"):
            j += 1
        if float(words[j]["end"]) - float(words[i]["start"]) >= min_sec:
            starts.add(i)
        i = j + 1
    return starts


def group_words_into_segments(
    words: list[dict],
    max_gap_sec: float = GAP_SPLIT_SEC,
    speaker_split_min_sec: float = SPEAKER_SPLIT_MIN_SEC,
) -> list[dict]:
    """Group a labelled word stream into one-statement segments.

    A new segment starts when any of these is true:
      * the speaker changes AND the new speaker keeps talking for at least
        ``speaker_split_min_sec`` (shorter flips are boundary jitter),
      * a silence gap longer than ``max_gap_sec`` separates two words, or
      * the previous word ended a sentence (., ! or ?).

    Splitting on sentence boundaries keeps one statement per segment even when the
    diarizer merges several turns into one speaker and there are no pauses to split
    on — so a spoken "expunge" command lands in its own one-sentence segment instead
    of hiding/redacting a whole blob.

    Returns ``[{speaker_label, start, end, text, confidence, is_overlap, words}]``.
    """
    # A spoken "expunge …" command must stay in ONE segment even if a speaker or
    # sentence boundary falls inside it, or detection breaks. Mark each word with
    # the command span (if any) it belongs to.
    span_of: list[int | None] = [None] * len(words)
    # Conflict commands ("don't put me in a meeting with X") are kept whole too.
    # …and so are "remind us of this on 23rd Dec" commands (with their date).
    spans = (
        find_command_word_spans(words)
        + find_conflict_word_spans(words)
        + find_reminder_word_spans(words)
        + find_confidential_word_spans(words)  # "off the record", "mark … as confidential"
        + find_important_word_spans(words)  # "mark that as important"
    )
    for sid, (a, b) in enumerate(spans):
        for idx in range(a, b):
            if span_of[idx] is None:
                span_of[idx] = sid

    sustained = _sustained_run_starts(words, speaker_split_min_sec)

    segments: list[dict] = []
    current: dict | None = None
    prev_span: int | None = None

    for idx, w in enumerate(words):
        cur_span = span_of[idx]
        if current is None:
            start_new = True
        elif cur_span is not None or prev_span is not None:
            # Inside or at the edge of a command: split only at span boundaries,
            # never on speaker/sentence/gap, so the command stays whole.
            start_new = cur_span != prev_span
        else:
            gap = w["start"] - current["end"]
            prev_ends_sentence = _ends_sentence(current["words"][-1]["word"])
            # Split on a SUSTAINED speaker change only; a brief flip stays and the
            # statement takes its majority speaker in _finalize.
            # The statement's "floor holder" is the first speaker in it with a
            # sustained run; a short opening flicker never holds the floor.
            speaker_changed = False
            if idx in sustained:
                if not current["floor_firm"]:
                    current["floor"], current["floor_firm"] = w.get("label"), True
                else:
                    speaker_changed = w.get("label") != current["floor"]
            start_new = gap > max_gap_sec or prev_ends_sentence or speaker_changed

        if start_new:
            if current is not None:
                segments.append(_finalize(current))
            current = {
                "start": w["start"],
                "end": w["end"],
                "words": [w],
                "is_overlap": bool(w.get("is_overlap", False)),
                "floor": w.get("label"),
                "floor_firm": idx in sustained,
            }
        else:
            current["end"] = w["end"]
            current["words"].append(w)
            current["is_overlap"] = current["is_overlap"] or bool(w.get("is_overlap", False))
        prev_span = cur_span

    if current is not None:
        segments.append(_finalize(current))
    return segments


def _finalize(seg: dict) -> dict:
    words = seg["words"]
    text = " ".join(w["word"].strip() for w in words).strip()
    # Collapse the double spaces whisper leaves around leading-space word tokens.
    text = " ".join(text.split())
    confs = [w["seg_confidence"] for w in words if w.get("seg_confidence")]
    confidence = sum(confs) / len(confs) if confs else None
    # Attribute the whole statement to the speaker who spoke most of it (by word
    # duration), so a word or two mislabelled by diarization at a boundary can't
    # flip the statement's speaker.
    dur_by_label: dict = {}
    for w in words:
        lab = w.get("label")
        dur_by_label[lab] = dur_by_label.get(lab, 0.0) + max(0.0, float(w["end"]) - float(w["start"]))
    speaker_label = max(dur_by_label, key=dur_by_label.get) if dur_by_label else None
    return {
        "speaker_label": speaker_label,
        "start": float(seg["start"]),
        "end": float(seg["end"]),
        "text": text,
        "confidence": confidence,
        "is_overlap": bool(seg["is_overlap"]),
        "words": words,
    }


def format_timestamp(seconds: float) -> str:
    """Format a second offset as ``mm:ss`` (or ``h:mm:ss`` past an hour)."""
    total = max(0, int(round(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_merged_text(segments: list[dict]) -> str:
    """Render segments as ``[mm:ss] Name: text`` lines.

    Each segment must carry ``start`` (float), ``label_name`` (str) and ``text``.
    """
    lines = []
    for seg in segments:
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        lines.append(f"[{format_timestamp(seg['start'])}] {seg['label_name']}: {text}")
    return "\n".join(lines)
