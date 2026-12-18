"""Owner correction of a transcript statement's speaker (Minutes → long-press a line).

Pure helpers + one DB function, so the selection logic is unit-testable.
A corrected statement gets ``name_source="manual"`` so the app shows it as
confirmed (not red) and can mark it as edited.

Note: corrections live on the transcript segments, so regenerating the
transcript replaces them with fresh pipeline output.
"""

from __future__ import annotations

from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from models.meeting_transcript import MeetingTranscript
from models.meeting_transcript_segment import MeetingTranscriptSegment
from pipeline import OUTSIDER_LABEL
from pipeline.assemble import format_merged_text

# A statement nobody in the meeting said (no enrolled voice match).
UNKNOWN_LABEL = OUTSIDER_LABEL


class _Seg(Protocol):
    id: str
    matched_contact_id: str | None
    label_name: str
    is_command: bool


def segments_to_relabel(segments: list[_Seg], target: _Seg, apply_to_matching: bool) -> list[_Seg]:
    """The target statement, or — with ``apply_to_matching`` — every statement
    currently shown under the same speaker (same contact, or for unidentified
    speakers the same label, e.g. all "OutSider 2" lines)."""
    if not apply_to_matching:
        return [target]

    def same(s: _Seg) -> bool:
        if s.is_command:
            return False
        if target.matched_contact_id:
            return s.matched_contact_id == target.matched_contact_id
        return s.matched_contact_id is None and s.label_name == target.label_name

    return [s for s in segments if same(s)]


def display_name(contact) -> str:
    return (contact.spoken_name or contact.name or "").strip() or contact.name


def apply_speaker_correction(
    db: Session,
    meeting,
    segment_id: str,
    contact_id: str | None,
    apply_to_matching: bool,
) -> int:
    """Relabel statement(s) of ``meeting``; returns how many changed.

    Raises LookupError if the segment isn't in this meeting and ValueError if the
    contact isn't one of the meeting's participants.
    """
    segs = list(
        db.scalars(
            select(MeetingTranscriptSegment).where(MeetingTranscriptSegment.meeting_id == meeting.id)
        ).all()
    )
    target = next((s for s in segs if s.id == segment_id), None)
    if target is None or target.is_command or target.is_confidential:
        raise LookupError("Transcript statement not found")

    contact = None
    if contact_id is not None:
        contact = next((c for c in meeting.contacts if c.id == contact_id), None)
        if contact is None:
            raise ValueError("That person is not a participant of this meeting")

    chosen = segments_to_relabel(segs, target, apply_to_matching)
    for s in chosen:
        s.matched_contact_id = contact.id if contact else None
        s.label_name = display_name(contact) if contact else UNKNOWN_LABEL
        s.name_source = "manual"
        s.match_status = "matched" if contact else "unknown"
        s.match_score = None

    tx = db.get(MeetingTranscript, meeting.id)
    if tx is not None:
        ordered = sorted(
            (s for s in segs if not s.is_command and not s.is_chatter and not s.is_confidential), key=lambda s: (s.start_sec, s.end_sec))
        tx.merged_text = format_merged_text(
            [{"start": s.start_sec, "label_name": s.label_name, "text": s.text} for s in ordered]
        )
    db.commit()
    return len(chosen)
