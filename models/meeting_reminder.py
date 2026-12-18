from datetime import datetime

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base


class MeetingReminder(Base):
    """A meeting "time capsule": a line from a meeting the owner is reminded of later.

    Created by a spoken "remind us of this on 23rd Dec / at 5 pm / in 3 months"
    (``source='voice'``, see ``pipeline.reminders``) or from the app by
    long-pressing a line (``source='manual'``). The phone schedules a local
    notification for ``fire_at`` (owner only). The target line is copied
    (text / speaker / time) so the reminder survives a transcript re-run.
    """

    __tablename__ = "meeting_reminders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    meeting_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("meetings.id", ondelete="CASCADE"), index=True
    )
    source: Mapped[str] = mapped_column(String(16), default="voice")  # 'voice' | 'manual'

    # The spoken command (voice only).
    command_segment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("meeting_transcript_segments.id", ondelete="SET NULL"), nullable=True
    )
    command_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    when_text: Mapped[str | None] = mapped_column(String(255), nullable=True)  # "on 23 dec at 10 am"
    said_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    # The line it reminds of ("this").
    target_segment_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("meeting_transcript_segments.id", ondelete="SET NULL"), nullable=True
    )
    target_text: Mapped[str] = mapped_column(Text, default="")
    target_speaker: Mapped[str | None] = mapped_column(String(255), nullable=True)
    target_start_sec: Mapped[float | None] = mapped_column(Float, nullable=True)

    fire_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), default="scheduled")  # scheduled | unscheduled | cancelled
    edited: Mapped[bool] = mapped_column(Boolean, default=False)  # owner changed time / cancelled

    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, server_default=func.now(), onupdate=func.now()
    )

    meeting = relationship("Meeting")
