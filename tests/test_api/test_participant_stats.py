"""Pure tests for the Archive → Insights per-participant aggregation."""

from datetime import date, datetime

from services.participant_stats import (
    MeetingRow,
    SegmentRow,
    VoiceScoreRow,
    aggregate_participant_stats,
)


def _m(mid, day, secs=600):
    return MeetingRow(mid, f"Meeting {mid}", date(2026, 12, day), datetime(2026, 12, day, 10),
                      datetime(2026, 12, day, 10), secs)


CONTACTS = [("a", "Ali"), ("b", "Bilal"), ("c", "Charlie")]
MEETINGS = [_m("m1", 1), _m("m2", 5)]
ATTEND = [("m1", "a"), ("m1", "b"), ("m2", "a"), ("old-scheduled", "c")]
SEGS = [
    SegmentRow("m1", "a", 30), SegmentRow("m1", "b", 60), SegmentRow("m1", None, 10),  # unknown
    SegmentRow("m2", "a", 50), SegmentRow("m2", None, 50),
]


def _by_name(out):
    return {p["name"]: p for p in out["participants"]}


def test_meetings_joined_and_totals():
    out = aggregate_participant_stats(CONTACTS, MEETINGS, ATTEND, SEGS)
    p = _by_name(out)
    assert out["total_meetings"] == 2 and out["total_recorded_seconds"] == 1200
    assert p["Ali"]["meetings_joined"] == 2
    assert p["Bilal"]["meetings_joined"] == 1
    assert p["Charlie"]["meetings_joined"] == 0  # only a non-completed meeting


def test_speaking_share_is_over_speech_in_meetings_they_joined():
    p = _by_name(aggregate_participant_stats(CONTACTS, MEETINGS, ATTEND, SEGS))
    # Ali: 30 + 50 of (100 + 100) -> 40%. Bilal: 60 of 100 -> 60% (m2 not counted).
    assert p["Ali"]["speaking_share_pct"] == 40.0
    assert p["Bilal"]["speaking_share_pct"] == 60.0
    assert p["Charlie"]["speaking_share_pct"] is None


def test_last_meeting_is_most_recent_and_order_by_meetings_joined():
    out = aggregate_participant_stats(CONTACTS, MEETINGS, ATTEND, SEGS)
    p = _by_name(out)
    assert p["Ali"]["last_meeting"] == {"id": "m2", "title": "Meeting m2", "date_label": "05 Dec 2026"}
    assert p["Charlie"]["last_meeting"] is None
    assert [x["name"] for x in out["participants"]] == ["Ali", "Bilal", "Charlie"]


def test_meeting_without_transcript_gives_no_share():
    out = aggregate_participant_stats([("a", "Ali")], [_m("m1", 1)], [("m1", "a")], [])
    assert out["participants"][0]["speaking_share_pct"] is None


def _voice(contact, scores):
    """scores: list of (meeting_id, avg_score, seconds)."""
    return [VoiceScoreRow(contact, m, avg * sec, sec) for m, avg, sec in scores]


def test_weak_matches_over_enough_speech_suggest_rerecord():
    vs = _voice("a", [("m1", 0.40, 20), ("m2", 0.42, 20)])
    p = _by_name(aggregate_participant_stats(CONTACTS, MEETINGS, ATTEND, SEGS, vs))
    assert p["Ali"]["voice_match_avg"] == 0.41
    assert p["Ali"]["voice_needs_rerecord"] is True


def test_no_rerecord_when_strong_or_too_little_evidence():
    strong = _voice("a", [("m1", 0.70, 30), ("m2", 0.65, 30)])
    one_meeting = _voice("a", [("m1", 0.30, 60)])
    short = _voice("a", [("m1", 0.30, 10), ("m2", 0.30, 10)])
    for vs in (strong, one_meeting, short):
        p = _by_name(aggregate_participant_stats(CONTACTS, MEETINGS, ATTEND, SEGS, vs))
        assert p["Ali"]["voice_needs_rerecord"] is False
    p = _by_name(aggregate_participant_stats(CONTACTS, MEETINGS, ATTEND, SEGS))
    assert p["Ali"]["voice_match_avg"] is None
