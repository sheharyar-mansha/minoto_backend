"""Confidential pieces: hidden from the transcript, shown only behind the owner's password.

Runs on an in-memory SQLite database (no Postgres needed)."""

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
from pipeline import runner
from services.security import hash_password


@pytest.fixture()
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Meeting(id="m1", title="Board prep", meeting_date=date(2026, 12, 18), start_time="10:00:00",
                   duration_minutes=30, scheduled_at=datetime(2026, 12, 18, 10), status="completed"))
    db.add(MeetingTranscript(meeting_id="m1", status="completed", merged_text="[00:00] Sara: Let's start."))
    db.add_all([
        Seg(id="s1", meeting_id="m1", label_name="Sara", match_status="matched", text="Let's start.", start_sec=0),
        Seg(id="s2", meeting_id="m1", label_name="Sara", match_status="matched", text="Off the record,", start_sec=2, is_command=True),
        Seg(id="s3", meeting_id="m1", label_name="Sara", match_status="matched", text="the bonus is five million.", start_sec=3, is_confidential=True),
        Seg(id="s4", meeting_id="m1", label_name="Bilal", match_status="matched", text="Nobody else knows.", start_sec=6, is_confidential=True),
    ])
    db.commit()
    owner = SimpleNamespace(id="u1", hashed_password=hash_password("owner-pass"))
    app.dependency_overrides[get_current_user] = lambda: owner
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        db.close()


def test_transcript_hides_confidential_and_reports_a_count(client):
    t = client.get("/api/v1/meetings/m1/transcript").json()
    assert [s["text"] for s in t["segments"]] == ["Let's start."]
    assert t["confidential_count"] == 2
    assert client.get("/api/v1/meetings/m1/confidential").json() == {"meeting_id": "m1", "count": 2}


def test_wrong_password_is_refused(client):
    r = client.post("/api/v1/meetings/m1/confidential", json={"owner_password": "nope"})
    assert r.status_code == 401
    assert "bonus" not in r.text


def test_right_password_shows_pieces_with_speakers(client):
    r = client.post("/api/v1/meetings/m1/confidential", json={"owner_password": "owner-pass"})
    assert r.status_code == 200
    assert [(i["label_name"], i["text"]) for i in r.json()["items"]] == [
        ("Sara", "the bonus is five million."),
        ("Bilal", "Nobody else knows."),
    ]


def test_meeting_list_flags_meetings_with_confidential_parts(client):
    db = next(iter([app.dependency_overrides[get_db]()]))
    db.add(Meeting(id="m2", title="Plain", meeting_date=date(2026, 12, 17), start_time="10:00:00",
                   duration_minutes=30, scheduled_at=datetime(2026, 12, 17, 10), status="completed"))
    db.commit()
    rows = {m["id"]: m["has_confidential"] for m in client.get("/api/v1/meetings?scope=all").json()}
    assert rows == {"m1": True, "m2": False}


def _seg(text, start, who, matched=True):
    toks = text.split()
    ws = [{"word": t, "start": start + i * 0.4, "end": start + i * 0.4 + 0.35} for i, t in enumerate(toks)]
    return {"text": text, "start": ws[0]["start"], "end": ws[-1]["end"], "words": ws, "speaker_label": who,
            "label_name": who, "names": [who], "match_status": "matched" if matched else "unknown"}


def test_pipeline_order_confidential_then_side_talk():
    meeting = SimpleNamespace(id="m1")
    out = runner._mark_confidential_and_chatter(meeting, [
        _seg("Budget first.", 0, "Sara"),
        _seg("Off the record, we may close the Lahore office.", 2, "Sara"),
        _seg("Back on the record.", 8, "Sara"),
        _seg("Excuse me sir, would you like tea or coffee?", 10, "OutSider 1", matched=False),
        _seg("Next item.", 15, "Sara"),
    ])
    tags = [("cmd" if s.get("is_command") else "conf" if s["is_confidential"] else "tea" if s["is_chatter"] else "pub", s["text"]) for s in out]
    assert tags == [
        ("pub", "Budget first."),
        ("cmd", "Off the record,"),
        ("conf", "we may close the Lahore office."),
        ("cmd", "Back on the record."),
        ("tea", "Excuse me sir, would you like tea or coffee?"),
        ("pub", "Next item."),
    ]
    persisted = [{**s, "is_command": bool(s.get("is_command"))} for s in out]
    assert [p["text"] for p in runner._plain_text_lines(persisted)] == ["Budget first.", "Next item."]
