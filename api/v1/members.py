"""Members = the reusable Contact roster (non-login people who attend meetings)."""

from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.deps import get_current_user
from config.settings import UPLOAD_DIR
from db.session import get_db
from models.contact import Contact
from models.user import User
from pipeline.enroll import enroll_contact_voice
from schemas.member import (
    MemberCreate,
    MemberCreatedOut,
    MemberListItem,
    MemberOut,
    MemberPasswordOut,
    MemberUpdate,
    ResetPasswordRequest,
    RevealPasswordRequest,
    VoiceSampleOut,
    VoiceSamplesOut,
)
from services import voice_samples
from services.security import verify_password
from services.storage import save_streaming_upload
from utils.ids import new_id
from utils.passwords import generate_temp_password

router = APIRouter(prefix="/members", tags=["members"])

# Below this many bytes the recording is almost certainly silent / no mic.
_MIN_VOICE_BYTES = 512


def _get_contact_or_404(db: Session, member_id: str) -> Contact:
    contact = db.get(Contact, member_id)
    if contact is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Member not found")
    return contact


def _email_in_use(db: Session, email: str, *, exclude_id: str | None = None) -> bool:
    stmt = select(Contact.id).where(func.lower(Contact.email) == email)
    if exclude_id is not None:
        stmt = stmt.where(Contact.id != exclude_id)
    return db.scalars(stmt).first() is not None


def resolve_manual_spoken_name(raw: str) -> tuple[str | None, str | None]:
    """Normalize an owner-entered spoken name into (spoken_name, spoken_name_source).

    A non-empty value is kept (trimmed) and marked "manual"; an empty/whitespace
    value clears the spoken name so the transcript falls back to the roster name.
    """
    cleaned = raw.strip()
    if cleaned:
        return cleaned, "manual"
    return None, None


