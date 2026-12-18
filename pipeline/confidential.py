"""Spoken commands that keep confidential information out of the transcript.

Said out loud in a meeting (by anyone):

    "Off the record …"  /  "This is confidential"  /  "Start confidential"
        -> everything after it, by anyone, is confidential …
    "Back on the record"  /  "End confidential"
        -> … until this. Without an end command it lasts to the end of the meeting.
    "Mark my last statement as confidential"
        -> the speaker's own previous statement
    "Mark the last statement of <name> as confidential"
        -> that person's previous statement
    "That was confidential"
        -> the statement just before, whoever said it

Effect:
    * the command words are marked ``is_command`` (hidden, like "expunge");
    * the confidential words are marked ``is_confidential``: kept out of the
      transcript, the merged text, the minutes (never sent to the AI), stats,
      topics and voice cards, and only shown to the owner after re-entering their
      password (POST /meetings/{id}/confidential).

A statement that is only partly confidential ("Off the record, the bonus is five
million.") is split into pieces, each with its own words and timing.

Pure functions over the ordered segment dicts, testable without audio.
``pipeline.assemble`` uses :func:`find_confidential_word_spans` to keep each
command whole. Switch: ``settings.DETECT_CONFIDENTIAL_COMMANDS``.
"""

from __future__ import annotations

import re

__all__ = [
    "apply_confidential_commands",
    "find_confidential_word_spans",
    "is_confidential_command",
]

# Phrases are matched on normalised tokens: lowercase letters only, so
# "That's" -> "thats", "we're" -> "were".
_START = [
    r"off the record",
    r"this is confidential",
    r"(?:start|starting|begin|beginning) (?:the )?confidential(?: part| section)?",
    r"confidential from here(?: on)?",
    r"going confidential",
]
_END = [
    r"(?:were |we are )?back on the record",
    r"(?:were |we are )on the record(?: now| again)?",
    r"(?:end|ending|stop|stopping) (?:of )?(?:the )?confidential(?: part| section)?",
    r"confidential (?:ends|ended|over|is over|part is over)",
]
_MY = [
    r"(?:mark|make|keep|put) my last statement (?:as )?confidential",
    r"my last statement (?:is|was) confidential",
]
_NAMED = [
    r"(?:mark|make|keep|put) (?:the )?last statement of ([a-z]+)(?: [a-z]+)? (?:as )?confidential",
    r"(?:the )?last statement of ([a-z]+)(?: [a-z]+)? (?:is|was) confidential",
]
_THAT = [
    r"(?:that was|that is|thats) confidential",
]

_KINDS = [
    ("start", _START),
    ("end", _END),
    ("my", _MY),
    ("named", _NAMED),
    ("that", _THAT),
]
_RES = [(kind, re.compile(r"\b(?:" + "|".join(ps) + r")\b")) for kind, ps in _KINDS]


def _norm(token: str) -> str:
    return re.sub(r"[^a-z]", "", (token or "").lower())


def _find(tokens: list[str]) -> list[tuple[str, str | None, int, int]]:
    """``(kind, name, tok_start, tok_end)`` for each command in the tokens, in order,
    non-overlapping. ``tok_end`` is exclusive; positions index into ``tokens``."""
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
            found.append((m.start(), -(m.end() - m.start()), kind, name, kept[a][0], kept[b][0] + 1))
    found.sort()
    out, last_end = [], -1
    for _, _, kind, name, a, b in found:
        if a < last_end:
            continue  # overlaps a longer/earlier match ("back on the record" vs "on the record")
        last_end = b
        out.append((kind, name, a, b))
    return out


def is_confidential_command(text: str) -> bool:
    """True when ``text`` contains a recognised confidential command."""
    return bool(_find([_norm(t) for t in (text or "").split()]))


def find_confidential_word_spans(words: list[dict]) -> list[tuple[int, int]]:
    """Word-index ranges ``[start, end)`` that form a confidential command, so the
    assembler keeps each one whole."""
    return [(a, b) for _, _, a, b in _find([_norm(w.get("word", "")) for w in words])]


