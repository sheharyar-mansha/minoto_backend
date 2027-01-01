"""Detect and apply spoken "expunge" commands in a transcript.

During a meeting a participant can redact a statement by saying, out loud:

    "expunge my last statement"             -> redacts the speaker's own most
                                               recent prior statement.
    "expunge last statement of <name>"      -> redacts the most recent prior
                                               statement by the named participant
                                               (optionally capped per person, see
                                               ``others_limit``).

    "revert the expunge" / "undo the last expunge" / "unexpunge"
                                            -> brings back the statement removed by
                                               the most recent expunge command
                                               (said again, the one before that).

Effect on the transcript:
    * the command utterance itself is marked ``is_command`` — hidden from the
      transcript and excluded from the minutes (it is control, not content).
    * the targeted statement is marked ``is_expunged`` — it STAYS in the
      transcript (the app renders it blue) but is excluded from the minutes.

This module is a pure function over an ordered list of segment dicts, so it can
be unit-tested without any audio. Resolving "my"/"<name>" relies on speaker
attribution (diarization + identification); on an ASR-only transcript every
segment shares one speaker, so "my" still works and a named target simply finds
no match (the command is noted, nothing is redacted).
"""

from __future__ import annotations

import re

__all__ = [
    "apply_expunge_commands",
    "is_expunge_command",
    "is_revert_command",
    "find_command_word_spans",
]

# "Expunge" is a rare word and the speech model often mishears it ("Expand my last
# statement", "Explain my last statement"). The words after it ("my last
# statement" / "last statement of") are distinctive enough to anchor the command,
# so these common mishearings are accepted as the trigger word too.
_TRIGGER_WORDS = (
    "expunge", "expunges", "expunged", "expung", "expunch", "expand", "expanded",
    "explain", "explained", "expense", "expanse", "spunge",
)
_TRIGGER = r"(?:" + "|".join(_TRIGGER_WORDS) + r")"

# "expunge my last statement"
_MY_RE = re.compile(r"\b" + _TRIGGER + r"\s+my\s+last\s+statement\b", re.IGNORECASE)
# "expunge [the] last statement of <name...>" — capture a generous trailing run;
# the first name word is what actually resolves the speaker.
_NAMED_RE = re.compile(
    r"\b" + _TRIGGER + r"\s+(?:the\s+)?last\s+statement\s+of\s+([A-Za-z][A-Za-z '\-]*)",
    re.IGNORECASE,
)


# "revert the expunge" / "undo the last expunge" / "cancel my last expunge" /
# "unexpunge". "expense"/"expanse" are left out here: "cancel the expense" is real
# meeting talk.
_REVERT_VERBS = ("revert", "reverts", "reverted", "undo", "undone", "cancel", "reverse")
_REVERT_NOUNS = tuple(w for w in _TRIGGER_WORDS if w not in ("expense", "expanse")) + (
    "expunging", "expungement", "expunction",
)
_FILLER = ("the", "my", "that", "this")
_LAST = ("last", "previous")
_REVERT_RE = re.compile(
    r"\b(?:" + "|".join(_REVERT_VERBS) + r")\s+(?:(?:" + "|".join(_FILLER) + r")\s+)?"
    r"(?:(?:" + "|".join(_LAST) + r")\s+)?(?:" + "|".join(_REVERT_NOUNS) + r")\b"
    r"|\bun-?expunge\b",
    re.IGNORECASE,
)


def _norm(token: str) -> str:
    """Lowercase, letters-only, so 'Daniel.' and 'daniel' compare equal."""
    return re.sub(r"[^a-z]", "", (token or "").lower())


def is_expunge_command(text: str) -> bool:
    """True when ``text`` contains a recognised expunge command."""
    text = text or ""
    return bool(_MY_RE.search(text) or _NAMED_RE.search(text))


def is_revert_command(text: str) -> bool:
    """True when ``text`` asks to bring back the last expunged statement."""
    return bool(_REVERT_RE.search(text or ""))


def _revert_span(toks: list[str], i: int) -> int | None:
    """End index of a revert command starting at word ``i``, else None."""
    if toks[i] in ("unexpunge", "unexpunged"):
        return i + 1
    if toks[i] not in _REVERT_VERBS:
        return None
    j = i + 1
    if j < len(toks) and toks[j] in _FILLER:
        j += 1
    if j < len(toks) and toks[j] in _LAST:
        j += 1
    if j < len(toks) and toks[j] in _REVERT_NOUNS:
        return j + 1
    return None


