from datetime import date, datetime, time, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.deps import get_current_user
from db.session import get_db
from models.contact import Contact
from models.meeting import Meeting
from models.meeting_contact import meeting_contacts
from models.meeting_transcript import MeetingTranscript
from models.meeting_transcript_segment import MeetingTranscriptSegment
from models.user import User
from schemas.stats import ParticipantStatsOut, StatsSummaryOut
from services.participant_stats import (
    MeetingRow,
    SegmentRow,
    VoiceScoreRow,
    aggregate_participant_stats,
)

router = APIRouter(prefix="/stats", tags=["stats"])


@router.get("/summary", response_model=StatsSummaryOut)
def summary(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> StatsSummaryOut:
    total_recorded = db.scalar(
        select(func.count()).select_from(Meeting).where(Meeting.status == "completed")
    )
    today = date.today()
    week_start = datetime.combine(today - timedelta(days=today.weekday()), time.min)
    meetings_this_week = db.scalar(
        select(func.count())
        .select_from(Meeting)
        .where(
            Meeting.status == "completed",
            Meeting.conducted_at.isnot(None),
            Meeting.conducted_at >= week_start,
        )
    )
    return StatsSummaryOut(
        total_recorded=int(total_recorded or 0),
        meetings_this_week=int(meetings_this_week or 0),
    )


@router.get("/participants", response_model=ParticipantStatsOut)
def participant_stats(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ParticipantStatsOut:
    """Per-contact totals over all completed meetings: meetings joined, share of
    speaking time, and their last meeting (Archive → Insights screen)."""
    meetings = [
        MeetingRow(*row)
        for row in db.execute(
            select(
                Meeting.id, Meeting.title, Meeting.meeting_date, Meeting.conducted_at,
                Meeting.scheduled_at, Meeting.final_elapsed_seconds,
            ).where(Meeting.status == "completed")
        ).all()
    ]
    completed = select(Meeting.id).where(Meeting.status == "completed")
    attendance = [
        (m, c)
        for m, c in db.execute(
            select(meeting_contacts.c.meeting_id, meeting_contacts.c.contact_id).where(
                meeting_contacts.c.meeting_id.in_(completed)
            )
        ).all()
    ]
    seg = MeetingTranscriptSegment
    segments = [
        SegmentRow(m, c, float(sec or 0))
        for m, c, sec in db.execute(
            select(seg.meeting_id, seg.matched_contact_id, func.sum(seg.end_sec - seg.start_sec))
            .where(
                seg.meeting_id.in_(completed),
                seg.is_command.is_(False),
                seg.is_chatter.is_(False),
                seg.is_confidential.is_(False),
            )
            .group_by(seg.meeting_id, seg.matched_contact_id)
        ).all()
    ]
    # Voice-match quality since each contact's current voice sample: pipeline
    # matches only (owner corrections have no score), from transcripts generated
    # after the sample was recorded.
    dur = seg.end_sec - seg.start_sec
    voice_scores = [
        VoiceScoreRow(c, m, float(w or 0), float(sec or 0))
        for c, m, w, sec in db.execute(
            select(seg.matched_contact_id, seg.meeting_id, func.sum(seg.match_score * dur), func.sum(dur))
            .join(Contact, Contact.id == seg.matched_contact_id)
            .join(MeetingTranscript, MeetingTranscript.meeting_id == seg.meeting_id)
            .where(
                seg.meeting_id.in_(completed),
                seg.is_command.is_(False),
                seg.is_chatter.is_(False),
                seg.is_confidential.is_(False),
                seg.match_score.isnot(None),
                seg.name_source != "manual",
                (Contact.voice_recorded_at.is_(None))
                | (MeetingTranscript.generated_at >= Contact.voice_recorded_at),
            )
            .group_by(seg.matched_contact_id, seg.meeting_id)
        ).all()
    ]
    contacts = [(c, n) for c, n in db.execute(select(Contact.id, Contact.name)).all()]
    return ParticipantStatsOut(
        **aggregate_participant_stats(contacts, meetings, attendance, segments, voice_scores)
    )
