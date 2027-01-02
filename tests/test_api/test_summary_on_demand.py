"""The AI summary is written when the owner asks (POST /meetings/{id}/summary),
from the transcript as it is now: restored statements go in, expunged ones,
commands, side talk and confidential parts stay out."""

from datetime import date, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models  # noqa: F401
from api.deps import get_current_user
from config.settings import settings
from db.base import Base
from db.session import get_db
from main import app
from models.meeting import Meeting
from models.meeting_transcript import MeetingTranscript
from models.meeting_transcript_segment import MeetingTranscriptSegment as Seg
from pipeline.minutes import gemini_minutes
from pipeline.minutes.gemini_minutes import MinutesDraft


@pytest.fixture()
def env(monkeypatch):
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
        Seg(id="s4", meeting_id="m1", label_name="Bilal", match_status="matched", text="Coffee anyone?", start_sec=9, is_chatter=True),
        Seg(id="s5", meeting_id="m1", label_name="Bilal", match_status="matched", text="We launch in March.", start_sec=12, is_important=True),
    ])
    db.commit()
    seen: list = []

    def fake_generate(segs, title):
        seen.append([(s.speaker_name, s.text, s.important) for s in segs])
        return MinutesDraft(summary=f"{len(segs)} line(s)", decisions=["Launch in March"], action_items=[])

    monkeypatch.setattr(gemini_minutes, "generate_minutes", fake_generate)
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test")
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="u1")
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield SimpleNamespace(client=TestClient(app), db=db, seen=seen)
    finally:
        app.dependency_overrides.clear()
        db.close()


def test_summary_uses_only_meeting_talk(env):
    r = env.client.post("/api/v1/meetings/m1/summary")
    assert r.status_code == 200, r.text
    assert env.seen == [[("Bilal", "We launch in March.", True)]]
    assert r.json()["minutes"] == {"summary": "1 line(s)", "decisions": ["Launch in March"], "action_items": []}
    # Saved: the transcript now carries it.
    assert env.client.get("/api/v1/meetings/m1/transcript").json()["minutes"]["summary"] == "1 line(s)"


def test_restored_statement_reaches_the_regenerated_summary(env):
    env.client.post("/api/v1/meetings/m1/summary")
    assert env.client.post("/api/v1/meetings/m1/transcript/segments/s1/restore").status_code == 200
    r = env.client.post("/api/v1/meetings/m1/summary")
    assert r.status_code == 200
    assert ("Sara", "Budget is 40k.", False) in env.seen[-1]
    assert r.json()["minutes"]["summary"] == "2 line(s)"


def test_errors(env, monkeypatch):
    assert env.client.post("/api/v1/meetings/nope/summary").status_code == 404

    tx = env.db.get(MeetingTranscript, "m1")
    tx.status = "processing"
    env.db.commit()
    assert env.client.post("/api/v1/meetings/m1/summary").status_code == 400
    tx.status = "completed"
    env.db.commit()

    def offline(segs, title):
        raise ConnectionError("no internet")

    monkeypatch.setattr(gemini_minutes, "generate_minutes", offline)
    r = env.client.post("/api/v1/meetings/m1/summary")
    assert r.status_code == 503
    assert "internet" in r.json()["detail"]

    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    assert env.client.post("/api/v1/meetings/m1/summary").status_code == 503


def test_nothing_left_to_summarise(env):
    env.db.query(Seg).filter(Seg.id == "s5").delete()
    env.db.commit()
    r = env.client.post("/api/v1/meetings/m1/summary")
    assert r.status_code == 400
    assert "nothing left" in r.json()["detail"]
