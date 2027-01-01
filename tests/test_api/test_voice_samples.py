"""Members keep up to VOICE_SAMPLES_MAX voice intros; the owner picks which one a
new recording replaces once the list is full."""

from datetime import datetime
from itertools import count
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import models  # noqa: F401
from api.deps import get_current_user
from api.v1 import members as members_api
from config.settings import settings
from db.base import Base
from db.session import get_db
from main import app
from models.contact import Contact
from services import storage

AUDIO = b"\x00" * 2048  # big enough to pass the "silent recording" check
_n = count(1)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(Contact(
        id="c1", name="Sara", email="sara@x.io", has_voice_sample=True,
        voice_file_path="contact_voice/c1/old.m4a", voice_embedding_json="[0.1]",
        voice_recorded_at=datetime(2026, 1, 1), spoken_name="Sara", spoken_name_source="manual",
    ))
    db.add(Contact(id="c2", name="Bilal", email="bilal@x.io", has_voice_sample=False))
    db.commit()
    (tmp_path / "contact_voice/c1").mkdir(parents=True)
    (tmp_path / "contact_voice/c1/old.m4a").write_bytes(AUDIO)

    monkeypatch.setattr(members_api, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(storage, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(
        members_api, "enroll_contact_voice",
        lambda path: {"embedding_json": f"[{next(_n)}]", "spoken_name": "Heard", "spoken_name_source": "intro_regex"},
    )
    monkeypatch.setattr(settings, "VOICE_SAMPLES_MAX", 3)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id="u1")
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield SimpleNamespace(client=TestClient(app), db=db, root=tmp_path)
    finally:
        app.dependency_overrides.clear()
        db.close()


def upload(client, member="c1", **params):
    return client.post(f"/api/v1/members/{member}/voice", params=params,
                       files={"file": ("take.m4a", AUDIO, "audio/m4a")})


def samples(client, member="c1"):
    r = client.get(f"/api/v1/members/{member}/voice-samples")
    assert r.status_code == 200
    return r.json()


def test_legacy_sample_is_listed_as_the_first_active_one(env):
    body = samples(env.client)
    assert body["max_samples"] == 3
    assert len(body["samples"]) == 1
    assert body["samples"][0]["is_active"] is True
    assert body["needs_replacement"] is False


def test_new_recordings_are_added_until_the_limit_then_ask(env):
    upload(env.client, ask_replace="true")
    upload(env.client, ask_replace="true")
    body = samples(env.client)
    assert len(body["samples"]) == 3 and body["needs_replacement"] is False
    newest = body["samples"][-1]
    assert newest["is_active"] is True and body["active_sample_id"] == newest["id"]

    # Full: the 4th is kept for a moment so the owner can choose.
    upload(env.client, ask_replace="true")
    body = samples(env.client)
    assert len(body["samples"]) == 4 and body["needs_replacement"] is True

    # The owner picks the middle one; the list is back to 3, newest still active.
    victim = body["samples"][1]["id"]
    r = env.client.delete(f"/api/v1/members/c1/voice-samples/{victim}")
    assert r.status_code == 200
    body = r.json()
    assert [s["id"] for s in body["samples"]].count(victim) == 0
    assert len(body["samples"]) == 3 and body["needs_replacement"] is False
    assert body["samples"][-1]["is_active"] is True


def test_replace_sample_id_replaces_that_one(env):
    upload(env.client)
    upload(env.client)
    first = samples(env.client)["samples"][0]["id"]
    r = upload(env.client, replace_sample_id=first)
    assert r.status_code == 200
    ids = [s["id"] for s in samples(env.client)["samples"]]
    assert first not in ids and len(ids) == 3
    assert not (env.root / "contact_voice/c1/old.m4a").exists()  # its file is gone too


def test_without_ask_the_oldest_goes_like_before(env):
    for _ in range(4):
        upload(env.client)
    body = samples(env.client)
    assert len(body["samples"]) == 3 and body["needs_replacement"] is False


def test_an_unanswered_choice_is_tidied_on_the_next_upload(env):
    upload(env.client, ask_replace="true")
    upload(env.client, ask_replace="true")
    upload(env.client, ask_replace="true")  # 4 stored, nobody picked
    upload(env.client, ask_replace="true")  # trims back to 3 first, then adds the 4th
    body = samples(env.client)
    assert len(body["samples"]) == 4 and body["needs_replacement"] is True


def test_activate_switches_the_voice_used_for_matching(env):
    upload(env.client)
    body = samples(env.client)
    old = body["samples"][0]["id"]
    r = env.client.post(f"/api/v1/members/c1/voice-samples/{old}/activate")
    assert r.status_code == 200 and r.json()["active_sample_id"] == old
    env.db.expire_all()
    c = env.db.get(Contact, "c1")
    assert c.voice_file_path == "contact_voice/c1/old.m4a" and c.voice_embedding_json == "[0.1]"
    assert c.spoken_name == "Heard"  # the name from the last recording is kept


def test_deleting_the_active_sample_hands_over_to_the_newest(env):
    upload(env.client)
    body = samples(env.client)
    active = body["active_sample_id"]
    r = env.client.delete(f"/api/v1/members/c1/voice-samples/{active}")
    left = r.json()
    assert len(left["samples"]) == 1 and left["samples"][0]["is_active"] is True


def test_limit_follows_the_setting(env, monkeypatch):
    monkeypatch.setattr(settings, "VOICE_SAMPLES_MAX", 4)
    for _ in range(3):
        upload(env.client, ask_replace="true")
    body = samples(env.client)
    assert body["max_samples"] == 4 and len(body["samples"]) == 4 and body["needs_replacement"] is False


def test_first_recording_for_a_new_member(env):
    r = upload(env.client, member="c2", ask_replace="true")
    assert r.status_code == 200 and r.json()["has_voice_sample"] is True
    assert len(samples(env.client, "c2")["samples"]) == 1


def test_audio_and_unknown_ids(env):
    sid = samples(env.client)["samples"][0]["id"]
    assert env.client.get(f"/api/v1/members/c1/voice-samples/{sid}/audio").status_code == 200
    assert env.client.get("/api/v1/members/c1/voice-samples/nope/audio").status_code == 404
    assert env.client.delete("/api/v1/members/c1/voice-samples/nope").status_code == 404
    assert upload(env.client, replace_sample_id="nope").status_code == 404
    assert env.client.get("/api/v1/members/zz/voice-samples").status_code == 404
