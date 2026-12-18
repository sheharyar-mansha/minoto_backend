"""Archive insights that read across all transcripts (owner only):
recurring topics and a person's statements for their "voice card"."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.deps import get_current_user
from db.session import get_db
from models.contact import Contact
from models.meeting import Meeting
from models.meeting_contact import meeting_contacts
from models.meeting_transcript_segment import MeetingTranscriptSegment
from models.user import User
from schemas.insights import PersonStatementsOut, RecurringTopicsOut
from services.topics import TopicMeeting, recurring_topics

router = APIRouter(prefix="/stats", tags=["stats"])

_MAX_STATEMENTS = 3000


@router.get("/topics", response_model=RecurringTopicsOut)
def get_recurring_topics(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    limit: Annotated[int, Query(ge=1, le=30)] = 8,
) -> RecurringTopicsOut:
    """Words / phrases that keep coming up across completed meetings (offline
    keyword matching). Expunged statements and spoken commands are ignored."""
    meetings = [
        TopicMeeting(i, t, d, c or s)
        for i, t, d, c, s in db.execute(
            select(Meeting.id, Meeting.title, Meeting.meeting_date, Meeting.conducted_at, Meeting.scheduled_at)
            .where(Meeting.status == "completed")
        ).all()
    ]
    seg = MeetingTranscriptSegment
    lines = [
        (m, t)
        for m, t in db.execute(
            select(seg.meeting_id, seg.text)
            .where(
                seg.meeting_id.in_([m.id for m in meetings]),
                seg.is_command.is_(False),
                seg.is_expunged.is_(False),
                seg.is_chatter.is_(False),
                seg.is_confidential.is_(False),
            )
            .order_by(seg.meeting_id, seg.start_sec)
        ).all()
    ]
    # People's names are not topics.
    names: set[str] = set()
    for n, sn in db.execute(select(Contact.name, Contact.spoken_name)).all():
        for part in f"{n or ''} {sn or ''}".lower().split():
            names.add(part)
    return RecurringTopicsOut(
        total_meetings=len(meetings),
        topics=recurring_topics(meetings, lines, names, limit=limit),
    )


@router.get("/participants/{contact_id}/statements", response_model=PersonStatementsOut)
def get_person_statements(
    contact_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> PersonStatementsOut:
    """Every statement matched to this person across completed meetings, for the
    app's voice card (talk speed, favourite words, persona, quotes)."""
    contact = db.get(Contact, contact_id)
    if contact is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Member not found")
    joined = db.scalar(
        select(func.count())
        .select_from(meeting_contacts)
        .join(Meeting, Meeting.id == meeting_contacts.c.meeting_id)
        .where(meeting_contacts.c.contact_id == contact_id, Meeting.status == "completed")
    )
    seg = MeetingTranscriptSegment
    rows = db.execute(
        select(seg, Meeting.title, Meeting.meeting_date)
        .join(Meeting, Meeting.id == seg.meeting_id)
        .where(
            seg.matched_contact_id == contact_id,
            seg.is_command.is_(False),
            seg.is_chatter.is_(False),
            seg.is_confidential.is_(False),
            Meeting.status == "completed",
        )
        .order_by(Meeting.meeting_date.desc(), seg.meeting_id, seg.start_sec)
        .limit(_MAX_STATEMENTS)
    ).all()
    return PersonStatementsOut(
        contact_id=contact.id,
        name=contact.name,
        meetings_joined=int(joined or 0),
        statements=[
            {
                "segment_id": s.id,
                "meeting_id": s.meeting_id,
                "meeting_title": title,
                "date_label": d.strftime("%d %b %Y"),
                "start_sec": max(0.0, float(s.start_sec)),
                "end_sec": max(0.0, float(s.end_sec)),
                "text": s.text,
                "is_expunged": bool(s.is_expunged),
                "is_overlap": bool(s.is_overlap),
            }
            for s, title, d in rows
        ],
    )
