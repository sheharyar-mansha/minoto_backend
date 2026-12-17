"""Detect spoken "keep me out of meetings with <name>" commands.

During a meeting a participant can say, out loud, that they don't want to share
future meetings with another participant:

    "I don't want to be in a meeting with <name>"
    "I won't attend meetings with <name>"
    "Don't put me in a meeting with <name>"
    "Keep me away from <name>"

and take it back later:

    "I'm okay to meet with <name> again"
    "I'm fine with <name> again"

Only the SPEAKER can declare this, and only for themselves (a third person
can't record a fight for two others). The command utterance is marked
``is_command`` (hidden from the transcript and the minutes, like "expunge").
The target must be another participant of the same meeting, matched by their
first name; otherwise the command is hidden but nothing is recorded.

Pure functions over token lists / segment dicts, so they are unit-testable
without audio. ``pipeline.assemble`` uses :func:`find_conflict_word_spans` to
keep a command in ONE segment, and the runner turns :func:`detect_conflict_commands`'
actions into ``ContactConflict`` rows (``services.conflicts``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = [
    "ConflictAction",
    "detect_conflict_commands",
    "find_conflict_word_spans",
    "is_conflict_command",
]

# All patterns run over normalised tokens (lowercase letters only, joined by one
# space), so "Don't" -> "dont", "I'm" -> "im", "OK," -> "ok". ``(\w+)`` is the
# first word of the other person's name.
_MEETING = r"(?:a |any |the |another |future )?meetings?"
_ADD_PATTERNS = [
    # I (really) don't want to be in / attend / join / sit in a meeting with X
    r"i (?:really )?(?:dont|do not) (?:really )?want to "
    r"(?:be (?:in|at|part of) |attend |join |sit in |have )" + _MEETING + r" with (\w+)",
    # I won't / will not / refuse to attend / join / be in meetings with X
    r"i (?:wont|will not|refuse to) (?:attend|join|be in|be at|sit in) " + _MEETING + r" with (\w+)",
    # Don't / never put / add / invite me in / to a meeting with X
    r"(?:dont|do not|never) (?:put|add|invite|schedule) me (?:in|to|into|for) " + _MEETING + r" with (\w+)",
    # Keep me away from X
    r"keep me away from (\w+)",
]
_REMOVE_PATTERNS = [
    # I'm / I am okay / fine / happy (to meet | meeting | to be in meetings) with X again
    r"(?:im|i am) (?:okay|ok|fine|happy|good) "
    r"(?:to meet |meeting |to be in " + _MEETING + r" |being in " + _MEETING + r" |to work |working )?"
    r"with (\w+) again",
]
_ADD_RES = [re.compile(r"\b" + p + r"\b") for p in _ADD_PATTERNS]
_REMOVE_RES = [re.compile(r"\b" + p + r"\b") for p in _REMOVE_PATTERNS]


def _norm(token: str) -> str:
    return re.sub(r"[^a-z]", "", (token or "").lower())


def _joined(tokens: list[str]) -> tuple[str, list[int]]:
    """Join non-empty tokens with spaces; return the string and, per kept token,
    its index in ``tokens`` (positions map back to word indices)."""
    parts: list[str] = []
    index: list[int] = []
    for i, t in enumerate(tokens):
        if t:
            parts.append(t)
            index.append(i)
    return " ".join(parts), index


def _matches(text_tokens: list[str]):
    """Yield ``(kind, name, tok_start, tok_end)`` for each command in the tokens;
    kind is 'add' or 'remove'; ``tok_end`` is exclusive and includes the name."""
    joined, index = _joined(text_tokens)
    if not joined:
        return
    # Char offset -> position among the kept tokens.
    starts = []
    pos = 0
    for part in joined.split(" "):
        starts.append(pos)
        pos += len(part) + 1

    def tok_at(char: int) -> int:
        k = 0
        for i, s in enumerate(starts):
            if s <= char:
                k = i
        return k

    found = []
    for kind, regs in (("add", _ADD_RES), ("remove", _REMOVE_RES)):
        for rx in regs:
            for m in rx.finditer(joined):
                a = tok_at(m.start())
                b = tok_at(m.end() - 1)
                found.append((m.start(), kind, m.group(1), index[a], index[b] + 1))
    found.sort()
    last_end = -1
    for _, kind, name, a, b in found:
        if a < last_end:
            continue  # overlapping match of another pattern
        last_end = b
        yield kind, name, a, b


def is_conflict_command(text: str) -> bool:
    """True when ``text`` contains a recognised conflict command."""
    toks = [_norm(t) for t in (text or "").split()]
    return any(True for _ in _matches(toks))


def find_conflict_word_spans(words: list[dict]) -> list[tuple[int, int]]:
    """Word-index ranges ``[start, end)`` that form a conflict command (up to and
    including the first name word), so the assembler keeps each one whole."""
    toks = [_norm(w.get("word", "")) for w in words]
    spans = [(a, b) for _, _, a, b in _matches(toks)]
    # A remove command ends with "again": keep it in the span too.
    out = []
    for a, b in spans:
        if b < len(toks) and toks[b] == "again":
            b += 1
        out.append((a, b))
    return out


@dataclass
class ConflictAction:
    """One detected command, ready to be stored."""

    kind: str  # 'add' | 'remove'
    segment_index: int  # index into the segments list
    said_by_contact_id: str
    about_contact_id: str
    quote: str


def _name_tokens(names) -> set[str]:
    toks: set[str] = set()
    for nm in names or []:
        for part in re.findall(r"[A-Za-z']+", nm or ""):
            n = _norm(part)
            if n:
                toks.add(n)
    return toks


def _match_participant(spoken: str, participants: dict[str, list[str]], exclude: str) -> str | None:
    """Contact id of the participant whose name matches the spoken first name
    (exact token first, then prefix: "Dan" -> "Daniel"). The speaker is never
    their own target."""
    want = _norm(spoken)
    if len(want) < 2:
        return None
    tokens = {cid: _name_tokens(names) for cid, names in participants.items() if cid != exclude}
    for cid, toks in tokens.items():
        if want in toks:
            return cid
    for cid, toks in tokens.items():
        if any(t.startswith(want) for t in toks):
            return cid
    return None


def detect_conflict_commands(
    segments: list[dict], participants: dict[str, list[str]]
) -> list[ConflictAction]:
    """Mark conflict-command segments ``is_command`` (in place) and return the
    actions to store.

    ``segments`` are ordered by time; each needs ``text`` and ``contact_id`` (the
    matched speaker, ``None`` when unknown). ``participants`` maps every meeting
    participant's contact id to their names (spoken + roster).
    """
    actions: list[ConflictAction] = []
    for i, seg in enumerate(segments):
        text = seg.get("text") or ""
        toks = [_norm(t) for t in text.split()]
        hits = list(_matches(toks))
        if not hits:
            continue
        seg["is_command"] = True
        speaker = seg.get("contact_id")
        if not speaker:
            continue  # unknown speaker: hide the command, record nothing
        if seg.get("is_expunged"):
            continue  # taken back right away with "expunge my last statement"
        for kind, name, _, _ in hits:
            target = _match_participant(name, participants, exclude=speaker)
            if target is None:
                continue
            actions.append(
                ConflictAction(
                    kind=kind,
                    segment_index=i,
                    said_by_contact_id=speaker,
                    about_contact_id=target,
                    quote=text.strip(),
                )
            )
    return actions
