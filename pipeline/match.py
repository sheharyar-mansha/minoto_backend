"""Closed-set speaker IDENTIFICATION: diarized clusters -> enrolled contacts.

Every meeting member records a voice intro, so a meeting is a *closed set*: each
diarized speaker cluster should correspond to exactly one enrolled contact. We:

  1. Pool each cluster's cleanest speech (up to ~18s) and **re-embed it with the
     same pyannote/embedding model used at enrollment** (512-dim).

     CRITICAL INVARIANT: never reuse diarization's internal embeddings — pyannote
     3.1 diarizes with wespeaker (256-dim), which is **not** comparable to the
     enrollment vectors. A runtime assert + unit test guard the 512-dim contract.

  2. Each cluster takes its best-matching contact. Several clusters may share a
     contact only if their own voiceprints are alike (one person that diarization
     over-split); otherwise only the strongest claimant keeps the name.

  3. Accept a pair only when the cosine clears ``SPEAKER_MATCH_MIN_SCORE`` *and*
     beats the cluster's second-best contact by ``SPEAKER_MATCH_MIN_MARGIN``;
     otherwise the cluster is left ``unknown``. Top-2 candidate contact ids are
     always recorded.

The pure matching math (``cosine`` / ``match_clusters``) takes plain vectors so it
is unit-testable without audio or models; ``build_cluster_vectors`` is the only
part that touches the embedding backend.
"""

from __future__ import annotations

import logging

import numpy as np

from config.settings import settings
from pipeline.audio_io import slice_audio
from pipeline.speaker.backends import EMBEDDING_DIM, normalize_embedding_vector

log = logging.getLogger(__name__)

__all__ = ["cosine", "match_clusters", "build_cluster_vectors", "refine_segment_speakers"]

# Cap on how much of a cluster's speech we pool before embedding.
_MAX_POOL_SECONDS = 18.0
# Below this much overlap-free speech, embed the cluster from all its speech instead.
_MIN_CLEAN_SECONDS = 2.0
# Two clusters that pick the same contact are kept as the same person (an
# over-split voice) when their own voiceprints are at least this similar.
_SAME_PERSON_COSINE = 0.5


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity of two vectors; 0.0 if either is empty/zero."""
    a = np.asarray(a, dtype=np.float32).reshape(-1)
    b = np.asarray(b, dtype=np.float32).reshape(-1)
    if a.size == 0 or b.size == 0 or a.size != b.size:
        return 0.0
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return float(np.dot(a, b) / (na * nb))


def _subtract(span: tuple[float, float], others: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Remove every ``others`` interval from ``span``; return the leftover pieces."""
    pieces = [span]
    for os_, oe in others:
        nxt = []
        for s, e in pieces:
            if oe <= s or os_ >= e:
                nxt.append((s, e))
                continue
            if os_ > s:
                nxt.append((s, os_))
            if oe < e:
                nxt.append((oe, e))
        pieces = nxt
    return pieces


def clean_spans_by_label(turns: list[dict], min_piece_sec: float) -> dict[str, list[tuple[float, float]]]:
    """Per cluster, the parts of its turns where NO other cluster is talking.

    Overlapped speech muddies an embedding, but on roomy / far-field audio pyannote
    marks many small overlaps, so discarding a WHOLE turn whenever it touches another
    speaker (the old rule) left entire clusters with zero usable audio -> no vector
    -> "Speaker N". Cutting out just the overlapped part keeps most of the speech.
    """
    by_label: dict[str, list[tuple[float, float]]] = {}
    for t in turns:
        by_label.setdefault(str(t["speaker_label"]), []).append((float(t["start"]), float(t["end"])))
    out: dict[str, list[tuple[float, float]]] = {}
    for label, spans in by_label.items():
        others = [
            (float(t["start"]), float(t["end"])) for t in turns if str(t["speaker_label"]) != label
        ]
        pieces = []
        for span in spans:
            pieces.extend(p for p in _subtract(span, others) if p[1] - p[0] >= min_piece_sec)
        out[label] = pieces
    return out