@router.get("", response_model=list[MemberListItem])
def list_members(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> list[MemberListItem]:
    stmt = select(Contact).order_by(Contact.name.asc(), Contact.created_at.asc())
    if q and q.strip():
        term = f"%{q.strip()}%"
        stmt = stmt.where((Contact.name.ilike(term)) | (Contact.email.ilike(term)))
    rows = db.scalars(stmt.offset(skip).limit(limit)).all()
    return [MemberListItem.model_validate(r) for r in rows]


@router.post("", response_model=MemberCreatedOut, status_code=status.HTTP_201_CREATED)
def create_member(
    body: MemberCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MemberCreatedOut:
    email = str(body.email).strip().lower()
    if _email_in_use(db, email):
        raise HTTPException(status.HTTP_409_CONFLICT, detail="A member with this email already exists")
    # Provision a read-only login account with a one-time temp password. Harmless
    # when the app's user-accounts flag is off (nothing surfaces it).
    temp = generate_temp_password()
    contact = Contact(
        id=new_id(),
        name=body.name.strip(),
        email=email,
        temp_password=temp,
        must_set_password=True,
    )
    db.add(contact)
    db.commit()
    db.refresh(contact)
    out = MemberCreatedOut.model_validate(contact)
    out.temp_password = temp  # shown once to the owner
    return out


def _reauth_owner(user: User, password: str) -> None:
    """Re-verify the owner's own password before revealing/resetting a secret."""
    if not verify_password(password, user.hashed_password):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, detail="Incorrect admin password")


def _password_status(contact: Contact) -> str:
    if contact.must_set_password and contact.temp_password:
        return "pending"
    if contact.has_set_own_password:
        return "set"
    return "none"


@router.post("/{member_id}/reveal-password", response_model=MemberPasswordOut)
def reveal_member_password(
    member_id: str,
    body: RevealPasswordRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MemberPasswordOut:
    """Owner views a member's one-time temp password — gated by the owner's password."""
    contact = _get_contact_or_404(db, member_id)
    _reauth_owner(user, body.owner_password)
    status_ = _password_status(contact)
    return MemberPasswordOut(
        member_id=contact.id,
        email=contact.email,
        status=status_,
        temp_password=contact.temp_password if status_ == "pending" else None,
    )


@router.post("/{member_id}/reset-password", response_model=MemberPasswordOut)
def reset_member_password(
    member_id: str,
    body: ResetPasswordRequest,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MemberPasswordOut:
    """Regenerate a member's one-time temp password — gated by the owner's password."""
    contact = _get_contact_or_404(db, member_id)
    _reauth_owner(user, body.owner_password)
    temp = generate_temp_password()
    contact.temp_password = temp
    contact.hashed_password = None
    contact.must_set_password = True
    contact.password_set_at = None
    db.add(contact)
    db.commit()
    db.refresh(contact)
    return MemberPasswordOut(
        member_id=contact.id, email=contact.email, status="pending", temp_password=temp
    )


@router.get("/{member_id}", response_model=MemberOut)
def get_member(
    member_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MemberOut:
    return MemberOut.model_validate(_get_contact_or_404(db, member_id))


@router.patch("/{member_id}", response_model=MemberOut)
def update_member(
    member_id: str,
    body: MemberUpdate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> MemberOut:
    contact = _get_contact_or_404(db, member_id)
    if body.name is not None:
        contact.name = body.name.strip()
    if body.email is not None:
        email = str(body.email).strip().lower()
        if _email_in_use(db, email, exclude_id=contact.id):
            raise HTTPException(status.HTTP_409_CONFLICT, detail="A member with this email already exists")
        contact.email = email
    if body.spoken_name is not None:
        # Owner confirmed/corrected the name heard in the enrollment clip.
        contact.spoken_name, contact.spoken_name_source = resolve_manual_spoken_name(
            body.spoken_name
        )
    db.add(contact)
    db.commit()
    db.refresh(contact)
    return MemberOut.model_validate(contact)


@router.delete("/{member_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_member(
    member_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> None:
    contact = _get_contact_or_404(db, member_id)
    voice_samples.delete_all_files(contact)
    db.delete(contact)
    db.commit()


@router.post("/{member_id}/voice", response_model=MemberOut)
async def upload_member_voice(
    member_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    file: UploadFile = File(...),
    duration_seconds: Annotated[int | None, Query(ge=0)] = None,
    replace_sample_id: Annotated[str | None, Query(max_length=36)] = None,
    ask_replace: bool = False,
) -> MemberOut:
    """Record a new voice intro and run enrollment.

    The member keeps up to VOICE_SAMPLES_MAX samples; the new one becomes the
    active one (used to recognise them). While the list is not full it is simply
    added. When it is full: `replace_sample_id` replaces that sample;
    `ask_replace=true` keeps it one over so the owner can pick which to delete
    (see GET .../voice-samples `needs_replacement`); otherwise the oldest goes.
    """
    contact = _get_contact_or_404(db, member_id)
    if replace_sample_id and not any(s.id == replace_sample_id for s in contact.voice_samples):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Voice sample not found")

    ext = Path(file.filename or "sample").suffix or ".m4a"
    rel = f"contact_voice/{contact.id}/{new_id()}{ext}"
    dest = UPLOAD_DIR / rel
    save_streaming_upload(file, dest)
    if dest.stat().st_size < _MIN_VOICE_BYTES:
        dest.unlink(missing_ok=True)
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            detail="Voice file is too small — the recording is likely silent.",
        )

    enrollment = enroll_contact_voice(dest)
    voice_samples.add_sample(
        db,
        contact,
        file_path=rel,
        duration_seconds=duration_seconds,
        enrollment=enrollment,
        replace_sample_id=replace_sample_id,
        ask_replace=ask_replace,
    )
    db.add(contact)
    db.commit()
    db.refresh(contact)
    return MemberOut.model_validate(contact)


def _samples_out(contact: Contact) -> VoiceSamplesOut:
    active = voice_samples.active_id(contact)
    return VoiceSamplesOut(
        member_id=contact.id,
        max_samples=voice_samples.max_samples(),
        active_sample_id=active,
        needs_replacement=voice_samples.needs_replacement(contact),
        samples=[
            VoiceSampleOut(
                id=s.id,
                recorded_at=s.recorded_at,
                duration_seconds=s.duration_seconds,
                spoken_name=s.spoken_name,
                is_active=s.id == active,
            )
            for s in voice_samples.ordered(contact)
        ],
    )


def _get_sample_or_404(contact: Contact, sample_id: str):
    sample = next((s for s in contact.voice_samples if s.id == sample_id), None)
    if sample is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Voice sample not found")
    return sample


@router.get("/{member_id}/voice-samples", response_model=VoiceSamplesOut)
def list_member_voice_samples(
    member_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> VoiceSamplesOut:
    """The member's stored voice intros, oldest first, and which one is active."""
    contact = _get_contact_or_404(db, member_id)
    if not contact.voice_samples and contact.has_voice_sample:
        voice_samples.ensure_legacy_sample(db, contact)
        db.commit()
        db.refresh(contact)
    return _samples_out(contact)


@router.get("/{member_id}/voice-samples/{sample_id}/audio")
def download_member_voice_sample(
    member_id: str,
    sample_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> FileResponse:
    """Stream one stored voice intro (auth required)."""
    contact = _get_contact_or_404(db, member_id)
    sample = _get_sample_or_404(contact, sample_id)
    path = UPLOAD_DIR / sample.file_path
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Voice file is missing")
    return FileResponse(path, filename=path.name)


@router.post("/{member_id}/voice-samples/{sample_id}/activate", response_model=VoiceSamplesOut)
def activate_member_voice_sample(
    member_id: str,
    sample_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> VoiceSamplesOut:
    """Use this sample to recognise the member from now on (the name is kept)."""
    contact = _get_contact_or_404(db, member_id)
    voice_samples.activate(contact, _get_sample_or_404(contact, sample_id))
    db.add(contact)
    db.commit()
    db.refresh(contact)
    return _samples_out(contact)


@router.delete("/{member_id}/voice-samples/{sample_id}", response_model=VoiceSamplesOut)
def delete_member_voice_sample(
    member_id: str,
    sample_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> VoiceSamplesOut:
    """Remove one sample (e.g. the one a new recording replaces). If it was the
    active one, the newest remaining sample takes over."""
    contact = _get_contact_or_404(db, member_id)
    voice_samples.delete_sample(db, contact, _get_sample_or_404(contact, sample_id))
    db.add(contact)
    db.commit()
    db.refresh(contact)
    return _samples_out(contact)


@router.get("/{member_id}/voice")
def download_member_voice(
    member_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> FileResponse:
    """Stream the stored voice sample (auth required), or 404 if none."""
    contact = _get_contact_or_404(db, member_id)
    if not contact.has_voice_sample or not contact.voice_file_path:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="No voice sample for this member")
    path = UPLOAD_DIR / contact.voice_file_path
    if not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Voice file is missing")
    return FileResponse(path, filename=path.name)
