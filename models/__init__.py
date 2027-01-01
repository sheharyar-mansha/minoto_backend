"""ORM models — importing this package registers every table with Base.metadata."""

from models.contact import Contact
from models.contact_conflict import ContactConflict
from models.contact_voice_sample import ContactVoiceSample
from models.meeting import Meeting
from models.meeting_contact import meeting_contacts
from models.meeting_recording import MeetingRecording
from models.meeting_reminder import MeetingReminder
from models.meeting_transcript import MeetingTranscript
from models.meeting_transcript_segment import MeetingTranscriptSegment
from models.user import User

__all__ = [
    "User",
    "Contact",
    "ContactConflict",
    "ContactVoiceSample",
    "Meeting",
    "meeting_contacts",
    "MeetingRecording",
    "MeetingReminder",
    "MeetingTranscript",
    "MeetingTranscriptSegment",
]
