from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from api.deps import get_current_user
from db.session import get_db
from models.meeting import Meeting
from models.meeting_transcript import MeetingTranscript
from models.user import User
from schemas.transcript import MeetingTranscriptOut, SpeakerCorrectionIn
from services.meeting_present import load_meeting_with_contacts
from services.speaker_correction import apply_speaker_correction
from services.transcript_jobs import run_generate_meeting_transcript_task
from services.transcript_present import serialize_transcript

router = APIRouter(prefix="/meetings", tags=["meeting-transcripts"])


@router.get("/{meeting_id}/transcript", response_model=MeetingTranscriptOut)
def get_meeting_transcript(
    meeting_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MeetingTranscriptOut:
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    return serialize_transcript(db, meeting_id)


@router.patch("/{meeting_id}/transcript/segments/{segment_id}", response_model=MeetingTranscriptOut)
def correct_segment_speaker(
    meeting_id: str,
    segment_id: str,
    body: SpeakerCorrectionIn,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MeetingTranscriptOut:
    """Owner fixes who said a statement (optionally every statement shown under
    the same speaker). Returns the updated transcript. The AI summary is not
    regenerated."""
    meeting = load_meeting_with_contacts(db, meeting_id)
    if meeting is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    try:
        apply_speaker_correction(db, meeting, segment_id, body.contact_id, body.apply_to_matching)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    return serialize_transcript(db, meeting_id)


@router.post("/{meeting_id}/transcript/regenerate", status_code=status.HTTP_202_ACCEPTED)
def regenerate_meeting_transcript(
    meeting_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    background_tasks: BackgroundTasks,
) -> dict[str, str]:
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    if meeting.status != "completed" or meeting.conducted_at is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="Only completed meetings can have their transcript regenerated",
        )

    tx = db.get(MeetingTranscript, meeting_id)
    if tx is None:
        tx = MeetingTranscript(meeting_id=meeting_id, status="processing", pipeline_stage="queued")
        db.add(tx)
    else:
        tx.status = "processing"
        tx.pipeline_stage = "queued"
        tx.error_message = None
    db.commit()

    background_tasks.add_task(
        run_generate_meeting_transcript_task,
        meeting_id,
        meeting.conducted_at.isoformat(),
        meeting.final_elapsed_seconds,
    )
    return {"status": "processing"}
