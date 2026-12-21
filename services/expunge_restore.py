"""Owner brings back an expunged statement (Minutes -> "Restore" on a blue line).

The statement becomes a normal line again: back in the stats, insights, topics and
voice cards. The stored plain-text transcript already keeps expunged lines, so it
doesn't change. The AI summary is not regenerated (that needs the internet).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from models.meeting_transcript_segment import MeetingTranscriptSegment


def restore_expunged(db: Session, meeting_id: str, segment_id: str) -> bool:
    """Un-expunge one statement; returns True if it changed.

    Raises LookupError if it isn't a statement of this meeting (commands and
    confidential parts count as not found).
    """
    seg = db.get(MeetingTranscriptSegment, segment_id)
    if seg is None or seg.meeting_id != meeting_id or seg.is_command or seg.is_confidential:
        raise LookupError("Transcript statement not found")
    if not seg.is_expunged:
        return False
    seg.is_expunged = False
    db.commit()
    return True
