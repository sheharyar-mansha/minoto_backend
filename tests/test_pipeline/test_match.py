"""Pure-logic tests for cluster->contact matching (no audio, no models)."""

from __future__ import annotations

import numpy as np
import pytest

from pipeline.match import build_cluster_vectors, cosine, match_clusters
from pipeline.speaker.backends import EMBEDDING_DIM


def _vec(*vals) -> np.ndarray:
    return np.asarray(vals, dtype=np.float32)


def test_cosine_basic():
    assert cosine(_vec(1, 0), _vec(1, 0)) == 1.0
    assert cosine(_vec(1, 0), _vec(0, 1)) == 0.0
    assert cosine(_vec(1, 0), _vec(-1, 0)) == -1.0


def test_cosine_handles_zero_and_mismatch():
    assert cosine(_vec(0, 0), _vec(1, 1)) == 0.0
    assert cosine(_vec(1, 0, 0), _vec(1, 0)) == 0.0  # length mismatch


def test_hungarian_one_to_one_assignment():
    # Two clusters, two contacts, each cluster clearly closest to one contact.
    clusters = {"S0": _vec(1.0, 0.0), "S1": _vec(0.0, 1.0)}
    contacts = {"alice": _vec(1.0, 0.05), "bob": _vec(0.05, 1.0)}
    res = match_clusters(clusters, contacts, min_score=0.3, min_margin=0.05)

    assert res["S0"]["contact_id"] == "alice"
    assert res["S0"]["status"] == "matched"
    assert res["S1"]["contact_id"] == "bob"
    assert res["S1"]["status"] == "matched"
    # A cluster is never assigned to two contacts; the two picks are distinct.
    assert res["S0"]["contact_id"] != res["S1"]["contact_id"]


def test_below_min_score_is_unknown():
    clusters = {"S0": _vec(1.0, 0.0)}
    # Orthogonal-ish -> cosine ~0.1, below threshold.
    contacts = {"alice": _vec(0.1, 1.0)}
    res = match_clusters(clusters, contacts, min_score=0.35, min_margin=0.05)
    assert res["S0"]["status"] == "unknown"
    assert res["S0"]["contact_id"] is None


def test_margin_rejection_is_unknown():
    # Cluster is equally similar to both contacts -> margin too small.
    clusters = {"S0": _vec(1.0, 1.0)}
    contacts = {"alice": _vec(1.0, 1.0), "bob": _vec(1.0, 1.0)}
    res = match_clusters(clusters, contacts, min_score=0.3, min_margin=0.05)
    assert res["S0"]["status"] == "unknown"
    assert res["S0"]["contact_id"] is None


def test_top_two_candidates_recorded():
    clusters = {"S0": _vec(1.0, 0.0, 0.0)}
    contacts = {
        "alice": _vec(0.9, 0.1, 0.0),
        "bob": _vec(0.5, 0.5, 0.0),
        "carol": _vec(0.0, 0.0, 1.0),
    }
    res = match_clusters(clusters, contacts, min_score=0.3, min_margin=0.05)
    assert res["S0"]["candidates"] == ["alice", "bob"]  # top-2 by cosine, best first


def test_more_contacts_than_clusters_ok():
    clusters = {"S0": _vec(1.0, 0.0)}
    contacts = {"alice": _vec(1.0, 0.0), "bob": _vec(0.0, 1.0), "carol": _vec(-1.0, 0.0)}
    res = match_clusters(clusters, contacts, min_score=0.3, min_margin=0.05)
    assert set(res.keys()) == {"S0"}
    assert res["S0"]["contact_id"] == "alice"


class _FakeBackend:
    """Stand-in embedding backend returning a fixed-dim vector (no models)."""

    def __init__(self, dim: int):
        self.dim = dim

    def embed_waveform(self, waveform, sr):  # noqa: D401, ANN001
        return np.ones(self.dim, dtype=np.float32)


def test_cluster_vectors_match_configured_model_dim():
    sr = 16000
    audio = np.ones(sr * 20, dtype=np.float32)  # 20s of (fake) audio
    turns = [{"start": 0.0, "end": 10.0, "speaker_label": "S0", "is_overlap": False}]
    vecs = build_cluster_vectors(audio, sr, turns, _FakeBackend(EMBEDDING_DIM), min_segment_sec=0.8)
    assert set(vecs.keys()) == {"S0"}
    assert vecs["S0"].shape[0] == EMBEDDING_DIM


