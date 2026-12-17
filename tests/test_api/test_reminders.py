"""Meeting time capsule: storing pipeline actions (re-run safe) and the endpoints.

Runs on an in-memory SQLite database (no Postgres needed)."""

from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models  # noqa: F401
from api.deps import get_current_user
from db.base import Base
from db.session import get_db
from main import app
from models.meeting import Meeting
from models.meeting_reminder import MeetingReminder
from models.meeting_transcript_segment import MeetingTranscriptSegment
from pipeline.reminders import ReminderAction
from services.reminders import apply_meeting_reminders


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    event.listen(engine, "connect", lambda c, _: c.execute("PRAGMA foreign_keys=ON"))
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    s.add(
        Meeting(
            id="m1", title="Sprint review", meeting_date=date(2026, 12, 17), start_time="15:00:00",
            duration_minutes=30, scheduled_at=datetime(2026, 12, 17, 15), status="completed",
        )
    )
    s.add(MeetingTranscriptSegment(id="s1", meeting_id="m1", label_name="Sara", text="Menu done next week.", start_sec=600))
    s.add(MeetingTranscriptSegment(id="s2", meeting_id="m1", label_name="Sara", text="Remind us of this tomorrow.", start_sec=720, is_command=True))
    s.commit()
    yield s
    s.close()


PERSISTED = [
    {"segment_id": "s1", "text": "Menu done next week.", "label_name": "Sara", "start": 600},
    {"segment_id": "s2", "text": "Remind us of this tomorrow.", "label_name": "Sara", "start": 720},
]


def _act(fire=datetime(2026, 12, 18, 15, 12)):
    return ReminderAction(
        segment_index=1, target_index=0, when_text="tomorrow", said_at=datetime(2026, 12, 17, 15, 12),
        fire_at=fire, quote="Remind us of this tomorrow.",
    )


def test_store_copies_target_line(db):
    apply_meeting_reminders(db, "m1", [_act()], PERSISTED)
    (r,) = db.query(MeetingReminder).all()
    assert (r.target_text, r.target_speaker, r.target_start_sec) == ("Menu done next week.", "Sara", 600)
    assert r.status == "scheduled" and r.fire_at == datetime(2026, 12, 18, 15, 12)
    apply_meeting_reminders(db, "m1", [_act(fire=None)], PERSISTED)
    (r,) = db.query(MeetingReminder).all()
    assert r.status == "unscheduled"


def test_rerun_rebuilds_but_keeps_owner_changes(db):
    apply_meeting_reminders(db, "m1", [_act()], PERSISTED)
    apply_meeting_reminders(db, "m1", [_act()], PERSISTED)
    assert db.query(MeetingReminder).count() == 1
    r = db.query(MeetingReminder).one()
    r.status, r.edited = "cancelled", True
    db.commit()
    apply_meeting_reminders(db, "m1", [_act()], PERSISTED)
    (r,) = db.query(MeetingReminder).all()
    assert r.status == "cancelled"


def test_endpoints(db):
    apply_meeting_reminders(db, "m1", [_act()], PERSISTED)
    app.dependency_overrides[get_current_user] = lambda: object()
    app.dependency_overrides[get_db] = lambda: db
    try:
        c = TestClient(app)
        listed = c.get("/api/v1/reminders").json()["reminders"]
        assert len(listed) == 1 and listed[0]["meeting_title"] == "Sprint review"
        rid = listed[0]["id"]

        p = c.patch(f"/api/v1/reminders/{rid}", json={"fire_at": "2026-12-23T10:00:00"})
        assert p.status_code == 200 and p.json()["fire_at"] == "2026-12-23T10:00:00" and p.json()["edited"]

        m = c.post("/api/v1/reminders", json={"meeting_id": "m1", "segment_id": "s1", "fire_at": "2026-12-24T09:30:00"})
        assert m.status_code == 201 and m.json()["source"] == "manual" and m.json()["target_text"] == "Menu done next week."
        # A hidden command line can't be a reminder target.
        assert c.post("/api/v1/reminders", json={"meeting_id": "m1", "segment_id": "s2", "fire_at": "2026-12-24T09:30:00"}).status_code == 404

        assert c.delete(f"/api/v1/reminders/{rid}").json()["status"] == "cancelled"
        assert [r["source"] for r in c.get("/api/v1/reminders").json()["reminders"]] == ["manual"]
        assert len(c.get("/api/v1/reminders?meeting_id=m1").json()["reminders"]) == 2
        assert c.patch("/api/v1/reminders/nope", json={"fire_at": "2026-12-23T10:00:00"}).status_code == 404
    finally:
        app.dependency_overrides.clear()
