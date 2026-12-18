"""Detect spoken "remind us of this …" commands (the meeting time capsule).

During a meeting anyone can say:

    "Remind us of this on 23rd Dec"            -> 23 Dec at the meeting time
    "Remind us of this at 5 pm"                -> today 5 pm if still to come,
                                                  otherwise tomorrow 5 pm
    "Remind us of this on 23rd Dec at 10 am"   -> 23 Dec 10:00
    "Remind me of this tomorrow / next Monday / in 3 months"
                                               -> that day at the meeting time

"This" is the statement just before the command (anyone's). The command line is
marked ``is_command`` (hidden from the transcript and minutes, like "expunge").
"Meeting time" is the moment the command was SAID (meeting start + offset), not
when processing finished. A command with no usable date/time is still saved,
just without a time (the owner can set one in the app).

Pure functions — no DB, no audio — so every rule is unit-tested. Fully offline.
"""

from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

__all__ = [
    "ReminderAction",
    "detect_reminder_commands",
    "find_reminder_word_spans",
    "is_reminder_command",
    "resolve_when",
]

# --- normalisation ----------------------------------------------------------

_UNITS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6,
    "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11,
    "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
    "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
    "twentieth": 20, "thirtieth": 30,
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50}

_MONTHS = {
    name: i
    for i in range(1, 13)
    for name in (calendar.month_name[i].lower(), calendar.month_abbr[i].lower())
}
_MONTHS["sept"] = 9
_MONTH_RX = "|".join(sorted(_MONTHS, key=len, reverse=True))

_WEEKDAYS = {calendar.day_name[i].lower(): i for i in range(7)}
_WEEKDAY_RX = "|".join(_WEEKDAYS)


def _normalise(text: str) -> str:
    """Lowercase; keep letters, digits and ':'; "5pm" -> "5 pm"; "p.m." -> "pm";
    number words -> digits ("twenty third" -> "23", "five thirty pm" -> "5 30 pm")."""
    s = (text or "").lower()
    s = re.sub(r"\b([ap])\.\s?m\.?", r"\1m", s)  # p.m. / p. m. -> pm
    s = s.replace("o'clock", "oclock").replace("o’clock", "oclock")
    s = re.sub(r"[^a-z0-9: ]+", " ", s)
    s = re.sub(r"(\d)(am|pm)\b", r"\1 \2", s)
    s = re.sub(r"\b(\d{1,2})(st|nd|rd|th)\b", r"\1", s)
    toks = s.split()
    out: list[str] = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in _TENS and i + 1 < len(toks) and toks[i + 1] in _UNITS and _UNITS[toks[i + 1]] < 10:
            out.append(str(_TENS[t] + _UNITS[toks[i + 1]]))
            i += 2
            continue
        if t in _UNITS:
            out.append(str(_UNITS[t]))
        elif t in ("a", "an") and i + 1 < len(toks) and toks[i + 1] in ("day", "week", "month", "year"):
            out.append("1")
        else:
            out.append(t)
        i += 1
    return " ".join(out)


# --- the trigger --------------------------------------------------------------

_TRIGGER_RE = re.compile(
    r"\bremind (?:us|me|everyone|the team|all of us)(?: all)? (?:of|about) (?:this|that|it)\b"
)


def is_reminder_command(text: str) -> bool:
    return bool(_TRIGGER_RE.search(_normalise(text)))


def _ends_sentence(word: str) -> bool:
    return (word or "").rstrip().endswith((".", "!", "?"))


def find_reminder_word_spans(words: list[dict], max_words: int = 18) -> list[tuple[int, int]]:
    """Word ranges ``[start, end)`` covering "remind us of this …" up to the end of
    that sentence, so the assembler keeps the command (and its date) whole."""
    toks = [re.sub(r"[^a-z]", "", (w.get("word") or "").lower()) for w in words]
    n = len(toks)
    spans: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if toks[i] == "remind":
            j = i + 1
            # who
            if j < n and toks[j] in ("us", "me", "everyone"):
                j += 1
            elif j + 1 < n and toks[j : j + 2] in (["the", "team"],):
                j += 2
            else:
                i += 1
                continue
            if j < n and toks[j] == "all":
                j += 1
            if j + 1 < n and toks[j] in ("of", "about") and toks[j + 1] in ("this", "that", "it"):
                end = j + 2
                while end < n and end - i < max_words and not _ends_sentence(words[end - 1]["word"]):
                    end += 1
                spans.append((i, end))
                i = end
                continue
        i += 1
    return spans


# --- when ----------------------------------------------------------------------

_DAY_MONTH = re.compile(rf"\b(\d{{1,2}}) (?:of )?({_MONTH_RX})\b(?: (\d{{4}}))?")
_MONTH_DAY = re.compile(rf"\b({_MONTH_RX}) (?:the )?(\d{{1,2}})\b(?: (\d{{4}}))?")
_RELATIVE = re.compile(r"\bin (\d{1,3}) (day|days|week|weeks|month|months|year|years)\b")
_NEXT_UNIT = re.compile(r"\bnext (week|month|year)\b")
_WEEKDAY = re.compile(rf"\b(?:on |next |this |coming )?({_WEEKDAY_RX})\b")
_DAY_AFTER = re.compile(r"\bday after tomorrow\b")
_TOMORROW = re.compile(r"\btomorrow\b")
_TODAY = re.compile(r"\b(?:today|tonight|later today)\b")

