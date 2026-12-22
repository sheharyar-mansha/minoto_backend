"""Statements marked important are tagged in the AI summary prompt."""

import json
from types import SimpleNamespace

from pipeline.minutes import gemini_minutes


class _FakeClient:
    sent: dict = {}

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def post(self, url, json):
        _FakeClient.sent = json
        text = '{"summary": "ok", "decisions": [], "action_items": []}'
        return SimpleNamespace(
            raise_for_status=lambda: None,
            json=lambda: {"candidates": [{"content": {"parts": [{"text": text}]}}]},
        )


def _prompt(monkeypatch, segs):
    monkeypatch.setattr(gemini_minutes.settings, "GEMINI_API_KEY", "test")
    monkeypatch.setattr(gemini_minutes.httpx, "Client", _FakeClient)
    gemini_minutes.generate_minutes(segs, "Board prep")
    return _FakeClient.sent["contents"][0]["parts"][0]["text"]


def test_important_lines_are_tagged(monkeypatch):
    p = _prompt(monkeypatch, [
        SimpleNamespace(text="Hello.", speaker_name="Sara", important=False),
        SimpleNamespace(text="We ship on the 5th.", speaker_name="Bilal", important=True),
    ])
    assert "[IMPORTANT] Bilal: We ship on the 5th." in p
    assert "Sara: Hello." in p and "[IMPORTANT] Sara" not in p
    assert "marked important during the meeting" in p


def test_no_note_without_important_lines(monkeypatch):
    p = _prompt(monkeypatch, [SimpleNamespace(text="Hello.", speaker_name="Sara")])
    assert "[IMPORTANT]" not in p and "marked important" not in p
