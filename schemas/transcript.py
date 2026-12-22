from datetime import datetime

from pydantic import BaseModel, Field


class MeetingTranscriptSegmentOut(BaseModel):
    id: str | None = None  # used to correct the speaker of one statement
    start_sec: float = Field(ge=0)
    end_sec: float = Field(ge=0)
    text: str
    confidence: float | None = None
    matched_contact_id: str | None = None
    label_name: str  # name rendered in the app
    name_source: str  # 'spoken' | 'fallback' | 'manual' (corrected by the owner)
    match_status: str  # 'matched' | 'unknown'
    match_score: float | None = None
    is_overlap: bool = False
    is_expunged: bool = False  # redacted by a spoken command — app renders it blue
    is_chatter: bool = False  # tea/coffee side talk — app hides it or highlights it
    is_important: bool = False  # marked "important" — app tags it and lists it in a card


class MeetingMinutesOut(BaseModel):
    summary: str = ""
    decisions: list[str] = Field(default_factory=list)
    action_items: list[dict] = Field(default_factory=list)


class MeetingTranscriptOut(BaseModel):
    meeting_id: str
    status: str
    pipeline_version: str | None = None
    pipeline_stage: str | None = None
    generated_at: datetime | None = None
    merged_text: str | None = None
    error_message: str | None = None
    minutes: MeetingMinutesOut | None = None
    segments: list[MeetingTranscriptSegmentOut] = Field(default_factory=list)
    confidential_count: int = 0  # "off the record" pieces, behind the owner's password


class SpeakerCorrectionIn(BaseModel):
    # A participant of the meeting, or null to mark the statement "OutSider".
    contact_id: str | None = None
    # Also relabel every other statement currently shown under the same speaker.
    apply_to_matching: bool = False


class ImportantMarkIn(BaseModel):
    important: bool = True  # false = unmark
