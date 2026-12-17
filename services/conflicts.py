"""Store and query member conflicts ("keep me out of meetings with X").

``apply_meeting_conflicts`` turns the actions detected in one meeting's
transcript (``pipeline.conflicts``) into ``ContactConflict`` rows. It is safe to
re-run for the same meeting (regenerating a transcript): rows that meeting
created are reused (keeping any later make-up, removal or owner undo), rows
for commands no longer heard are dropped, and conflicts that meeting resolved
are reopened before the actions are replayed in order.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from models.contact_conflict import ContactConflict
from pipeline.conflicts import ConflictAction
from utils.ids import new_id


def active_between(db: Session, said_by: str, about: str) -> ContactConflict | None:
    """The active conflict ``said_by`` -> ``about`` (one direction), if any."""
    return db.scalars(
        select(ContactConflict).where(
            ContactConflict.said_by_contact_id == said_by,
            ContactConflict.about_contact_id == about,
            ContactConflict.resolved_at.is_(None),
        )
    ).first()


def apply_meeting_conflicts(
    db: Session,
    meeting_id: str,
    actions: list[ConflictAction],
    segment_ids: list[str | None],
) -> int:
    """Store ``actions`` from ``meeting_id``; returns how many rows changed.

    ``segment_ids[i]`` is the stored id of the segment at ``segment_index`` i.
    """
    cc = ContactConflict
    # Rows this meeting created last time, by pair. Re-detected pairs reuse their
    # row, so a later make-up, a manual removal or an owner undo is kept.
    previous = {
        (r.said_by_contact_id, r.about_contact_id): r
        for r in db.scalars(select(cc).where(cc.meeting_id == meeting_id, cc.source == "voice"))
    }
    # Reopen what this meeting resolved last time; the actions resolve it again.
    for row in db.scalars(
        select(cc).where(cc.resolved_meeting_id == meeting_id, cc.resolved_source == "voice")
    ):
        row.resolved_at = None
        row.resolved_source = None
        row.resolved_meeting_id = None
    db.flush()

    changed = 0
    seen: set[tuple[str, str]] = set()
    now = datetime.now()
    for act in actions:
        pair = (act.said_by_contact_id, act.about_contact_id)
        seg_id = segment_ids[act.segment_index] if act.segment_index < len(segment_ids) else None
        if act.kind == "add":
            if pair in previous and pair not in seen:
                row = previous[pair]
                row.segment_id, row.quote = seg_id, act.quote[:1000]
                seen.add(pair)
                db.flush()
                continue
            if active_between(db, *pair) is not None:
                continue
            db.add(
                cc(
                    id=new_id(),
                    said_by_contact_id=pair[0],
                    about_contact_id=pair[1],
                    source="voice",
                    meeting_id=meeting_id,
                    segment_id=seg_id,
                    quote=act.quote[:1000],
                    created_at=now,
                )
            )
            db.flush()
            changed += 1
        else:  # remove: the speaker takes back THEIR OWN conflict only
            row = active_between(db, *pair)
            if row is None:
                continue
            row.resolved_at = now
            row.resolved_source = "voice"
            row.resolved_meeting_id = meeting_id
            db.flush()
            changed += 1
    # Commands no longer detected in this meeting: drop their rows.
    for pair, row in previous.items():
        if pair not in seen:
            db.delete(row)
            changed += 1
    db.commit()
    return changed


def list_conflicts(db: Session, meeting_id: str | None = None) -> list[ContactConflict]:
    """Active conflicts (for the member picker), or, with ``meeting_id``, every
    conflict that meeting created or resolved (for its minutes), newest first."""
    cc = ContactConflict
    q = select(cc)
    if meeting_id:
        q = q.where(or_(cc.meeting_id == meeting_id, cc.resolved_meeting_id == meeting_id))
    else:
        q = q.where(cc.resolved_at.is_(None))
    return list(db.scalars(q.order_by(cc.created_at.desc())))

