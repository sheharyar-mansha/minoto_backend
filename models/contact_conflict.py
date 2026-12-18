from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base


class ContactConflict(Base):
    """"Keep me out of meetings with Y": a member asked not to share a meeting
    with another member.

    Created by a spoken command during a meeting (``source='voice'``, see
    ``pipeline.conflicts``) or added by the owner by hand (``source='manual'``).
    The app warns, both ways, when the two are selected for the same new meeting.
    Resolving (making up, owner undo/remove) sets ``resolved_at``; rows are kept
    so the minutes can still show what happened.
    """

    __tablename__ = "contact_conflicts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    said_by_contact_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("contacts.id", ondelete="CASCADE"), index=True
    )
    about_contact_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("contacts.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[str] = mapped_column(String(16), default="voice")  # 'voice' | 'manual'
    meeting_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("meetings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    segment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("meeting_transcript_segments.id", ondelete="SET NULL"), nullable=True
    )
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)  # the words spoken
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    resolved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 'voice' (made up in a meeting) | 'manual' (owner removed) | 'undo' (owner
    # undid a wrongly detected command from the minutes).
    resolved_source: Mapped[str | None] = mapped_column(String(16), nullable=True)
    resolved_meeting_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("meetings.id", ondelete="SET NULL"), nullable=True, index=True
    )

    said_by = relationship("Contact", foreign_keys=[said_by_contact_id])
    about = relationship("Contact", foreign_keys=[about_contact_id])
    meeting = relationship("Meeting", foreign_keys=[meeting_id])

    @property
    def is_active(self) -> bool:
        return self.resolved_at is None