def test_wrong_dim_cluster_vector_trips_invariant():
    sr = 16000
    audio = np.ones(sr * 20, dtype=np.float32)
    turns = [{"start": 0.0, "end": 10.0, "speaker_label": "S0", "is_overlap": False}]
    # A vector from a different model (different size) must never be accepted:
    # it would be compared against enrollment voiceprints it isn't comparable to.
    other_dim = EMBEDDING_DIM + 3  # not a multiple, so normalisation cannot reshape it
    with pytest.raises(AssertionError):
        build_cluster_vectors(audio, sr, turns, _FakeBackend(other_dim), min_segment_sec=0.8)


def test_no_contacts_all_unknown():
    clusters = {"S0": _vec(1.0, 0.0), "S1": _vec(0.0, 1.0)}
    res = match_clusters(clusters, {}, min_score=0.3, min_margin=0.05)
    assert res["S0"]["status"] == "unknown"
    assert res["S1"]["status"] == "unknown"
    assert res["S0"]["candidates"] == []


def test_over_split_person_keeps_name_on_both_clusters():
    # Diarization split alice into S0 and S2 (similar voiceprints): both get alice.
    clusters = {"S0": _vec(1.0, 0.0, 0.1), "S1": _vec(0.0, 1.0, 0.0), "S2": _vec(0.9, 0.1, 0.3)}
    contacts = {"alice": _vec(1.0, 0.05, 0.1), "bob": _vec(0.05, 1.0, 0.0)}
    res = match_clusters(clusters, contacts, min_score=0.3, min_margin=0.05)
    assert res["S0"]["contact_id"] == "alice"
    assert res["S2"]["contact_id"] == "alice"
    assert res["S1"]["contact_id"] == "bob"


def test_different_voice_claiming_same_contact_is_left_unknown():
    # S1 is closest to alice too, but its own voice is unlike S0's -> not alice.
    clusters = {"S0": _vec(1.0, 0.0, 0.0), "S1": _vec(0.6, 0.0, 0.8)}
    contacts = {"alice": _vec(1.0, 0.0, 0.0), "bob": _vec(0.0, 1.0, 0.0)}
    res = match_clusters(clusters, contacts, min_score=0.3, min_margin=0.05, same_person_cosine=0.7)
    assert res["S0"]["contact_id"] == "alice"
    assert res["S1"]["contact_id"] is None
    assert res["S1"]["status"] == "unknown"


def test_clean_spans_cut_out_only_the_overlap():
    from pipeline.match import clean_spans_by_label

    turns = [
        {"start": 0.0, "end": 10.0, "speaker_label": "A"},
        {"start": 4.0, "end": 5.0, "speaker_label": "B"},  # B talks over A for 1s
    ]
    spans = clean_spans_by_label(turns, min_piece_sec=0.8)
    assert spans["A"] == [(0.0, 4.0), (5.0, 10.0)]  # A keeps 9s, not 0s
    assert spans["B"] == []


def test_cluster_with_no_clean_speech_still_gets_embedded():
    sr = 16000
    audio = np.ones(sr * 10, dtype=np.float32)
    # B's only turn is fully inside A's: no clean speech, falls back to all speech.
    turns = [
        {"start": 0.0, "end": 10.0, "speaker_label": "A"},
        {"start": 2.0, "end": 5.0, "speaker_label": "B"},
    ]
    vecs = build_cluster_vectors(audio, sr, turns, _FakeBackend(EMBEDDING_DIM))
    assert set(vecs) == {"A", "B"}


# --- refine_segment_speakers ------------------------------------------------


class _MarkerBackend:
    """Embeds a chunk as the voice whose marker value fills that chunk."""

    def __init__(self, voices: dict[float, np.ndarray]):
        self.voices = voices

    def embed_waveform(self, chunk, sr):
        return self.voices[round(float(np.median(chunk)), 1)]


def _basis(i: int) -> np.ndarray:
    v = np.zeros(EMBEDDING_DIM, dtype=np.float32)
    v[i] = 1.0
    return v


