"""Owner marks or unmarks a statement as important by hand (Minutes -> star button).

For a statement the spoken "mark that as important" missed, or one it marked by
mistake. The AI summary is not regenerated (that needs the internet).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from models.meeting_transcript_segment import MeetingTranscriptSegment


def set_important(db: Session, meeting_id: str, segment_id: str, important: bool) -> bool:
    """Set ``is_important`` on one statement; returns True if it changed.

    Raises LookupError if it isn't a statement of this meeting (commands and
    confidential parts count as not found).
    """
    seg = db.get(MeetingTranscriptSegment, segment_id)
    if seg is None or seg.meeting_id != meeting_id or seg.is_command or seg.is_confidential:
        raise LookupError("Transcript statement not found")
    if bool(seg.is_important) == important:
        return False
    seg.is_important = important
    db.commit()
    return True
