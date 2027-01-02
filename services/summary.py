"""On-demand AI summary (the "Generate summary" button).

Written from the transcript AS IT IS NOW, so statements the owner restored
(Undo an Expunge) and fixed speakers are included. Expunged statements, command
utterances, tea/coffee side talk and confidential parts are left out, as in the
automatic summary. This is the only step that needs internet.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from config.settings import settings
from models import Meeting, MeetingTranscript, MeetingTranscriptSegment

log = logging.getLogger(__name__)


class SummaryError(Exception):
    """Raised with an HTTP status and a message the app can show."""

    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


@dataclass
class _Seg:
    text: str
    speaker_name: str
    important: bool = False


def generate_summary_now(db: Session, meeting_id: str) -> None:
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        raise SummaryError(404, "Meeting not found")
    tx = db.get(MeetingTranscript, meeting_id)
    if tx is None or tx.status != "completed":
        raise SummaryError(400, "The transcript is not ready yet.")

    rows = db.scalars(
        select(MeetingTranscriptSegment)
        .where(MeetingTranscriptSegment.meeting_id == meeting_id)
        .order_by(MeetingTranscriptSegment.start_sec.asc(), MeetingTranscriptSegment.end_sec.asc())
    ).all()
    usable = [
        r for r in rows
        if r.text.strip()
        and not r.is_command and not r.is_expunged and not r.is_chatter and not r.is_confidential
    ]
    if not usable:
        raise SummaryError(400, "There is nothing left to summarise in this meeting.")
    if not settings.GEMINI_API_KEY:
        raise SummaryError(503, "The summary service is not set up on the server.")

    segs = [
        _Seg(
            text=r.text,
            speaker_name=r.label_name,
            important=settings.IMPORTANT_IN_SUMMARY and bool(r.is_important),
        )
        for r in usable
    ]
    try:
        from pipeline.minutes.gemini_minutes import generate_minutes

        draft = generate_minutes(segs, meeting.title)
    except Exception:
        log.exception("On-demand summary failed for meeting=%s.", meeting_id)
        raise SummaryError(
            503, "Could not generate the summary. Check the internet connection and try again."
        ) from None
    tx.minutes_json = json.dumps(dataclasses.asdict(draft))
    db.commit()
