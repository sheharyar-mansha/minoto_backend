from pydantic import BaseModel


class StatsSummaryOut(BaseModel):
    total_recorded: int  # completed meetings
    meetings_this_week: int


class ParticipantLastMeetingOut(BaseModel):
    id: str
    title: str
    date_label: str


class ParticipantStatsItemOut(BaseModel):
    contact_id: str
    name: str
    meetings_joined: int
    speaking_seconds: float
    # Share of all speech in the meetings they joined; None if no transcripts yet.
    speaking_share_pct: float | None
    last_meeting: ParticipantLastMeetingOut | None
    # Duration-weighted voice-match score since their current voice sample; None = no data.
    voice_match_avg: float | None = None
    # Matches have been weak over enough speech: suggest re-recording the voice sample.
    voice_needs_rerecord: bool = False


class ParticipantStatsOut(BaseModel):
    total_meetings: int  # completed meetings
    total_recorded_seconds: int
    participants: list[ParticipantStatsItemOut]
