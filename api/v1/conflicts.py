"""Member conflicts: "I don't want to be in a meeting with X" (owner only).

Created from spoken commands by the transcript pipeline (``pipeline.conflicts``)
or added here by hand. The app reads the active list to warn when two such
people are picked for one meeting, and a meeting's list for its minutes.
"""

from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from api.deps import get_current_user
from db.session import get_db
from models.contact import Contact
from models.contact_conflict import ContactConflict
from models.user import User
from schemas.conflicts import ConflictCreate, ConflictOut, ConflictsOut
from services.conflicts import active_between, list_conflicts
from utils.ids import new_id

router = APIRouter(prefix="/conflicts", tags=["conflicts"])


def _out(row: ContactConflict) -> ConflictOut:
    meeting = row.meeting
    return ConflictOut(
        id=row.id,
        said_by_contact_id=row.said_by_contact_id,
        said_by_name=row.said_by.name if row.said_by else "Unknown",
        about_contact_id=row.about_contact_id,
        about_name=row.about.name if row.about else "Unknown",
        source=row.source,
        meeting_id=row.meeting_id,
        meeting_title=meeting.title if meeting else None,
        meeting_date=meeting.meeting_date if meeting else None,
        quote=row.quote,
        created_at=row.created_at,
        active=row.is_active,
        resolved_at=row.resolved_at,
        resolved_source=row.resolved_source,
        resolved_meeting_id=row.resolved_meeting_id,
    )


@router.get("", response_model=ConflictsOut)
def get_conflicts(
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    meeting_id: Annotated[str | None, Query()] = None,
) -> ConflictsOut:
    """Active conflicts; with ``meeting_id``, every conflict that meeting
    created or resolved (active or not), for its minutes."""
    return ConflictsOut(conflicts=[_out(r) for r in list_conflicts(db, meeting_id)])


@router.post("", response_model=ConflictOut, status_code=status.HTTP_201_CREATED)
def create_conflict(
    body: ConflictCreate,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
) -> ConflictOut:
    """Add a conflict by hand. Returns the existing one if already active."""
    if body.said_by_contact_id == body.about_contact_id:
        raise HTTPException(422, "A member can't avoid themselves.")
    for cid in (body.said_by_contact_id, body.about_contact_id):
        if db.get(Contact, cid) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Member not found.")
    existing = active_between(db, body.said_by_contact_id, body.about_contact_id)
    if existing is not None:
        return _out(existing)
    row = ContactConflict(
        id=new_id(),
        said_by_contact_id=body.said_by_contact_id,
        about_contact_id=body.about_contact_id,
        source="manual",
        quote=(body.quote or "").strip() or None,
        created_at=datetime.now(),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _out(row)


@router.delete("/{conflict_id}", response_model=ConflictOut)
def resolve_conflict(
    conflict_id: str,
    user: Annotated[User, Depends(get_current_user)],
    db: Annotated[Session, Depends(get_db)],
    reason: Annotated[Literal["manual", "undo"], Query()] = "manual",
) -> ConflictOut:
    """End a conflict: ``reason=undo`` when the command was detected wrongly
    (from the minutes), ``manual`` when the owner removes it. The row is kept
    so the minutes can still show it."""
    row = db.get(ContactConflict, conflict_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conflict not found.")
    if row.resolved_at is None:
        row.resolved_at = datetime.now()
        row.resolved_source = reason
        db.commit()
        db.refresh(row)
    return _out(row)
