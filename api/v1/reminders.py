"""Meeting time capsule: "remind us of this on 23rd Dec" (owner only).

Voice reminders come from the transcript pipeline (``pipeline.reminders``);
the app can also add one by long-pressing a line. The phone schedules a local
notification for each scheduled reminder, so they fire offline.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from api.deps import get_current_user
from db.session import get_db
from models.meeting import Meeting
from models.meeting_reminder import MeetingReminder
from models.meeting_transcript_segment import MeetingTranscriptSegment
from models.user import User
from schemas.reminders import ReminderCreate, ReminderOut, RemindersOut, ReminderUpdate
from utils.ids import new_id

router = APIRouter(prefix="/reminders", tags=["reminders"])


def _naive(dt: datetime) -> datetime:
    """Store wall-clock time: drop any zone the client sent (phone and server
    share the meeting's local clock)."""
    return dt.replace(tzinfo=None, second=0, microsecond=0)


def _out(r: MeetingReminder) -> ReminderOut:
    return ReminderOut(
        id=r.id,
        meeting_id=r.meeting_id,
        meeting_title=r.meeting.title if r.meeting else None,
        source=r.source,
        when_text=r.when_text,
        said_at=r.said_at,
        target_segment_id=r.target_segment_id,
        target_text=r.target_text or "",
        target_speaker=r.target_speaker,
        target_start_sec=r.target_start_sec,
        fire_at=r.fire_at,
        status=r.status,
        edited=bool(r.edited),
        created_at=r.created_at,
    )


def _get(db: Session, reminder_id: str) -> MeetingReminder:
    r = db.get(MeetingReminder, reminder_id)
    if r is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Reminder not found.")
    return r


@router.get("", response_model=RemindersOut)
def list_reminders(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    meeting_id: Annotated[str | None, Query()] = None,
) -> RemindersOut:
    """With ``meeting_id``: that meeting's reminders (any status, oldest line
    first). Without: every scheduled reminder, for the phone to schedule."""
    mr = MeetingReminder
    if meeting_id:
        q = select(mr).where(mr.meeting_id == meeting_id).order_by(mr.target_start_sec, mr.created_at)
    else:
        q = select(mr).where(mr.status == "scheduled", mr.fire_at.is_not(None)).order_by(mr.fire_at)
    return RemindersOut(reminders=[_out(r) for r in db.scalars(q)])


@router.post("", response_model=ReminderOut, status_code=status.HTTP_201_CREATED)
def create_reminder(
    body: ReminderCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ReminderOut:
    """Remind of one transcript line at ``fire_at`` (long-press → "Remind us of this…")."""
    if db.get(Meeting, body.meeting_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Meeting not found.")
    seg = db.get(MeetingTranscriptSegment, body.segment_id)
    if seg is None or seg.meeting_id != body.meeting_id or seg.is_command or seg.is_confidential:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Line not found in this meeting.")
    r = MeetingReminder(
        id=new_id(),
        meeting_id=body.meeting_id,
        source="manual",
        target_segment_id=seg.id,
        target_text=seg.text,
        target_speaker=seg.label_name,
        target_start_sec=seg.start_sec,
        fire_at=_naive(body.fire_at),
        status="scheduled",
        edited=True,
        created_at=datetime.now(),
    )
    db.add(r)
    db.commit()
    db.refresh(r)
    return _out(r)


@router.patch("/{reminder_id}", response_model=ReminderOut)
def update_reminder(
    reminder_id: str,
    body: ReminderUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ReminderOut:
    """Change when it fires (also re-activates a cancelled or unscheduled one)."""
    r = _get(db, reminder_id)
    r.fire_at = _naive(body.fire_at)
    r.status = "scheduled"
    r.edited = True
    db.commit()
    db.refresh(r)
    return _out(r)


@router.delete("/{reminder_id}", response_model=ReminderOut)
def cancel_reminder(
    reminder_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ReminderOut:
    """Cancel it. The row is kept (and stays cancelled if the transcript is re-run)."""
    r = _get(db, reminder_id)
    r.status = "cancelled"
    r.edited = True
    db.commit()
    db.refresh(r)
    return _out(r)
