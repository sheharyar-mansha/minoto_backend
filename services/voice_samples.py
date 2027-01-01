"""Keep the last N voice intros per contact (N = settings.VOICE_SAMPLES_MAX).

The active sample is mirrored onto the Contact row (`voice_file_path`,
`voice_embedding_json`, ...), which is all the meeting pipeline reads, so
matching works exactly as before. Samples are ordered oldest first.

Recording a new intro always adds a sample and makes it the active one:
  * while fewer than N are stored it is simply added;
  * when N are stored the caller either names the one it replaces
    (`replace_sample_id`), lets the server drop the oldest (`ask_replace=False`,
    the old one-sample behaviour), or keeps N+1 for a moment so the owner can
    pick one to delete (`ask_replace=True`). A later upload first trims back
    to N, so an unanswered choice never piles up.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from config.settings import settings
from models.contact import Contact
from models.contact_voice_sample import ContactVoiceSample
from services.storage import remove_file_if_exists
from utils.ids import new_id


def max_samples() -> int:
    return max(1, int(settings.VOICE_SAMPLES_MAX))


def ordered(contact: Contact) -> list[ContactVoiceSample]:
    """Oldest first (recorded time, then insert time)."""
    return sorted(
        contact.voice_samples,
        key=lambda s: (s.recorded_at or datetime.min, s.created_at or datetime.min, s.id),
    )


def ensure_legacy_sample(db: Session, contact: Contact) -> None:
    """A contact enrolled before samples were kept gets its one clip as sample #1."""
    if contact.voice_samples or not contact.has_voice_sample or not contact.voice_file_path:
        return
    sample = ContactVoiceSample(
        id=new_id(),
        contact_id=contact.id,
        file_path=contact.voice_file_path,
        duration_seconds=contact.voice_duration_seconds,
        embedding_json=contact.voice_embedding_json,
        spoken_name=contact.spoken_name,
        spoken_name_source=contact.spoken_name_source,
        recorded_at=contact.voice_recorded_at or contact.created_at or datetime.now(),
    )
    contact.voice_samples.append(sample)
    contact.active_voice_sample_id = sample.id
    db.flush()


def active_id(contact: Contact) -> str | None:
    samples = contact.voice_samples
    if contact.active_voice_sample_id and any(s.id == contact.active_voice_sample_id for s in samples):
        return contact.active_voice_sample_id
    # Fall back to the sample whose file the contact row points at, else the newest.
    for s in samples:
        if s.file_path == contact.voice_file_path:
            return s.id
    rest = ordered(contact)
    return rest[-1].id if rest else None


def activate(contact: Contact, sample: ContactVoiceSample) -> None:
    """Make `sample` the one used for recognition. The transcript name is kept."""
    contact.active_voice_sample_id = sample.id
    contact.voice_file_path = sample.file_path
    contact.voice_duration_seconds = sample.duration_seconds
    contact.voice_embedding_json = sample.embedding_json
    contact.voice_recorded_at = sample.recorded_at
    contact.has_voice_sample = True


def _clear_voice(contact: Contact) -> None:
    contact.active_voice_sample_id = None
    contact.voice_file_path = None
    contact.voice_duration_seconds = None
    contact.voice_embedding_json = None
    contact.voice_recorded_at = None
    contact.has_voice_sample = False


def delete_sample(db: Session, contact: Contact, sample: ContactVoiceSample) -> None:
    """Remove one sample and its file. If it was active, the newest left takes over."""
    was_active = active_id(contact) == sample.id
    path = sample.file_path
    contact.voice_samples.remove(sample)
    db.delete(sample)
    db.flush()
    if not any(s.file_path == path for s in contact.voice_samples):
        remove_file_if_exists(path)
    if was_active:
        rest = ordered(contact)
        if rest:
            activate(contact, rest[-1])
        else:
            _clear_voice(contact)


def trim_to(db: Session, contact: Contact, limit: int) -> None:
    """Drop the oldest non-active samples until at most `limit` remain."""
    keep = active_id(contact)
    for s in ordered(contact):
        if len(contact.voice_samples) <= limit:
            break
        if s.id != keep:
            delete_sample(db, contact, s)


def add_sample(
    db: Session,
    contact: Contact,
    *,
    file_path: str,
    duration_seconds: int | None,
    enrollment: dict,
    replace_sample_id: str | None = None,
    ask_replace: bool = False,
) -> ContactVoiceSample:
    """Store a freshly enrolled intro as the newest, active sample."""
    ensure_legacy_sample(db, contact)
    limit = max_samples()
    replace = None
    if replace_sample_id:
        replace = next((s for s in contact.voice_samples if s.id == replace_sample_id), None)
        if replace is None:
            raise LookupError("voice sample not found")
    # An earlier unanswered "which one to replace?" leaves N+1: tidy it first.
    trim_to(db, contact, limit)

    sample = ContactVoiceSample(
        id=new_id(),
        contact_id=contact.id,
        file_path=file_path,
        duration_seconds=duration_seconds,
        embedding_json=enrollment.get("embedding_json"),
        spoken_name=enrollment.get("spoken_name"),
        spoken_name_source=enrollment.get("spoken_name_source"),
        recorded_at=datetime.now(),
    )
    contact.voice_samples.append(sample)
    db.flush()
    activate(contact, sample)
    # A new recording re-reads the name, as before (the owner confirms it next).
    contact.spoken_name = sample.spoken_name
    contact.spoken_name_source = sample.spoken_name_source

    if replace is not None and replace in contact.voice_samples:
        delete_sample(db, contact, replace)
    if not ask_replace:
        trim_to(db, contact, limit)
    return sample


def needs_replacement(contact: Contact) -> bool:
    return len(contact.voice_samples) > max_samples()


def delete_all_files(contact: Contact) -> None:
    paths = {s.file_path for s in contact.voice_samples}
    if contact.voice_file_path:
        paths.add(contact.voice_file_path)
    for p in paths:
        remove_file_if_exists(p)