def _refine_fixture():
    from pipeline.match import refine_segment_speakers

    sr = 100
    alice, bob, stranger = _basis(0), _basis(1), _basis(2)
    # 10 s of audio; each span is "spoken" by the voice its marker value names.
    audio = np.zeros(10 * sr, dtype=np.float32)
    spans = [(0, 2, 0.1), (2, 4, 0.3), (4, 5.2, 0.3), (6, 8, 0.2)]
    for s, e, mark in spans:
        audio[int(s * sr):int(e * sr)] = mark
    backend = _MarkerBackend({0.1: alice, 0.2: bob, 0.3: stranger})
    segs = [
        {"start": s, "end": e, "speaker_label": "S0", "is_overlap": False,
         "text": "one two three four five"}
        for s, e, _ in spans
    ]
    assignment = {"S0": {"contact_id": "alice", "score": 0.8, "status": "matched"}}
    n = refine_segment_speakers(
        audio, sr, segs, assignment, {"alice": alice, "bob": bob}, backend,
        min_sec=1.0, min_score=0.35, min_margin=0.05, min_gain=0.1,
        outsider_max_score=0.25, outsider_min_sec=1.5, outsider_min_words=4,
    )
    return n, segs


def test_refine_marks_unenrolled_voice_in_member_cluster_as_outsider():
    n, segs = _refine_fixture()
    assert "assignment" not in segs[0]  # alice really is alice
    assert segs[1]["assignment"]["outsider"] is True
    assert segs[1]["assignment"]["contact_id"] is None
    assert segs[3]["assignment"]["contact_id"] == "bob"  # merged-in member still relabelled
    assert n == 2


def test_refine_leaves_short_unclear_statements_with_cluster():
    # 1.2 s is too short to call someone an outsider reliably.
    _, segs = _refine_fixture()
    assert "assignment" not in segs[2]


def test_refine_does_not_call_a_two_word_reply_an_outsider():
    # "Not yet." carries too little voice to judge: it stays with its cluster.
    import pipeline.match as M

    sr = 100
    alice, stranger = _basis(0), _basis(2)
    audio = np.full(3 * sr, 0.3, dtype=np.float32)
    seg = {"start": 0, "end": 2.5, "speaker_label": "S0", "is_overlap": False, "text": "Not yet."}
    n = M.refine_segment_speakers(
        audio, sr, [seg], {"S0": {"contact_id": "alice"}},
        {"alice": alice, "bob": _basis(1)}, _MarkerBackend({0.3: stranger}),
        min_sec=1.0, min_score=0.35, min_margin=0.05, min_gain=0.1,
        outsider_max_score=0.25, outsider_min_sec=1.5, outsider_min_words=4,
    )
    assert n == 0 and "assignment" not in seg


# --- outsiders: enrolled non-participants, short replies, grouping by voice ---


def _audio_with(spans, sr=100, total=30):
    audio = np.zeros(total * sr, dtype=np.float32)
    for s, e, mark in spans:
        audio[int(s * sr):int(e * sr)] = mark
    return audio


def test_refine_recognises_a_non_participant_even_short_and_overlapped():
    import pipeline.match as M

    sr = 100
    alice, bob, jawad = _basis(0), _basis(1), _basis(3)
    audio = _audio_with([(0, 1.0, 0.4)], sr)
    seg = {"start": 0, "end": 1.0, "speaker_label": "S0", "is_overlap": True,
           "text": "Do you want a coffee?"}
    n = M.refine_segment_speakers(
        audio, sr, [seg], {"S0": {"contact_id": "alice"}},
        {"alice": alice, "bob": bob}, _MarkerBackend({0.4: jawad}),
        other_vectors={"jawad": jawad},
    )
    assert n == 1
    assert seg["assignment"]["contact_id"] is None
    assert seg["assignment"]["outsider_of"] == "jawad"


def test_refine_runs_for_a_single_participant_meeting():
    import pipeline.match as M

    sr = 100
    alice, jawad = _basis(0), _basis(3)
    audio = _audio_with([(0, 1.2, 0.4)], sr)
    seg = {"start": 0, "end": 1.2, "speaker_label": "S0", "is_overlap": False,
           "text": "My name is Jawad."}
    n = M.refine_segment_speakers(
        audio, sr, [seg], {"S0": {"contact_id": "alice"}},
        {"alice": alice}, _MarkerBackend({0.4: jawad}), other_vectors={"jawad": jawad},
    )
    assert n == 1 and seg["assignment"].get("outsider") is True


