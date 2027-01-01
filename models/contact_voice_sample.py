from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base


class ContactVoiceSample(Base):
    """One recorded voice intro of a contact.

    A contact keeps up to `VOICE_SAMPLES_MAX` of these (oldest first). The active
    one is mirrored onto the Contact row (`voice_file_path`,
    `voice_embedding_json`, ...), which is what the meeting pipeline reads.
    """

    __tablename__ = "contact_voice_samples"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    contact_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("contacts.id", ondelete="CASCADE"), index=True
    )
    file_path: Mapped[str] = mapped_column(String(1024))
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    embedding_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    spoken_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    spoken_name_source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    recorded_at: Mapped[datetime] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    contact = relationship("Contact", back_populates="voice_samples")