# --- applying them -------------------------------------------------------------------

def _word_list(seg: dict) -> list[dict]:
    words = seg.get("words") or []
    if words:
        return [dict(w) for w in words]
    toks = (seg.get("text") or "").split()
    if not toks:
        return []
    span = max(float(seg["end"]) - float(seg["start"]), 0.0) / len(toks)
    return [
        {"word": t, "start": seg["start"] + i * span, "end": seg["start"] + (i + 1) * span}
        for i, t in enumerate(toks)
    ]


def _text(words: list[dict]) -> str:
    return " ".join(" ".join(w["word"].strip() for w in words).split()).strip()


def _piece(seg: dict, words: list[dict], had_words: bool, label: str) -> dict:
    out = dict(seg)
    out["text"] = _text(words)
    out["start"] = words[0]["start"]
    out["end"] = words[-1]["end"]
    out["words"] = words if had_words else []
    out["is_command"] = label == "cmd" or bool(seg.get("is_command"))
    out["is_confidential"] = label == "conf"
    return out


def _name_tokens(seg: dict) -> set[str]:
    toks: set[str] = set()
    for nm in list(seg.get("names") or []) + [seg.get("label_name") or ""]:
        for part in re.findall(r"[A-Za-z']+", nm or ""):
            n = _norm(part)
            if n:
                toks.add(n)
    return toks


def apply_confidential_commands(segments: list[dict]) -> tuple[list[dict], int]:
    """Mark confidential commands ``is_command`` and confidential words
    ``is_confidential``. Returns a new list (statements split where only part is
    confidential; every item has ``is_confidential``) and how many confidential
    pieces there are."""
    out: list[dict] = []
    in_range = False
    pending: list[tuple[str, str | None, dict]] = []  # single-statement commands to resolve

    for seg in segments:
        words = _word_list(seg)
        had_words = bool(seg.get("words"))
        if not words or seg.get("is_command"):
            out.append({**seg, "is_confidential": in_range and not seg.get("is_command")})
            continue

        labels = ["conf" if in_range else "pub"] * len(words)
        cmds = _find([_norm(w["word"]) for w in words])
        for kind, name, a, b in cmds:
            for i in range(a, b):
                labels[i] = "cmd"
            rest = "conf" if kind == "start" else "pub" if kind == "end" else None
            if kind == "start":
                in_range = True
            elif kind == "end":
                in_range = False
            if rest is not None:
                for i in range(b, len(words)):
                    if labels[i] != "cmd":
                        labels[i] = rest
        # Words between two commands were labelled by the earlier pass; a later
        # end/start command relabels only what follows it, which is what we want.

        if all(lab == "pub" for lab in labels):
            out.append({**seg, "is_confidential": False})
            continue
        run = [words[0]]
        for w, lab, prev in zip(words[1:], labels[1:], labels):
            if lab == prev:
                run.append(w)
                continue
            out.append(_piece(seg, run, had_words, prev))
            run = [w]
        out.append(_piece(seg, run, had_words, labels[-1]))
        for kind, name, _, _ in cmds:
            if kind in ("my", "named", "that"):
                # The command piece is the last "cmd" piece of this statement.
                cmd_piece = next(p for p in reversed(out) if p["is_command"])
                pending.append((kind, name, cmd_piece))

    # Resolve "mark … last statement … confidential" against earlier statements.
    for kind, name, cmd_piece in pending:
        idx = next(i for i, p in enumerate(out) if p is cmd_piece)
        for prev in reversed(out[:idx]):
            if prev.get("is_command") or prev.get("is_confidential") or not (prev.get("text") or "").strip():
                continue
            if kind == "my" and prev.get("speaker_label") != cmd_piece.get("speaker_label"):
                continue
            if kind == "named" and _norm(name or "") not in _name_tokens(prev) and not any(
                t.startswith(_norm(name or "")) for t in _name_tokens(prev)
            ):
                continue
            prev["is_confidential"] = True
            break

    return out, sum(1 for p in out if p.get("is_confidential"))