def test_refine_moves_a_short_reply_only_on_a_clear_lead():
    import pipeline.match as M

    sr = 100
    alice, bob = _basis(0), _basis(1)
    audio = _audio_with([(0, 0.5, 0.2), (2, 2.5, 0.5)], sr)
    clear = {"start": 0, "end": 0.5, "speaker_label": "S0", "is_overlap": False, "text": "Bye-bye."}
    # Mostly alice with a hint of bob: no clear lead, stays alice.
    vague = {"start": 2, "end": 2.5, "speaker_label": "S0", "is_overlap": False, "text": "Okay."}
    mixed = alice * 0.8 + bob * 0.6
    n = M.refine_segment_speakers(
        audio, sr, [clear, vague], {"S0": {"contact_id": "alice"}},
        {"alice": alice, "bob": bob}, _MarkerBackend({0.2: bob, 0.5: mixed}),
    )
    assert n == 1
    assert clear["assignment"]["contact_id"] == "bob"
    assert "assignment" not in vague


def test_unknown_cluster_statement_strongly_like_a_member_goes_back_to_them():
    import pipeline.match as M

    sr = 100
    alice, bob = _basis(0), _basis(1)
    audio = _audio_with([(0, 2.0, 0.1)], sr)
    seg = {"start": 0, "end": 2.0, "speaker_label": "S9", "is_overlap": False,
           "text": "Sure, until it confidently invents an API."}
    n = M.refine_segment_speakers(
        audio, sr, [seg], {"S9": {"contact_id": None}},
        {"alice": alice, "bob": bob}, _MarkerBackend({0.1: alice}),
    )
    assert n == 1 and seg["assignment"]["contact_id"] == "alice"


def test_flag_outsider_clusters_unmatches_a_non_participant_cluster():
    from pipeline.match import flag_outsider_clusters

    alice, jawad = _basis(0), _basis(3)
    assignment = {"S0": {"contact_id": "alice", "score": 0.4, "status": "matched"},
                  "S1": {"contact_id": "alice", "score": 0.9, "status": "matched"}}
    vecs = {"S0": jawad * 0.9 + alice * 0.4, "S1": alice}
    n = flag_outsider_clusters(vecs, assignment, {"jawad": jawad})
    assert n == 1
    assert assignment["S0"]["contact_id"] is None
    assert assignment["S1"]["contact_id"] == "alice"


def _out(start, end, label, voice=None, outsider_of=None, cluster_out=False):
    seg = {"start": start, "end": end, "speaker_label": label}
    if voice is not None:
        seg["_voice"] = voice
    if not cluster_out:
        seg["assignment"] = {"contact_id": None, "outsider": True}
        if outsider_of:
            seg["assignment"]["outsider_of"] = outsider_of
    return seg


def test_group_outsiders_numbers_one_voice_once_across_clusters():
    from pipeline.match import group_outsiders

    jawad, kashf = _basis(3), _basis(4)
    unknown = {"S2": {"contact_id": None}, "S3": {"contact_id": None},
               "S1": {"contact_id": "alice"}}
    segs = [
        {"start": 1.0, "end": 2.0, "speaker_label": "S1"},  # a member, untouched
        _out(8.0, 9.2, "S1", jawad, outsider_of="jawad"),
        _out(10.0, 11.0, "S2", kashf, cluster_out=True),
        _out(22.0, 22.4, "S3", None, cluster_out=True),  # too short: joins the latest
        _out(24.0, 25.4, "S1", jawad, outsider_of="jawad"),
    ]
    n = group_outsiders(segs, unknown, {"jawad": jawad, "kashf": kashf})
    assert n == 2
    assert "outsider_no" not in segs[0]
    assert [s["outsider_no"] for s in segs[1:]] == [1, 2, 2, 1]


def test_group_outsiders_treats_a_twice_enrolled_voice_as_one():
    from pipeline.match import group_outsiders

    shery = _basis(5)
    twin = shery * 0.97 + _basis(6) * 0.24  # same person enrolled again
    others = {"shery": shery, "twin": twin}
    a = shery * 0.75 + _basis(7) * 0.66  # scores shery a bit above twin
    b = twin * 0.75 + _basis(7) * 0.66  # scores twin a bit above shery
    segs = [_out(10.0, 11.0, "S1", a), _out(24.0, 25.0, "S1", b)]
    assert group_outsiders(segs, {"S1": {"contact_id": "alice"}}, others) == 1
    assert segs[0]["outsider_no"] == segs[1]["outsider_no"] == 1
