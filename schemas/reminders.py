from datetime import datetime

from pydantic import BaseModel, Field


class ReminderOut(BaseModel):
    id: str
    meeting_id: str
    meeting_title: str | None
    source: str  # 'voice' | 'manual'
    when_text: str | None  # the spoken words, e.g. "on 23 dec at 10 am"
    said_at: datetime | None
    target_segment_id: str | None
    target_text: str
    target_speaker: str | None
    target_start_sec: float | None
    fire_at: datetime | None  # local time, no zone (same clock as the meeting)
    status: str  # scheduled | unscheduled | cancelled
    edited: bool
    created_at: datetime


class RemindersOut(BaseModel):
    reminders: list[ReminderOut]


class ReminderCreate(BaseModel):
    meeting_id: str = Field(min_length=1)
    segment_id: str = Field(min_length=1)
    fire_at: datetime


class ReminderUpdate(BaseModel):
    fire_at: datetime
