from pydantic import BaseModel


class TopicMeetingOut(BaseModel):
    id: str
    title: str
    date_label: str
    snippet: str  # first statement in that meeting that mentions the topic


class RecurringTopicOut(BaseModel):
    topic: str
    meetings_count: int
    mentions: int
    meetings: list[TopicMeetingOut]  # most recent first


class RecurringTopicsOut(BaseModel):
    total_meetings: int
    topics: list[RecurringTopicOut]


class PersonStatementOut(BaseModel):
    segment_id: str
    meeting_id: str
    meeting_title: str
    date_label: str
    start_sec: float
    end_sec: float
    text: str
    is_expunged: bool
    is_overlap: bool


class PersonStatementsOut(BaseModel):
    contact_id: str
    name: str
    meetings_joined: int
    statements: list[PersonStatementOut]  # newest meeting first
