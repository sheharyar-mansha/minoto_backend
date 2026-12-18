"""Keep tea/coffee interruptions out of the transcript.

Mid-meeting, someone who is not part of the meeting (an OutSider: a voice that
matches no enrolled member) walks in and asks "Would you like tea or coffee?".
That is not meeting content, so it never reaches the transcript, the merged
text or the minutes:

    "Excuse me Sir, there is a guest who wants to meet you."
        -> kept as is (a real message for the meeting)
    "Excuse me Sir, would you like to have tea or coffee?"
        -> the whole statement is dropped
    "Excuse me Sir, there is a guest who wants to meet you. Also I wanted to
     ask if you would like to have a cup of tea or coffee."
        -> only the first sentence is kept

Rules (offline, no AI):
  * Only OutSider statements are checked; members' own talk is never touched.
  * Each statement is split into sentences (and "…, and/also …" clauses). A
    sentence that offers or serves a drink/snack is removed.
  * If what is left is only politeness ("Excuse me, sir."), the statement goes.
  * A short answer right after a removed offer ("Yes please, two teas",
    "No thanks") is removed too, from anyone, so the transcript doesn't answer
    a question that isn't there.

Switch: ``settings.DROP_REFRESHMENT_CHATTER``.
"""

from __future__ import annotations

import re

__all__ = ["drop_refreshment_chatter", "is_refreshment_offer"]

# Drinks and snacks someone brings into a meeting (English + Roman Urdu).
_REFRESHMENT = re.compile(
    r"\b(?:teas?|coffees?|chai|chae|chaye|chay|cha|kehwa|kahwa|qehwa|doodh\s*pati|"
    r"cappuccinos?|lattes?|espressos?|green\s+tea|water|paani|pani|juices?|"
    r"cold\s*drinks?|soft\s*drinks?|sodas?|cokes?|pepsi|sprite|lassi|milk|sugar|cream|cups?|mugs?|kettle|"
    r"biscuits?|cookies?|snacks?|samosas?|sandwich(?:es)?|refreshments?|"
    r"something\s+to\s+(?:drink|eat)|anything\s+to\s+(?:drink|eat)|kuch\s+(?:piyen|pienge|lenge|khayen))\b",
    re.IGNORECASE,
)

# Offering / serving it.
_OFFER = re.compile(
    r"\b(?:would\s+(?:you|anyone|anybody)|do\s+you\s+(?:want|need|like)|does\s+(?:anyone|anybody)|"
    r"(?:can|could|shall|should|may)\s+i\s+(?:get|bring|offer|make|serve)|"
    r"i(?:'ll|\s+will)\s+(?:get|bring|make)|anyone\s+(?:want|for)|anybody\s+(?:want|for)|"
    r"wanted\s+to\s+ask|is\s+ready|are\s+ready|here\s+is|here's|here\s+are|your\s+(?:tea|coffee|chai)|"
    r"for\s+you|lenge|lein\s*ge|loge|piyenge|pienge|piyen|laun|laaun|le\s+aaun|le\s+aun|lao|chahiye)\b",
    re.IGNORECASE,
)

# Only politeness, nothing else ("Excuse me, sir.").
_FILLER_WORDS = {
    "excuse", "me", "sir", "madam", "maam", "ma'am", "sorry", "to", "interrupt",
    "hello", "hi", "salam", "salaam", "assalam", "assalamu", "o", "alaikum", "alaykum",
    "aoa", "ji", "jee", "please", "um", "uh", "so", "and", "also", "everyone", "all",
}

# A short answer to the offer ("Yes please", "No thanks", "Two for me").
_REPLY_WORDS = {
    "yes", "yeah", "yep", "sure", "ok", "okay", "no", "nope", "not", "now", "thanks",
    "thank", "you", "please", "later", "maybe", "one", "two", "three", "for", "me",
    "us", "too", "same", "both", "fine", "good", "great", "just", "with", "without",
    "sugar", "black", "han", "haan", "haa", "ji", "jee", "nahi", "nahin", "shukriya",
    "bas", "theek", "hai", "le", "aao", "aaen", "sir", "a", "an", "the", "cup", "of",
    "cups", "i'm", "im", "i", "am", "we're", "we", "are", "would", "like", "love",
}
_REPLY_MAX_WORDS = 10
_REPLY_WINDOW_SEC = 20.0
_REPLY_MAX_STATEMENTS = 3
_FILLER_GAP_SEC = 5.0

_SENTENCE_END = re.compile(r"[.!?][\"'”’)\]]*$")
_WORD = re.compile(r"[a-z']+")