def build_cluster_vectors(
    audio: np.ndarray,
    sr: int,
    turns: list[dict],
    backend,
    *,
    min_segment_sec: float | None = None,
    max_pool_seconds: float = _MAX_POOL_SECONDS,
) -> dict[str, np.ndarray]:
    """Pool each cluster's cleanest speech and embed it.

    Uses the overlap-free parts of the cluster's turns (longest first, up to
    ``max_pool_seconds``). If a cluster has under ``_MIN_CLEAN_SECONDS`` of clean
    speech, it falls back to ALL its speech: a slightly muddied voiceprint still
    identifies someone far more often than no voiceprint at all.

    Returns ``{speaker_label: vector}`` for clusters we could embed.
    """
    if min_segment_sec is None:
        min_segment_sec = settings.SPEAKER_MATCH_MIN_SEGMENT_SEC

    clean = clean_spans_by_label(turns, min_piece_sec=min_segment_sec)
    vectors: dict[str, np.ndarray] = {}
    for label in sorted({str(t["speaker_label"]) for t in turns}):
        spans = clean.get(label, [])
        clean_sec = sum(e - s for s, e in spans)
        source = "clean"
        if clean_sec < _MIN_CLEAN_SECONDS:
            spans = [
                (float(t["start"]), float(t["end"]))
                for t in turns
                if str(t["speaker_label"]) == label and float(t["end"]) - float(t["start"]) >= 0.3
            ]
            source = "all"
        spans.sort(key=lambda x: x[1] - x[0], reverse=True)

        pooled: list[np.ndarray] = []
        pooled_sec = 0.0
        for s, e in spans:
            if pooled_sec >= max_pool_seconds:
                break
            chunk = slice_audio(audio, sr, s, e)
            if chunk.size == 0:
                continue
            pooled.append(chunk)
            pooled_sec += chunk.size / sr

        if pooled_sec < 0.5:
            log.info("Cluster %s: only %.1fs of speech — not embedded.", label, pooled_sec)
            continue
        waveform = np.concatenate(pooled)
        vec = backend.embed_waveform(waveform, sr)
        vec = normalize_embedding_vector(vec)
        if vec is None:
            continue

        # CRITICAL INVARIANT: cluster vectors come from the SAME model as the
        # enrollment voiceprints (PYANNOTE_EMBEDDING_MODEL), so sizes must agree.
        assert vec.shape[0] == EMBEDDING_DIM, (
            f"cluster '{label}' embedding has dim {vec.shape[0]}, expected {EMBEDDING_DIM}; "
            "cluster and enrollment vectors must come from the same embedding model."
        )
        vectors[label] = vec
        log.info("Cluster %s: embedded %.1fs (%s speech; %.1fs clean available).",
                 label, pooled_sec, source, clean_sec)

    log.info("Built %d cluster embedding(s).", len(vectors))
    return vectors


def match_clusters(
    cluster_vectors: dict[str, np.ndarray],
    contact_vectors: dict[str, np.ndarray],
    *,
    min_score: float | None = None,
    min_margin: float | None = None,
    same_person_cosine: float = _SAME_PERSON_COSINE,
) -> dict[str, dict]:
    """Assign clusters to contacts (many clusters may map to one over-split person).

    Pure function: pass vectors, get decisions. No audio, no models.

    Returns ``{cluster_label: {contact_id|None, score, status, candidates}}`` where
    ``status`` is ``'matched'`` or ``'unknown'`` and ``candidates`` is the top-2
    contact ids by cosine (best first).
    """
    if min_score is None:
        min_score = settings.SPEAKER_MATCH_MIN_SCORE
    if min_margin is None:
        min_margin = settings.SPEAKER_MATCH_MIN_MARGIN

    labels = list(cluster_vectors.keys())
    contact_ids = list(contact_vectors.keys())
    result: dict[str, dict] = {}
    if not labels:
        return result

    # Per-cluster contact similarities, sorted best-first.
    sims: dict[str, list[tuple[str, float]]] = {}
    for lab in labels:
        cv = cluster_vectors[lab]
        scored = sorted(
            ((cid, cosine(cv, contact_vectors[cid])) for cid in contact_ids),
            key=lambda x: x[1],
            reverse=True,
        )
        sims[lab] = scored
        result[lab] = {
            "contact_id": None,
            "score": (scored[0][1] if scored else None),
            "status": "unknown",
            "candidates": [cid for cid, _ in scored[:2]],
        }

    if not contact_ids:
        return result

    # 1. Each cluster provisionally takes its own best contact when the score is
    #    convincing and clearly ahead of the runner-up.
    claims: dict[str, list[str]] = {}
    for lab in labels:
        scored = sims[lab]
        best_id, best_score = scored[0]
        # Single enrolled contact => no runner-up, so the margin test is vacuous and
        # only min_score gates acceptance. Intended, not a bug.
        second_score = scored[1][1] if len(scored) > 1 else -1.0
        if best_score >= min_score and (best_score - second_score) >= min_margin:
            claims.setdefault(best_id, []).append(lab)

    # 2. Several clusters may claim the same contact. Diarization often splits ONE
    #    voice into two clusters on far-field audio, so a strict 1:1 assignment
    #    left the second half as "Speaker N". Keep every claimant whose own
    #    voiceprint resembles the strongest claimant's (same person, over-split);
    #    drop the rest (a different voice that merely sounds closest to them).
    for cid, labs in claims.items():
        labs.sort(key=lambda lab: dict(sims[lab])[cid], reverse=True)
        anchor = cluster_vectors[labs[0]]
        for i, lab in enumerate(labs):
            same = i == 0 or cosine(cluster_vectors[lab], anchor) >= same_person_cosine
            if same:
                result[lab]["contact_id"] = cid
                result[lab]["status"] = "matched"
            else:
                log.info("Cluster %s also closest to %s but voice differs from %s — left unknown.",
                         lab, cid, labs[0])

    for lab in labels:
        log.info("Cluster %s -> %s (top: %s)", lab, result[lab]["contact_id"] or "unknown",
                 ", ".join(f"{c[:8]}={v:.2f}" for c, v in sims[lab][:3]))
    return result


