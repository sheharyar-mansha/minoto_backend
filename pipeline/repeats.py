"""Leave out a statement that repeats, word for word, the one just before it by the
same speaker (``settings.DROP_REPEATED_LINES``).

    Shery: Hi Guys          Shery: Hi Guys
    Shery: Hi Guys    ->    Ali: Hi Guys
    Ali: Hi Guys            Hamza: Hi Shery. Hi Ali
    Hamza: Hi Shery. Hi Ali

Runs on the resolved statements before commands are detected and before
back-to-back lines of one speaker are merged, so the repeat never reaches the
transcript. Spoken commands ("expunge my last statement" twice) are never dropped.
"""

from __future__ import annotations

import re

from pipeline.confidential import is_confidential_command
from pipeline.conflicts import is_conflict_command
from pipeline.expunge import is_expunge_command, is_revert_command
from pipeline.important import is_important_command
from pipeline.reminders import is_reminder_command

_NON_WORD = re.compile(r"[^\w\s]+")
_SPACES = re.compile(r"\s+")


def normalise(text: str) -> str:
    """Lower case, punctuation removed, spaces collapsed: "Hi,  guys!" -> "hi guys"."""
    return _SPACES.sub(" ", _NON_WORD.sub(" ", (text or "").lower())).strip()


def _is_command(text: str) -> bool:
    return any(
        f(text)
        for f in (
            is_expunge_command,
            is_revert_command,
            is_important_command,
            is_confidential_command,
            is_conflict_command,
            is_reminder_command,
        )
    )


def _same_speaker(a: dict, b: dict) -> bool:
    return a.get("speaker_label") == b.get("speaker_label") and a.get("label_name") == b.get("label_name")


def drop_repeated_statements(statements: list[dict]) -> tuple[list[dict], int]:
    """Return (kept statements, how many were dropped)."""
    kept: list[dict] = []
    dropped = 0
    for seg in statements:
        prev = kept[-1] if kept else None
        norm = normalise(seg.get("text", ""))
        if (
            prev is not None
            and norm
            and _same_speaker(prev, seg)
            and normalise(prev.get("text", "")) == norm
            and not _is_command(seg.get("text", ""))
        ):
            dropped += 1
            continue
        kept.append(seg)
    return kept, dropped