# Times: "at 5", "at 5 30", "at 5:30", "5 pm", "5:30 pm", "17:00", "noon".
_TIME_AT = re.compile(r"\bat (\d{1,2})(?::(\d{2})| (\d{2}))?(?: (am|pm|oclock))?\b")
_TIME_AMPM = re.compile(r"\b(\d{1,2})(?::(\d{2})| (\d{2}))? (am|pm)\b")
_TIME_24 = re.compile(r"\b(\d{1,2}):(\d{2})\b")
_NOON = re.compile(r"\b(?:at )?(noon|midday|midnight)\b")


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    y += d.year
    m += 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


def _hour(h: int, minute: int, ampm: str | None) -> time | None:
    if ampm == "pm" and h < 12:
        h += 12
    elif ampm == "am" and h == 12:
        h = 0
    elif ampm in (None, "oclock") and 1 <= h <= 6:
        h += 12  # "at 5" in a meeting means 5 pm
    if not (0 <= h <= 23 and 0 <= minute <= 59):
        return None
    return time(h, minute)


def _parse_time(tail: str) -> time | None:
    m = _NOON.search(tail)
    if m:
        return time(0, 0) if m.group(1) == "midnight" else time(12, 0)
    for rx in (_TIME_AMPM, _TIME_AT):
        m = rx.search(tail)
        if m:
            minute = int(m.group(2) or m.group(3) or 0)
            return _hour(int(m.group(1)), minute, m.group(4))
    m = _TIME_24.search(tail)
    if m:
        return _hour(int(m.group(1)), int(m.group(2)), "24h")
    return None


def _parse_date(tail: str, ref: date) -> date | None:
    """A calendar date from the words, relative to ``ref`` (the day it was said)."""
    for rx, d_idx, m_idx in ((_DAY_MONTH, 1, 2), (_MONTH_DAY, 2, 1)):
        m = rx.search(tail)
        if m:
            day, month = int(m.group(d_idx)), _MONTHS[m.group(m_idx)]
            year = int(m.group(3)) if m.group(3) else ref.year
            try:
                d = date(year, month, day)
            except ValueError:
                return None
            if not m.group(3) and d < ref:
                try:
                    d = date(year + 1, month, day)  # already passed this year
                except ValueError:
                    return None
            return d
    m = _RELATIVE.search(tail)
    if m:
        n, unit = int(m.group(1)), m.group(2).rstrip("s")
        if unit == "day":
            return ref + timedelta(days=n)
        if unit == "week":
            return ref + timedelta(weeks=n)
        if unit == "month":
            return _add_months(ref, n)
        return _add_months(ref, 12 * n)
    m = _NEXT_UNIT.search(tail)
    if m:
        return {"week": ref + timedelta(weeks=1), "month": _add_months(ref, 1), "year": _add_months(ref, 12)}[
            m.group(1)
        ]
    if _DAY_AFTER.search(tail):
        return ref + timedelta(days=2)
    if _TOMORROW.search(tail):
        return ref + timedelta(days=1)
    m = _WEEKDAY.search(tail)
    if m:
        ahead = (_WEEKDAYS[m.group(1)] - ref.weekday()) % 7
        return ref + timedelta(days=ahead or 7)  # the next one, never today
    if _TODAY.search(tail):
        return ref
    return None


def resolve_when(when_text: str, said_at: datetime) -> datetime | None:
    """When the reminder fires, from the words after "remind us of this".

    * date + time -> that date at that time
    * date only   -> that date at the time it was said (the meeting time)
    * time only   -> today if that time is still to come, otherwise tomorrow
    * neither     -> ``None`` (saved without a time)
    """
    tail = _normalise(when_text)
    said_at = said_at.replace(second=0, microsecond=0)
    t = _parse_time(tail)
    # Strip the time words so "at 10" is not read as a day.
    for rx in (_NOON, _TIME_AMPM, _TIME_AT, _TIME_24):
        tail = rx.sub(" ", tail)
    d = _parse_date(tail, said_at.date())
    if d is not None and t is not None:
        return datetime.combine(d, t)
    if d is not None:
        return datetime.combine(d, said_at.time())
    if t is not None:
        today = datetime.combine(said_at.date(), t)
        return today if today > said_at else today + timedelta(days=1)
    return None


# --- segments --------------------------------------------------------------------


@dataclass
class ReminderAction:
    segment_index: int  # the command line
    target_index: int | None  # the line it points at ("this")
    when_text: str  # the words after "remind us of this"
    said_at: datetime
    fire_at: datetime | None
    quote: str  # the full command line


def detect_reminder_commands(segments: list[dict], meeting_start: datetime | None) -> list[ReminderAction]:
    """Mark reminder-command segments ``is_command`` (in place) and return actions.

    ``segments`` are ordered by time; each needs ``text`` and ``start`` (seconds
    from the start of the recording). ``meeting_start`` is when recording began;
    without it no time can be worked out (reminders are saved without one).
    """
    actions: list[ReminderAction] = []
    for i, seg in enumerate(segments):
        text = seg.get("text") or ""
        norm = _normalise(text)
        m = _TRIGGER_RE.search(norm)
        if not m:
            continue
        seg["is_command"] = True
        if seg.get("is_expunged"):
            continue  # taken back with "expunge my last statement"
        target = None
        for j in range(i - 1, -1, -1):
            prev = segments[j]
            if not prev.get("is_command") and not prev.get("is_expunged") and (prev.get("text") or "").strip():
                target = j
                break
        when_text = norm[m.end():].strip()
        said_at = (meeting_start + timedelta(seconds=float(seg.get("start") or 0))) if meeting_start else None
        fire_at = resolve_when(when_text, said_at) if said_at else None
        actions.append(
            ReminderAction(
                segment_index=i,
                target_index=target,
                when_text=when_text,
                said_at=said_at or datetime.now(),
                fire_at=fire_at,
                quote=text.strip(),
            )
        )
    return actions