def refine_segment_speakers(
    audio: np.ndarray,
    sr: int,
    segments: list[dict],
    cluster_assignment: dict[str, dict],
    contact_vectors: dict[str, np.ndarray],
    backend,
    *,
    min_sec: float | None = None,
    min_score: float | None = None,
    min_margin: float | None = None,
    min_gain: float | None = None,
    outsider_max_score: float | None = None,
    outsider_min_sec: float | None = None,
    outsider_min_words: int | None = None,
) -> int:
    """Second opinion per statement: fix statements a merged cluster mislabelled.

    Diarization sometimes lumps two people into one cluster for part of a meeting,
    and then every statement in it gets the cluster's name. Here each statement
    long enough to embed reliably is compared to the voiceprints on its own; it is
    relabelled only when it clearly belongs to someone else:
      * its best contact clears ``min_score`` and beats the runner-up by ``min_margin``,
      * and beats the cluster's contact by at least ``min_gain``.

    A statement that sounds like nobody enrolled (below ``outsider_max_score``
    against its cluster's member and below ``min_score`` against everyone, and at
    least ``outsider_min_sec`` long with ``outsider_min_words`` words) is marked an outsider instead: unknown speaker.

    Sets ``seg["assignment"]`` on relabelled segments (same shape as a
    cluster_assignment entry) and returns how many were changed.
    """
    min_sec = settings.SPEAKER_REFINE_MIN_SEC if min_sec is None else min_sec
    min_score = settings.SPEAKER_MATCH_MIN_SCORE if min_score is None else min_score
    min_margin = settings.SPEAKER_MATCH_MIN_MARGIN if min_margin is None else min_margin
    min_gain = settings.SPEAKER_REFINE_MIN_GAIN if min_gain is None else min_gain
    if outsider_max_score is None:
        outsider_max_score = settings.SPEAKER_OUTSIDER_MAX_SCORE
    if outsider_min_sec is None:
        outsider_min_sec = settings.SPEAKER_OUTSIDER_MIN_SEC
    if outsider_min_words is None:
        outsider_min_words = settings.SPEAKER_OUTSIDER_MIN_WORDS
    if not contact_vectors or len(contact_vectors) < 2:
        return 0

    changed = 0
    for seg in segments:
        if seg.get("is_overlap") or (seg["end"] - seg["start"]) < min_sec:
            continue
        current = cluster_assignment.get(seg.get("speaker_label"), {}).get("contact_id")
        if current is None:
            continue  # unknown clusters (outsiders) are never pulled into a member
        chunk = slice_audio(audio, sr, seg["start"], seg["end"])
        vec = normalize_embedding_vector(backend.embed_waveform(chunk, sr)) if chunk.size else None
        if vec is None or vec.shape[0] != EMBEDDING_DIM:
            continue
        scored = sorted(
            ((cid, cosine(vec, cv)) for cid, cv in contact_vectors.items()),
            key=lambda x: x[1],
            reverse=True,
        )
        (best_id, best), (_, second) = scored[0], scored[1]
        cur_score = dict(scored).get(current, -1.0)
        if (
            best_id != current
            and best >= min_score
            and best - second >= min_margin
            and best - cur_score >= min_gain
        ):
            seg["assignment"] = {
                "contact_id": best_id,
                "score": best,
                "status": "matched",
                "candidates": [cid for cid, _ in scored[:2]],
            }
            changed += 1
            log.info("Statement @%.1fs relabelled %s -> %s (%.2f vs %.2f)",
                     seg["start"], current[:8], best_id[:8], best, cur_score)
        elif (
            outsider_max_score > 0
            and cur_score < outsider_max_score
            and best < min_score
            and (seg["end"] - seg["start"]) >= outsider_min_sec
            and len(seg.get("words") or seg.get("text", "").split()) >= outsider_min_words
        ):
            seg["assignment"] = {
                "contact_id": None,
                "score": best,
                "status": "unknown",
                "candidates": [cid for cid, _ in scored[:2]],
                "outsider": True,
            }
            changed += 1
            log.info("Statement @%.1fs marked outsider (was %s %.2f, best %.2f)",
                     seg["start"], current[:8], cur_score, best)
    return changed