def find_command_word_spans(words: list[dict]) -> list[tuple[int, int]]:
    """Word-index ranges ``[start, end)`` whose tokens form an expunge command.

    Operates on the ordered ASR word stream (each dict has a ``word`` token). Used
    by the assembler to keep a spoken command as ONE atomic segment, so diarization
    or sentence splitting can't cut "expunge … last statement of X" in half (which
    would stop it being recognised).
    """
    toks = [_norm(w.get("word", "")) for w in words]
    n = len(toks)
    spans: list[tuple[int, int]] = []
    i = 0
    while i < n:
        end = _revert_span(toks, i)
        if end is not None:
            spans.append((i, end))
            i = end
            continue
        if toks[i] in _TRIGGER_WORDS:
            # "expunge my last statement"
            if toks[i + 1 : i + 4] == ["my", "last", "statement"]:
                spans.append((i, i + 4))
                i += 4
                continue
            # "expunge [the] last statement of <name>"
            j = i + 1
            if j < n and toks[j] == "the":
                j += 1
            if toks[j : j + 3] == ["last", "statement", "of"] and j + 3 < n and toks[j + 3]:
                spans.append((i, j + 4))  # include the first name token
                i = j + 4
                continue
        i += 1
    return spans


def _name_tokens(names) -> set[str]:
    """Normalised word tokens for a speaker, e.g. 'Sara Khan' -> {'sara','khan'}."""
    toks: set[str] = set()
    for nm in names or []:
        for part in re.findall(r"[A-Za-z']+", nm or ""):
            n = _norm(part)
            if n:
                toks.add(n)
    return toks


def _match_named_speaker(raw_name: str, speaker_names: dict) -> object | None:
    """Return the speaker_label whose name best matches the spoken ``raw_name``.

    Uses the first spoken word (the given name) as the discriminator: a speaker
    matches when one of their name tokens equals it, or begins with it (so
    "Daniel" resolves "Daniel Khan"). Exact matches win over prefix matches.
    """
    words = re.findall(r"[A-Za-z']+", raw_name or "")
    if not words:
        return None
    want = _norm(words[0])
    if not want:
        return None
    for label, toks in speaker_names.items():
        if want in toks:
            return label
    for label, toks in speaker_names.items():
        if any(tok.startswith(want) for tok in toks):
            return label
    return None


def apply_expunge_commands(
    segments: list[dict],
    allow_revert: bool = True,
    others_limit: int | None = None,
) -> list[dict]:
    """Annotate each segment with ``is_command`` and ``is_expunged`` in place.

    With ``allow_revert`` a "revert the expunge" command is a command too: it brings
    back the statement removed by the most recent expunge command not yet reverted.

    ``others_limit`` (anti-spam): each speaker may strike off at most this many of
    OTHER people's statements in the meeting; later such commands are still marked
    as commands (hidden) but redact nothing. A speaker's own statements are never
    limited. ``None`` = no limit.

    ``segments`` must be ordered by time. Each dict needs:
        speaker_label : hashable speaker id (``None`` for ASR-only / single speaker)
        names         : iterable of name strings for that speaker ([] when unknown)
        text          : the spoken text

    Returns the same list for convenience.
    """
    # Map each speaker to their normalised name tokens (collected across segments).
    speaker_names: dict = {}
    for seg in segments:
        label = seg.get("speaker_label")
        speaker_names.setdefault(label, set()).update(_name_tokens(seg.get("names")))

    for seg in segments:
        seg.setdefault("is_command", False)
        seg.setdefault("is_expunged", False)

    removed: list[dict] = []  # statements expunged so far, newest last
    others_used: dict = {}  # commander speaker_label -> other people's lines struck

    for i, seg in enumerate(segments):
        text = seg.get("text") or ""
        if allow_revert and _REVERT_RE.search(text):
            seg["is_command"] = True
            if removed:
                removed.pop()["is_expunged"] = False
            continue
        if _MY_RE.search(text):
            seg["is_command"] = True
            target_label = seg.get("speaker_label")
            has_target = True  # "my" always targets the speaker's own line
        else:
            m = _NAMED_RE.search(text)
            if not m:
                continue
            seg["is_command"] = True
            target_label = _match_named_speaker(m.group(1), speaker_names)
            has_target = target_label is not None

        if not has_target:
            continue  # named speaker not found — command noted, nothing to redact

        commander = seg.get("speaker_label")
        on_others = target_label != commander
        if on_others and others_limit is not None and others_used.get(commander, 0) >= others_limit:
            continue  # over the limit for other people's lines — hidden, no effect

        # Walk backwards for the most recent prior statement by the target
        # speaker that is neither a command nor already expunged.
        for j in range(i - 1, -1, -1):
            prev = segments[j]
            if prev.get("is_command") or prev.get("is_expunged"):
                continue
            if prev.get("speaker_label") == target_label:
                prev["is_expunged"] = True
                removed.append(prev)
                if on_others:
                    others_used[commander] = others_used.get(commander, 0) + 1
                break

    return segments
