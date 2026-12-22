"""Owner marks / unmarks a statement as important by hand; everyone sees the flag."""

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
from services.transcript_present import serialize_transcript


@pytest.fixture()
def ctx():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Meeting(id="m1", title="Board prep", meeting_date=date(2026, 12, 22), start_time="10:00:00",
                   duration_minutes=30, scheduled_at=datetime(2026, 12, 22, 10), status="completed"))
    db.add(MeetingTranscript(meeting_id="m1", status="completed", merged_text=""))
    db.add_all([
        Seg(id="s1", meeting_id="m1", label_name="Sara", match_status="matched", text="Budget is 40k.", start_sec=0),
        Seg(id="s2", meeting_id="m1", label_name="Sara", match_status="matched", text="mark that as important", start_sec=3, is_command=True),
        Seg(id="s3", meeting_id="m1", label_name="Bilal", match_status="matched", text="Secret.", start_sec=6, is_confidential=True),
    ])
    db.commit()
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="u1")
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app), db
    finally:
        app.dependency_overrides.clear()
        db.close()


def _seg(r, sid):
    return next(s for s in r.json()["segments"] if s["id"] == sid)


def test_mark_and_unmark(ctx):
    client, db = ctx
    url = "/api/v1/meetings/m1/transcript/segments/s1/important"
    r = client.post(url, json={"important": True})
    assert r.status_code == 200 and _seg(r, "s1")["is_important"] is True
    # The shared serializer (also used for members) carries the flag.
    assert next(s for s in serialize_transcript(db, "m1").segments if s.id == "s1").is_important
    r = client.post(url, json={"important": False})
    assert r.status_code == 200 and _seg(r, "s1")["is_important"] is False


def test_commands_confidential_and_unknown_lines_are_not_found(ctx):
    client, _ = ctx
    for sid in ("s2", "s3", "nope"):
        assert client.post(f"/api/v1/meetings/m1/transcript/segments/{sid}/important", json={"important": True}).status_code == 404
    assert client.post("/api/v1/meetings/zz/transcript/segments/s1/important", json={}).status_code == 404