def _tokens(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def is_refreshment_offer(sentence: str, *, short_words: int = 12) -> bool:
    """A sentence offering/serving a drink or snack ("Would you like tea?", "Sir, your chai")."""
    if not _REFRESHMENT.search(sentence):
        return False
    return bool(_OFFER.search(sentence)) or len(_tokens(sentence)) <= short_words


def _is_only_filler(text: str) -> bool:
    toks = _tokens(text)
    return all(t in _FILLER_WORDS for t in toks)


def _is_reply(sentence: str) -> bool:
    toks = _tokens(sentence)
    if not toks or len(toks) > _REPLY_MAX_WORDS:
        return False
    if _REFRESHMENT.search(sentence):
        return True
    return all(t in _REPLY_WORDS for t in toks)


# --- splitting a statement into sentences / clauses, on its words -----------------

def _word_list(seg: dict) -> list[dict]:
    words = seg.get("words") or []
    if words:
        return [dict(w) for w in words]
    # No word timings: fake evenly spread words so the same code works.
    toks = seg["text"].split()
    if not toks:
        return []
    span = max(float(seg["end"]) - float(seg["start"]), 0.0) / len(toks)
    return [
        {"word": t, "start": seg["start"] + i * span, "end": seg["start"] + (i + 1) * span}
        for i, t in enumerate(toks)
    ]


def _split(words: list[dict]) -> list[list[dict]]:
    """Sentences, each further cut at "…, and …" / "…, also …" / "… also …" clauses."""
    parts: list[list[dict]] = []
    cur: list[dict] = []
    for i, w in enumerate(words):
        tok = w["word"].strip()
        low = tok.lower().strip(".,!?")
        prev = cur[-1]["word"].strip() if cur else ""
        new_clause = cur and (
            low == "also"
            or (low in {"and", "plus"} and prev.endswith(","))
        )
        if new_clause:
            parts.append(cur)
            cur = []
        cur.append(w)
        if _SENTENCE_END.search(tok):
            parts.append(cur)
            cur = []
    if cur:
        parts.append(cur)
    return parts


def _text(words: list[dict]) -> str:
    return " ".join(" ".join(w["word"].strip() for w in words).split()).strip()


def _close_sentence(words: list[dict]) -> list[dict]:
    """End the kept text cleanly: "…meet you," -> "…meet you."."""
    if not words:
        return words
    last = dict(words[-1])
    tok = last["word"].rstrip()
    if not _SENTENCE_END.search(tok):
        last["word"] = tok.rstrip(",;:-") + "."
    return words[:-1] + [last]


def _apply(seg: dict, kept_parts: list[list[dict]], had_words: bool) -> dict | None:
    kept = [w for part in kept_parts for w in part]
    if not kept or _is_only_filler(_text(kept)):
        return None
    kept = _close_sentence(kept)
    out = dict(seg)
    out["text"] = _text(kept)
    out["start"] = kept[0]["start"]
    out["end"] = kept[-1]["end"]
    out["words"] = kept if had_words else seg.get("words") or []
    if not had_words:
        out["start"], out["end"] = seg["start"], seg["end"]
    return out


def drop_refreshment_chatter(segments: list[dict]) -> tuple[list[dict], int]:
    """Remove tea/coffee offers by OutSiders (and the quick answers to them).

    ``segments`` are resolved statements in time order (``match_status`` is
    "unknown" for an OutSider). Returns the statements to keep, trimmed where
    only part of a statement was an offer, and how many sentences were removed.
    """
    kept: list[dict] = []
    removed = 0
    reply_until: float | None = None  # answers to an offer are dropped until this time
    replies_left = 0

    for seg in segments:
        outsider = seg.get("match_status") != "matched"
        catch_reply = reply_until is not None and replies_left > 0 and float(seg["start"]) <= reply_until
        if not outsider and not catch_reply:
            reply_until = None
            kept.append(seg)
            continue

        had_words = bool(seg.get("words"))
        parts = _split(_word_list(seg))
        keep_parts: list[list[dict]] = []
        dropped_offer = False
        answering = catch_reply
        for part in parts:
            sentence = _text(part)
            if outsider and is_refreshment_offer(sentence):
                dropped_offer = True
                # "Sorry to interrupt." just before the offer goes with it.
                while keep_parts and _is_only_filler(_text(keep_parts[-1])):
                    keep_parts.pop()
                    removed += 1
                answering = True  # "Yes, please." right after it is an answer
                removed += 1
                continue
            if answering and _is_reply(sentence):
                removed += 1
                continue
            answering = False
            keep_parts.append(part)

        if catch_reply:
            replies_left -= 1
        if dropped_offer:
            # "Excuse me, sir." said as its own line just before the offer goes too.
            if (
                kept
                and kept[-1].get("match_status") != "matched"
                and kept[-1].get("speaker_label") == seg.get("speaker_label")
                and float(seg["start"]) - float(kept[-1]["end"]) <= _FILLER_GAP_SEC
                and _is_only_filler(kept[-1]["text"])
            ):
                kept.pop()
                removed += 1
            reply_until = float(seg["end"]) + _REPLY_WINDOW_SEC
            replies_left = _REPLY_MAX_STATEMENTS
        elif keep_parts and not outsider:
            reply_until = None  # real talk resumed: stop treating lines as answers

        if len(keep_parts) == len(parts):
            kept.append(seg)
            continue
        trimmed = _apply(seg, keep_parts, had_words)
        if trimmed is not None:
            kept.append(trimmed)
    return kept, removed
