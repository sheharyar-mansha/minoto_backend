"""Tag tea/coffee interruptions as side talk ("chatter").

Mid-meeting, someone who is not part of the meeting (an OutSider: a voice that
matches no enrolled member) walks in and asks "Would you like tea or coffee?".
That is not meeting content. It is kept but tagged ``is_chatter``: never in the
merged text, the minutes or the stats, and the app hides it or shows it
highlighted (its own feature flags):

    "Excuse me Sir, there is a guest who wants to meet you."
        -> meeting talk, as is
    "Excuse me Sir, would you like to have tea or coffee?"
        -> the whole statement is side talk
    "Excuse me Sir, there is a guest who wants to meet you. Also I wanted to
     ask if you would like to have a cup of tea or coffee."
        -> split in two: the guest message (meeting talk) + the offer (side talk)

Rules (offline, no AI):
  * Only OutSider statements are checked; members' own talk is never touched.
  * Each statement is split into sentences (and "…, and/also …" clauses). A
    sentence that offers or serves a drink/snack is side talk.
  * Politeness left on its own ("Excuse me, sir.") is side talk too.
  * A short answer right after an offer ("Yes please, two teas", "No thanks"),
    from anyone, is side talk too.

Switch: ``settings.MARK_REFRESHMENT_CHATTER``. Word lists: config/refreshment_words.py.
"""

from __future__ import annotations

import re

from config import refreshment_words as words

__all__ = ["mark_refreshment_chatter", "is_refreshment_offer"]

# The words live in config/refreshment_words.py (plain lists, easy to edit).


def _phrase(text: str) -> str:
    """One listed word/phrase as a pattern: spaces are flexible ("doodh pati" = "doodhpati")."""
    return r"\s*".join(re.escape(part) for part in text.lower().split())


def _build(phrases: list[str], *, plurals: bool) -> re.Pattern:
    suffix = r"(?:s|es)?" if plurals else ""
    # Longest first, so "green tea" is tried before "tea".
    body = "|".join(_phrase(p) + suffix for p in sorted(set(phrases), key=len, reverse=True) if p.strip())
    return re.compile(r"\b(?:" + body + r")\b", re.IGNORECASE)


# Drinks and snacks someone brings into a meeting (English + Roman Urdu).
_REFRESHMENT = _build(words.DRINKS_AND_SNACKS, plurals=True)
# Offering / serving it.
_OFFER = _build(words.OFFER_PHRASES, plurals=False)
# Only politeness, nothing else ("Excuse me, sir.").
_FILLER_WORDS = {w.lower() for w in words.POLITENESS_WORDS}
# A short answer to the offer ("Yes please", "No thanks", "Two for me").
_REPLY_WORDS = {w.lower() for w in words.ANSWER_WORDS}

_REPLY_MAX_WORDS = 10
_REPLY_WINDOW_SEC = 20.0
_REPLY_MAX_STATEMENTS = 6
_FILLER_GAP_SEC = 5.0
# A sentence naming a drink/snack with no offer phrase still counts as an offer
# when it is this short ("Sir, your chai.", "Milk, no sugar."). Stricter for
# members, who may mention "water" or "cups" in real meeting talk.
_SHORT_WORDS = 12
_MEMBER_SHORT_WORDS = 5

_SENTENCE_END = re.compile(r"[.!?][\"'”’)\]]*$")
_WORD = re.compile(r"[a-z']+")


def _tokens(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def is_refreshment_offer(sentence: str, *, short_words: int = _SHORT_WORDS) -> bool:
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


def _piece(seg: dict, parts: list[list[dict]], had_words: bool, chatter: bool) -> dict:
    words = [w for part in parts for w in part]
    if not chatter:
        words = _close_sentence(words)  # "…waiting for you," -> "…waiting for you."
    out = dict(seg)
    out["text"] = _text(words)
    out["start"] = words[0]["start"]
    out["end"] = words[-1]["end"]
    out["words"] = words if had_words else []
    out["is_chatter"] = chatter
    return out


def mark_refreshment_chatter(
    segments: list[dict], *, include_members: bool = False
) -> tuple[list[dict], int]:
    """Tag tea/coffee offers by OutSiders (and the quick answers to them) as side talk.

    ``segments`` are resolved statements in time order (``match_status`` is
    "unknown" for an OutSider). Returns a new list where every statement has
    ``is_chatter``; a statement that is only partly side talk is split into
    pieces (in order, each with its own words and timing). Also returns how
    many sentences were tagged.

    ``include_members`` (``settings.CHATTER_INCLUDE_MEMBERS``): members' own
    lines are checked for tea/coffee offers too ("Anyone want tea?"), with a
    stricter rule than for OutSiders (an offer phrase, or a very short line).
    """
    out: list[dict] = []
    tagged = 0
    reply_until: float | None = None  # answers to an offer are tagged until this time
    replies_left = 0

    for seg in segments:
        outsider = seg.get("match_status") != "matched"
        checked = outsider or include_members  # may this line contain an offer?
        short_words = _SHORT_WORDS if outsider else _MEMBER_SHORT_WORDS
        catch_reply = reply_until is not None and replies_left > 0 and float(seg["start"]) <= reply_until
        if not checked and not catch_reply:
            reply_until = None
            out.append({**seg, "is_chatter": False})
            continue

        had_words = bool(seg.get("words"))
        parts = _split(_word_list(seg))
        flags: list[bool] = []  # True = side talk, one per part
        found_offer = False
        answering = catch_reply
        for part in parts:
            sentence = _text(part)
            if checked and is_refreshment_offer(sentence, short_words=short_words):
                found_offer = True
                # "Sorry to interrupt." just before the offer goes with it.
                i = len(flags) - 1
                while i >= 0 and not flags[i] and _is_only_filler(_text(parts[i])):
                    flags[i] = True
                    i -= 1
                answering = True  # "Yes, please." right after it is an answer
                flags.append(True)
                continue
            if answering and _is_reply(sentence):
                flags.append(True)
                continue
            answering = False
            flags.append(False)

        # Only politeness left ("Excuse me, sir.")? Then all of it is side talk.
        if any(flags):
            rest = [w for part, f in zip(parts, flags) if not f for w in part]
            if rest and _is_only_filler(_text(rest)):
                flags = [True] * len(parts)
        tagged += sum(flags)

        if catch_reply:
            replies_left -= 1
        if found_offer:
            # "Excuse me, sir." said as its own line just before the offer goes too.
            prev = out[-1] if out else None
            if (
                prev is not None
                and not prev["is_chatter"]
                and (include_members or prev.get("match_status") != "matched")
                and prev.get("speaker_label") == seg.get("speaker_label")
                and float(seg["start"]) - float(prev["end"]) <= _FILLER_GAP_SEC
                and _is_only_filler(prev["text"])
            ):
                prev["is_chatter"] = True
                tagged += 1
            reply_until = float(seg["end"]) + _REPLY_WINDOW_SEC
            replies_left = _REPLY_MAX_STATEMENTS
        elif not all(flags) and (include_members or not outsider):
            reply_until = None  # real talk resumed: stop treating lines as answers

        if not any(flags) or all(flags):
            out.append({**seg, "is_chatter": bool(flags) and all(flags)})
            continue
        # Mixed: split into runs of side talk / meeting talk.
        run: list[list[dict]] = [parts[0]]
        for part, flag, prev_flag in zip(parts[1:], flags[1:], flags):
            if flag == prev_flag:
                run.append(part)
                continue
            out.append(_piece(seg, run, had_words, prev_flag))
            run = [part]
        out.append(_piece(seg, run, had_words, flags[-1]))
    return out, tagged
