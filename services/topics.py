"""Recurring topics across meetings (Archive → "Recurring topics").

Fully offline keyword extraction, no AI: for each meeting, collect the
meaningful words and two-word phrases its transcript uses (stop-words, filler
and people's names removed), then rank the terms that show up in the most
meetings. Two-word phrases ("navigation mesh") are preferred over the single
words inside them ("navigation", "mesh") when they cover the same meetings.

Pure functions over plain rows so it can be unit-tested without a DB.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime

# Common English words + meeting filler that never make a topic on their own.
STOPWORDS = frozenset(
    """
    a about above after again against all almost also although always am among an and another any anybody
    anyone anything anyway are around as at away back be became because become been before being below
    best better between both bro but by can cannot could did do does doing done don down during each
    either else enough even ever every everyone everything exactly fine first for from further get gets
    getting give go goes going gone good got great guys had has have having he her here hers herself him
    himself his how however i if in instead into is it its itself just keep kind know last least less let
    like likely little lot lots made make makes making many may maybe me might mine more most much must my
    myself need needs never new next no nobody none nor not nothing now of off often oh ok okay on once one
    only or other others our ours ourselves out over own perfect please pretty probably put quite rather
    really right said same say says see seem seems seriously she should since so some somebody someone
    something sometime sometimes soon still such sure take than thank thanks that the their theirs them
    themselves then there these they thing things think this those though through to today together too
    took toward try two under until up upon us use used very want wanted wants was way we well were what
    whatever when where whether which while who whole whom whose why will with within without would yeah
    yes yet you your yours yourself yourselves alright anyway agreed sounds idea point mean actually
    basically literally honestly gonna wanna gotta um uh hmm hey hi hello bye tomorrow yesterday tonight
    week weeks month months day days morning evening afternoon time times monday tuesday wednesday thursday
    friday saturday sunday meeting meetings everyone's let's it's that's i'm i'll we'll you'll we're
    they're don't didn't doesn't can't won't isn't wasn't aren't i've we've i'd you're there's what's
    expunge statement last
    issue issues problem problems sorry session sessions update updates thing stuff part work working worked
    question questions plan plans team people guy minute minutes second seconds hour hours interrupt
    discuss discussed start started finish finished ready check checked handle prepare prepared suggest
    suggested regarding improve improved complete completed implement implemented reported report reports
    sounds decide decided provide create created share shared review reviewed include included add added
    fix fixed help helps tell told look looks looking come coming feel ask asked call called anyways
    already currently current different important possible enough together actually definitely
    """.split()
)

# A two-word phrase is a far better topic than a single word, so it counts this
# many times a word when ranking (it still needs to recur in min_meetings).
_PHRASE_WEIGHT = 1.8

_WORD = re.compile(r"[a-z][a-z'\-]*[a-z]|[a-z]")


def _norm(word: str) -> str:
    """Light singularisation so 'players' and 'player' count as one topic."""
    w = word.strip("'-")
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 4 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def terms_in(text: str, exclude: frozenset[str] = frozenset()) -> tuple[set[str], dict[str, int]]:
    """Topic candidates in one text: single words (≥4 letters) and two-word
    phrases of non-stop-words. Returns (distinct terms, mention counts)."""
    counts: dict[str, int] = defaultdict(int)
    words = [w for w in _WORD.findall(text.lower())]
    keep = [
        (_norm(w) if w not in STOPWORDS and w not in exclude and len(w) >= 3 else None) for w in words
    ]
    for i, w in enumerate(keep):
        if w and len(w) >= 4:
            counts[w] += 1
        if i + 1 < len(keep) and w and keep[i + 1]:
            counts[f"{w} {keep[i + 1]}"] += 1
    return set(counts), counts


@dataclass(frozen=True)
class TopicMeeting:
    id: str
    title: str
    meeting_date: date
    when: datetime


@dataclass
class _Acc:
    meetings: set[str] = field(default_factory=set)
    mentions: int = 0
    snippet: dict[str, str] = field(default_factory=dict)  # meeting_id -> first line


def recurring_topics(
    meetings: list[TopicMeeting],
    lines: list[tuple[str, str]],
    exclude_words: set[str] | None = None,
    *,
    limit: int = 8,
    min_meetings: int = 2,
) -> list[dict]:
    """``lines`` = (meeting_id, statement text). ``exclude_words`` = people's
    names etc. Returns the top topics, most meetings first."""
    by_id = {m.id: m for m in meetings}
    exclude = frozenset(w.lower() for w in (exclude_words or set()))
    acc: dict[str, _Acc] = defaultdict(_Acc)
    for meeting_id, text in lines:
        if meeting_id not in by_id or not text:
            continue
        _, counts = terms_in(text, exclude)
        for term, n in counts.items():
            a = acc[term]
            a.meetings.add(meeting_id)
            a.mentions += n
            a.snippet.setdefault(meeting_id, text.strip())

    def score(t: str) -> float:
        return len(acc[t].meetings) * (_PHRASE_WEIGHT if " " in t else 1.0)

    ranked = sorted(
        (t for t, a in acc.items() if len(a.meetings) >= min_meetings),
        # Most (weighted) meetings first, then more mentions.
        key=lambda t: (-score(t), -acc[t].mentions, t),
    )

    chosen: list[str] = []
    for term in ranked:
        words = set(term.split())
        clash = False
        for c in chosen:
            cw = set(c.split())
            overlap = len(acc[c].meetings & acc[term].meetings) / max(1, len(acc[term].meetings))
            # A word already covered by a chosen phrase (or vice versa) in about
            # the same meetings adds nothing new; nor does a phrase sharing a word
            # with a chosen one from the same sentence ("stuck behind" / "behind wall").
            if ((words <= cw or cw <= words) and overlap >= 0.8) or (words & cw and overlap >= 0.9):
                clash = True
                break
        if not clash:
            chosen.append(term)
        if len(chosen) >= limit:
            break

    out = []
    for term in chosen:
        a = acc[term]
        ms = sorted((by_id[m] for m in a.meetings), key=lambda m: m.when, reverse=True)
        out.append(
            {
                "topic": term,
                "meetings_count": len(ms),
                "mentions": a.mentions,
                "meetings": [
                    {
                        "id": m.id,
                        "title": m.title,
                        "date_label": m.meeting_date.strftime("%d %b %Y"),
                        "snippet": a.snippet.get(m.id, ""),
                    }
                    for m in ms
                ],
            }
        )
    return out
