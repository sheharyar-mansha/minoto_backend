"""Per-participant statistics across all completed meetings (Archive → Insights).

Kept as a pure function over plain rows so it can be unit-tested without a DB;
``api/v1/stats.py`` does the queries and calls :func:`aggregate_participant_stats`.

Definitions (shown in the app):
  * meetings_joined  — completed meetings the contact was a participant of.
  * speaking_seconds — total length of the transcript statements matched to them.
  * speaking_share_pct — speaking_seconds / all speech in the meetings they joined
    (every speaker, unidentified ones included), as a percentage. ``None`` when
    those meetings have no transcript yet.
  * last_meeting     — their most recently conducted meeting.

Spoken "expunge …" commands are not speech content and are excluded, matching
the transcript the app shows (and its speaking-time pie chart).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime


@dataclass(frozen=True)
class MeetingRow:
    id: str
    title: str
    meeting_date: date
    conducted_at: datetime | None
    scheduled_at: datetime
    final_elapsed_seconds: int | None


@dataclass(frozen=True)
class SegmentRow:
    meeting_id: str
    contact_id: str | None
    seconds: float


def aggregate_participant_stats(
    contacts: list[tuple[str, str]],
    meetings: list[MeetingRow],
    attendance: list[tuple[str, str]],
    segments: list[SegmentRow],
) -> dict:
    """``contacts`` = (id, name); ``attendance`` = (meeting_id, contact_id).

    ``meetings`` must be the completed meetings only; attendance/segments rows for
    other meetings are ignored.
    """
    by_id = {m.id: m for m in meetings}

    speech_by_meeting: dict[str, float] = defaultdict(float)
    spoke: dict[tuple[str, str], float] = defaultdict(float)  # (contact, meeting) -> sec
    for s in segments:
        if s.meeting_id not in by_id or s.seconds <= 0:
            continue
        speech_by_meeting[s.meeting_id] += s.seconds
        if s.contact_id:
            spoke[(s.contact_id, s.meeting_id)] += s.seconds

    joined: dict[str, list[MeetingRow]] = defaultdict(list)
    for meeting_id, contact_id in attendance:
        if meeting_id in by_id:
            joined[contact_id].append(by_id[meeting_id])

    def when(m: MeetingRow) -> datetime:
        return m.conducted_at or m.scheduled_at

    participants = []
    for contact_id, name in contacts:
        mine = joined.get(contact_id, [])
        speaking = sum(spoke.get((contact_id, m.id), 0.0) for m in mine)
        available = sum(speech_by_meeting.get(m.id, 0.0) for m in mine)
        last = max(mine, key=when) if mine else None
        participants.append(
            {
                "contact_id": contact_id,
                "name": name,
                "meetings_joined": len(mine),
                "speaking_seconds": round(speaking, 1),
                "speaking_share_pct": round(100.0 * speaking / available, 1) if available > 0 else None,
                "last_meeting": (
                    {
                        "id": last.id,
                        "title": last.title,
                        "date_label": last.meeting_date.strftime("%d %b %Y"),
                    }
                    if last
                    else None
                ),
            }
        )

    participants.sort(key=lambda p: (-p["meetings_joined"], -p["speaking_seconds"], p["name"].lower()))
    return {
        "total_meetings": len(meetings),
        "total_recorded_seconds": sum(m.final_elapsed_seconds or 0 for m in meetings),
        "participants": participants,
    }
