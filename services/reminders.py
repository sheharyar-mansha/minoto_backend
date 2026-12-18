"""Store meeting time-capsule reminders detected in a transcript.

Re-run safe: regenerating a meeting's transcript rebuilds its voice reminders,
except ones the owner already changed or cancelled (``edited``), which are kept
and matched to the new run by their command text.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from models.meeting_reminder import MeetingReminder
from pipeline.reminders import ReminderAction
from utils.ids import new_id


def apply_meeting_reminders(
    db: Session,
    meeting_id: str,
    actions: list[ReminderAction],
    persisted: list[dict],
) -> int:
    """Store ``actions`` for ``meeting_id``. ``persisted[i]`` is the stored line i
    (``segment_id``, ``text``, ``label_name``, ``start``). Returns rows written."""
    mr = MeetingReminder
    kept = {
        r.command_text: r
        for r in db.scalars(
            select(mr).where(mr.meeting_id == meeting_id, mr.source == "voice", mr.edited.is_(True))
        )
    }
    db.execute(
        delete(mr).where(mr.meeting_id == meeting_id, mr.source == "voice", mr.edited.is_(False))
    )
    db.flush()

    written = 0
    for act in actions:
        cmd = persisted[act.segment_index] if act.segment_index < len(persisted) else {}
        target = persisted[act.target_index] if act.target_index is not None else None
        existing = kept.pop(act.quote, None)
        if existing is not None:
            # Owner already changed / cancelled it: keep their choice, relink lines.
            existing.command_segment_id = cmd.get("segment_id")
            if target:
                existing.target_segment_id = target.get("segment_id")
            continue
        db.add(
            mr(
                id=new_id(),
                meeting_id=meeting_id,
                source="voice",
                command_segment_id=cmd.get("segment_id"),
                command_text=act.quote[:2000],
                when_text=(act.when_text or "")[:255] or None,
                said_at=act.said_at,
                target_segment_id=target.get("segment_id") if target else None,
                target_text=(target or {}).get("text") or act.quote,
                target_speaker=(target or cmd).get("label_name"),
                target_start_sec=(target or cmd).get("start"),
                fire_at=act.fire_at,
                status="scheduled" if act.fire_at else "unscheduled",
            )
        )
        written += 1
    db.commit()
    return written
