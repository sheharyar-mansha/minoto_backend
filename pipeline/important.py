"""Spoken commands that mark a statement as important.

Said out loud in a meeting (by anyone). The phrases are deliberately formal
("mark … as important") so ordinary talk like "it's important that we finish"
never triggers them:

    "Mark that as important"  /  "Mark this as important"  /  "Flag that as important"
        -> the statement just before, whoever said it
    "Mark my last statement as important"  (or "my last point")
        -> the speaker's own previous statement
    "Mark the last statement of <name> as important"
        -> that person's previous statement
    "Mark the next statement as important"  (or "the next point")
        -> the statement right after, whoever says it

Effect:
    * the command words are marked ``is_command`` (hidden, like "expunge");
    * the target statement is marked ``is_important``. It stays in its place in
      the transcript (the app tags it) and the app lists it again in an
      "Important points" card at the end of the minutes.

Runs on meeting talk only (side talk and confidential parts are never targets)
and before the expunge / reminder commands, so their "last statement" look-back
skips these command lines. If an important statement is later expunged it stays
``is_important`` but the app leaves it out of the card until it is restored.

Pure functions over the ordered segment dicts, testable without audio.
``pipeline.assemble`` uses :func:`find_important_word_spans` to keep each
command whole. Switch: ``settings.DETECT_IMPORTANT_COMMANDS``.
"""

from __future__ import annotations

import re

from pipeline.conflicts import is_conflict_command
from pipeline.expunge import _match_named_speaker, _name_tokens, is_expunge_command, is_revert_command
from pipeline.reminders import is_reminder_command

__all__ = [
    "apply_important_commands",
    "find_important_word_spans",
    "is_important_command",
]

# Matched on normalised tokens: lowercase letters only ("That's" -> "thats").
_V = r"(?:mark|flag)"
_WHAT = r"(?:statement|point)"
_END = r"as (?:very )?important"
_KINDS = [
    ("that", rf"{_V} (?:that|this|it)(?: {_WHAT})? {_END}"),
    ("my", rf"{_V} my last {_WHAT} {_END}"),
    ("named", rf"{_V} (?:the )?last {_WHAT} of ([a-z]+)(?: [a-z]+)? {_END}"),
    ("next", rf"{_V} (?:the )?next {_WHAT} {_END}"),
]
_RES = [(kind, re.compile(r"\b" + pat + r"\b")) for kind, pat in _KINDS]


def _norm(token: str) -> str:
    return re.sub(r"[^a-z]", "", (token or "").lower())


def _find(tokens: list[str]) -> list[tuple[str, str | None, int, int]]:
    """``(kind, name, tok_start, tok_end)`` for each command, in order, non-overlapping.
    ``tok_end`` is exclusive; positions index into ``tokens``."""
    kept = [(i, t) for i, t in enumerate(tokens) if t]
    if not kept:
        return []
    joined = " ".join(t for _, t in kept)
    starts, pos = [], 0
    for _, t in kept:
        starts.append(pos)
        pos += len(t) + 1

    def tok_at(char: int) -> int:
        k = 0
        for i, s in enumerate(starts):
            if s <= char:
                k = i
        return k

    found = []
    for kind, rx in _RES:
        for m in rx.finditer(joined):
            a, b = tok_at(m.start()), tok_at(m.end() - 1)
            name = m.group(1) if m.groups() else None
            found.append((m.start(), kind, name, kept[a][0], kept[b][0] + 1))
    found.sort()
    out, last_end = [], -1
    for _, kind, name, a, b in found:
        if a < last_end:
            continue
        last_end = b
        out.append((kind, name, a, b))
    return out


def _commands(text: str) -> list[tuple[str, str | None, int, int]]:
    return _find([_norm(t) for t in (text or "").split()])


def is_important_command(text: str) -> bool:
    """True when ``text`` contains a recognised "mark … as important" command."""
    return bool(_commands(text))


def find_important_word_spans(words: list[dict]) -> list[tuple[int, int]]:
    """Word-index ranges ``[start, end)`` that form an important command, so the
    assembler keeps each one whole (and in its own segment)."""
    return [(a, b) for _, _, a, b in _find([_norm(w.get("word", "")) for w in words])]


def _is_any_command(seg: dict) -> bool:
    if seg.get("is_command"):
        return True
    text = seg.get("text") or ""
    return (
        is_important_command(text)
        or is_expunge_command(text)
        or is_revert_command(text)
        or is_conflict_command(text)
        or is_reminder_command(text)
    )


def _usable(seg: dict) -> bool:
    return bool((seg.get("text") or "").strip()) and not _is_any_command(seg)


def apply_important_commands(segments: list[dict]) -> int:
    """Mark important commands ``is_command`` and their targets ``is_important``,
    in place. ``segments`` must be time-ordered meeting talk; each dict needs
    ``text`` and ``speaker_label`` (``names`` / ``label_name`` for named commands).
    Returns how many statements were marked important."""
    speaker_names: dict = {}
    for seg in segments:
        speaker_names.setdefault(seg.get("speaker_label"), set()).update(
            _name_tokens(list(seg.get("names") or []) + [seg.get("label_name") or ""])
        )
    for seg in segments:
        seg.setdefault("is_important", False)

    # Mark every command first, so no command is ever picked as a target.
    todo: list[tuple[int, str, str | None]] = []
    for i, seg in enumerate(segments):
        if seg.get("is_command"):
            continue
        for kind, name, _, _ in _commands(seg.get("text") or ""):
            seg["is_command"] = True
            todo.append((i, kind, name))

    marked = 0
    for i, kind, name in todo:
        target = None
        if kind == "next":
            target = next((s for s in segments[i + 1:] if _usable(s)), None)
        else:
            want = None
            if kind == "my":
                want = segments[i].get("speaker_label")
            elif kind == "named":
                want = _match_named_speaker(name or "", speaker_names)
                if want is None:
                    continue  # nobody by that name: command hidden, nothing marked
            for prev in reversed(segments[:i]):
                if not _usable(prev):
                    continue
                if kind in ("my", "named") and prev.get("speaker_label") != want:
                    continue
                target = prev
                break
        if target is not None and not target["is_important"]:
            target["is_important"] = True
            marked += 1
    return marked
