"""Confidential information said in a meeting ("off the record" … "back on the record").

It never appears in the transcript, the summary or the stats. The owner can see
it here only after re-entering their own password. Members (member-login tokens)
are rejected by ``get_current_user``.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.deps import get_current_user
from db.session import get_db
from models.meeting import Meeting
from models.meeting_transcript_segment import MeetingTranscriptSegment as Seg
from models.user import User
from schemas.confidential import (
    ConfidentialCountOut,
    ConfidentialItemOut,
    ConfidentialOut,
    ConfidentialUnlockIn,
)
from services.security import verify_password

router = APIRouter(prefix="/meetings", tags=["confidential"])

_CONFIDENTIAL = (Seg.is_confidential.is_(True), Seg.is_command.is_(False))


@router.get("/{meeting_id}/confidential", response_model=ConfidentialCountOut)
def confidential_count(
    meeting_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ConfidentialCountOut:
    """How many confidential pieces a meeting has (decides whether the app shows
    the button). No content."""
    if db.get(Meeting, meeting_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    n = db.scalar(select(func.count()).select_from(Seg).where(Seg.meeting_id == meeting_id, *_CONFIDENTIAL))
    return ConfidentialCountOut(meeting_id=meeting_id, count=int(n or 0))


@router.post("/{meeting_id}/confidential", response_model=ConfidentialOut)
def unlock_confidential(
    meeting_id: str,
    body: ConfidentialUnlockIn,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ConfidentialOut:
    """The confidential pieces with their speaker tags, after the owner re-enters
    their password. Nothing is cached or logged."""
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    if not verify_password(body.owner_password, user.hashed_password):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Incorrect password")
    rows = db.scalars(
        select(Seg).where(Seg.meeting_id == meeting_id, *_CONFIDENTIAL).order_by(Seg.start_sec, Seg.end_sec)
    ).all()
    return ConfidentialOut(
        meeting_id=meeting.id,
        title=meeting.title,
        items=[
            ConfidentialItemOut(
                id=r.id,
                start_sec=max(0.0, float(r.start_sec)),
                end_sec=max(0.0, float(r.end_sec)),
                label_name=r.label_name,
                matched_contact_id=r.matched_contact_id,
                match_status=r.match_status,
                text=r.text,
            )
            for r in rows
        ],
    )
