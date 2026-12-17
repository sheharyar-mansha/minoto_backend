"""Member conflicts: storing pipeline actions (re-run safe) and the endpoints.

Runs on an in-memory SQLite database (no Postgres needed)."""

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models  # noqa: F401  (registers every table)
from api.deps import get_current_user
from db.base import Base
from db.session import get_db
from main import app
from models.contact import Contact
from models.contact_conflict import ContactConflict
from models.meeting import Meeting
from pipeline.conflicts import ConflictAction
from services.conflicts import apply_meeting_conflicts, list_conflicts


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    for cid, name in [("sara", "Sara"), ("ahmed", "Ahmed"), ("dan", "Daniel")]:
        session.add(Contact(id=cid, name=name, email=f"{cid}@x.test"))
    for mid in ("m1", "m2"):
        session.add(
            Meeting(
                id=mid, title=f"Meeting {mid}", meeting_date=date(2026, 12, 1), start_time="10:00:00",
                duration_minutes=30, scheduled_at=datetime(2026, 12, 1, 10), status="completed",
            )
        )
    session.commit()
    yield session
    session.close()


def _act(kind, by, about, idx=0):
    return ConflictAction(kind=kind, segment_index=idx, said_by_contact_id=by, about_contact_id=about, quote="q")


def test_add_then_make_up_in_a_later_meeting(db):
    apply_meeting_conflicts(db, "m1", [_act("add", "sara", "ahmed")], [None])
    assert [(c.said_by_contact_id, c.about_contact_id) for c in list_conflicts(db)] == [("sara", "ahmed")]

    # Ahmed can't cancel Sara's conflict; only Sara can.
    apply_meeting_conflicts(db, "m2", [_act("remove", "ahmed", "sara")], [None])
    assert len(list_conflicts(db)) == 1
    apply_meeting_conflicts(db, "m2", [_act("remove", "sara", "ahmed")], [None])
    assert list_conflicts(db) == []
    # Meeting m2's minutes still show the conflict it resolved.
    (row,) = list_conflicts(db, "m2")
    assert row.resolved_source == "voice"


def test_duplicate_add_is_ignored(db):
    apply_meeting_conflicts(db, "m1", [_act("add", "sara", "ahmed"), _act("add", "sara", "ahmed")], [None])
    assert db.query(ContactConflict).count() == 1


def test_rerun_is_idempotent_and_keeps_owner_undo(db):
    apply_meeting_conflicts(db, "m1", [_act("add", "sara", "ahmed"), _act("add", "dan", "ahmed")], [None])
    apply_meeting_conflicts(db, "m2", [_act("remove", "sara", "ahmed")], [None])
    # Owner undoes Daniel's (misheard) conflict.
    dan = db.query(ContactConflict).filter_by(said_by_contact_id="dan").one()
    dan.resolved_at, dan.resolved_source = datetime.now(), "undo"
    db.commit()

    # Re-running m2 reopens what it resolved, then resolves it again.
    apply_meeting_conflicts(db, "m2", [_act("remove", "sara", "ahmed")], [None])
    # Re-running m1 rebuilds its rows but Daniel's stays undone.
    apply_meeting_conflicts(db, "m1", [_act("add", "sara", "ahmed"), _act("add", "dan", "ahmed")], [None])
    rows = db.query(ContactConflict).all()
    assert len(rows) == 2
    # Re-running the older meeting must not bring back a fight m2 ended, nor
    # Daniel's conflict the owner undid.
    assert [r for r in rows if r.resolved_at is None] == []
    sara = next(r for r in rows if r.said_by_contact_id == "sara")
    assert sara.resolved_meeting_id == "m2"

    # Re-running m1 without the command any more drops its rows.
    apply_meeting_conflicts(db, "m1", [], [])
    assert db.query(ContactConflict).count() == 0


def test_endpoints(db):
    app.dependency_overrides[get_current_user] = lambda: object()
    app.dependency_overrides[get_db] = lambda: db
    try:
        client = TestClient(app)
        r = client.post("/api/v1/conflicts", json={"said_by_contact_id": "sara", "about_contact_id": "dan"})
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["said_by_name"] == "Sara" and body["about_name"] == "Daniel" and body["active"]
        # Same pair again returns the existing row.
        again = client.post("/api/v1/conflicts", json={"said_by_contact_id": "sara", "about_contact_id": "dan"})
        assert again.json()["id"] == body["id"]
        assert client.post("/api/v1/conflicts", json={"said_by_contact_id": "sara", "about_contact_id": "sara"}).status_code == 422
        assert client.post("/api/v1/conflicts", json={"said_by_contact_id": "sara", "about_contact_id": "nobody"}).status_code == 404

        assert len(client.get("/api/v1/conflicts").json()["conflicts"]) == 1
        d = client.delete(f"/api/v1/conflicts/{body['id']}?reason=manual")
        assert d.status_code == 200 and d.json()["active"] is False
        assert client.get("/api/v1/conflicts").json()["conflicts"] == []
        assert client.delete("/api/v1/conflicts/nope").status_code == 404
    finally:
        app.dependency_overrides.clear()
