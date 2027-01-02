from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from api.deps import get_current_user
from db.session import get_db
from models.meeting import Meeting
from models.meeting_transcript import MeetingTranscript
from models.user import User
from schemas.transcript import ImportantMarkIn, MeetingTranscriptOut, SpeakerCorrectionIn
from services.expunge_restore import restore_expunged
from services.important_mark import set_important
from services.meeting_present import load_meeting_with_contacts
from services.speaker_correction import apply_speaker_correction
from services.summary import SummaryError, generate_summary_now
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


@router.get("/{meeting_id}/transcript/preview")
def preview_meeting_transcript(
    meeting_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> dict:
    """Run the transcript pipeline now and return the result WITHOUT saving it.

    Offline (no summary). Takes about as long as a regenerate (~1 min for a
    3-minute meeting); the stored transcript is left untouched.
    """
    from pipeline.runner import preview_meeting_transcript as run_preview

    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    try:
        segs = run_preview(meeting)
    except RuntimeError as e:  # no recording / file missing / empty audio
        raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=str(e)) from e

    def line(s) -> str:
        m, sec = divmod(int(s.start_sec), 60)
        tag = (
            " [command]" if s.is_command
            else " [expunged]" if s.is_expunged
            else " [confidential]" if s.is_confidential
            else " [side talk]" if s.is_chatter
            else ""
        )
        return f"[{m}:{sec:02d}] {s.label_name}: {s.text}{tag}"

    return {
        "meeting_id": meeting.id,
        "title": meeting.title,
        "saved": False,
        "transcript": [line(s) for s in segs],
        "segments": [
            {
                "start": round(s.start_sec, 2),
                "end": round(s.end_sec, 2),
                "speaker": s.label_name,
                "match_status": s.match_status,
                "match_score": None if s.match_score is None else round(s.match_score, 2),
                "text": s.text,
                "is_command": s.is_command,
                "is_expunged": s.is_expunged,
                "is_chatter": bool(s.is_chatter),
                "is_confidential": bool(s.is_confidential),
            }
            for s in segs
        ],
    }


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


@router.post(
    "/{meeting_id}/transcript/segments/{segment_id}/restore", response_model=MeetingTranscriptOut
)
def restore_expunged_segment(
    meeting_id: str,
    segment_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MeetingTranscriptOut:
    """Owner turns an expunged statement back into a normal one. Returns the
    updated transcript. The AI summary is not regenerated."""
    if db.get(Meeting, meeting_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    try:
        restore_expunged(db, meeting_id, segment_id)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    return serialize_transcript(db, meeting_id)


@router.post(
    "/{meeting_id}/transcript/segments/{segment_id}/important", response_model=MeetingTranscriptOut
)
def mark_segment_important(
    meeting_id: str,
    segment_id: str,
    body: ImportantMarkIn,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MeetingTranscriptOut:
    """Owner marks (``important: true``) or unmarks (``false``) a statement as
    important. Returns the updated transcript. The AI summary is not regenerated."""
    if db.get(Meeting, meeting_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Meeting not found")
    try:
        set_important(db, meeting_id, segment_id, body.important)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    return serialize_transcript(db, meeting_id)


@router.post("/{meeting_id}/summary", response_model=MeetingTranscriptOut)
def generate_meeting_summary(
    meeting_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MeetingTranscriptOut:
    """Owner asks for the AI summary ("Generate summary" / "Regenerate summary").
    Written from the transcript as it is now (restored statements included) and
    saved; returns the updated transcript. Needs internet; takes a few seconds."""
    try:
        generate_summary_now(db, meeting_id)
    except SummaryError as e:
        raise HTTPException(e.status_code, detail=e.detail) from e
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
