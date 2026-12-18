from datetime import date, datetime

from pydantic import BaseModel, Field


class ConflictOut(BaseModel):
    id: str
    said_by_contact_id: str
    said_by_name: str
    about_contact_id: str
    about_name: str
    source: str  # 'voice' | 'manual'
    meeting_id: str | None
    meeting_title: str | None
    meeting_date: date | None
    quote: str | None
    created_at: datetime
    active: bool
    resolved_at: datetime | None
    resolved_source: str | None  # 'voice' | 'manual' | 'undo'
    resolved_meeting_id: str | None


class ConflictsOut(BaseModel):
    conflicts: list[ConflictOut]


class ConflictCreate(BaseModel):
    said_by_contact_id: str = Field(min_length=1)
    about_contact_id: str = Field(min_length=1)
    quote: str | None = Field(default=None, max_length=1000)
