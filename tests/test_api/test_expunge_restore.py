"""Owner "Restore" on an expunged line turns it back into a normal statement."""

from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models  # noqa: F401
from api.deps import get_current_user
from db.base import Base
from db.session import get_db
from main import app
from models.meeting import Meeting
from models.meeting_transcript import MeetingTranscript
from models.meeting_transcript_segment import MeetingTranscriptSegment as Seg


@pytest.fixture()
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Meeting(id="m1", title="Board prep", meeting_date=date(2026, 12, 21), start_time="10:00:00",
                   duration_minutes=30, scheduled_at=datetime(2026, 12, 21, 10), status="completed"))
    db.add(MeetingTranscript(meeting_id="m1", status="completed", merged_text=""))
    db.add_all([
        Seg(id="s1", meeting_id="m1", label_name="Sara", match_status="matched", text="Budget is 40k.", start_sec=0, is_expunged=True),
        Seg(id="s2", meeting_id="m1", label_name="Sara", match_status="matched", text="expunge my last statement", start_sec=3, is_command=True),
        Seg(id="s3", meeting_id="m1", label_name="Bilal", match_status="matched", text="Secret.", start_sec=6, is_confidential=True),
    ])
    db.commit()
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="u1")
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        db.close()


def test_restore_makes_the_line_normal(client):
    r = client.post("/api/v1/meetings/m1/transcript/segments/s1/restore")
    assert r.status_code == 200
    seg = next(s for s in r.json()["segments"] if s["id"] == "s1")
    assert seg["is_expunged"] is False
    # Again: nothing to do, still fine.
    assert client.post("/api/v1/meetings/m1/transcript/segments/s1/restore").status_code == 200


def test_commands_confidential_and_unknown_lines_are_not_found(client):
    for sid in ("s2", "s3", "nope"):
        assert client.post(f"/api/v1/meetings/m1/transcript/segments/{sid}/restore").status_code == 404
    assert client.post("/api/v1/meetings/zz/transcript/segments/s1/restore").status_code == 404
