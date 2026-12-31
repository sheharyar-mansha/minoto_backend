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

__all__ = [
    "cosine",
    "match_clusters",
    "build_cluster_vectors",
    "refine_segment_speakers",
    "flag_outsider_clusters",
    "group_outsiders",
]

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


def _best(vec: np.ndarray, vectors: dict[str, np.ndarray]) -> list[tuple[str, float]]:
    """Contacts sorted by cosine to ``vec``, best first."""
    return sorted(((cid, cosine(vec, cv)) for cid, cv in vectors.items()), key=lambda x: x[1], reverse=True)


def flag_outsider_clusters(
    cluster_vectors: dict[str, np.ndarray],
    assignment: dict[str, dict],
    other_vectors: dict[str, np.ndarray] | None,
    *,
    min_score: float | None = None,
    margin: float | None = None,
) -> int:
    """Un-match clusters that sound clearly more like an enrolled person who is NOT
    in this meeting than like the member they were matched to (a whole cluster of
    an outsider's speech). Returns how many clusters were un-matched."""
    if not other_vectors or not settings.SPEAKER_OUTSIDER_CHECK_OTHERS:
        return 0
    min_score = settings.SPEAKER_OUTSIDER_CLUSTER_MIN_SCORE if min_score is None else min_score
    margin = settings.SPEAKER_OUTSIDER_OTHER_MARGIN if margin is None else margin
    n = 0
    for lab, a in assignment.items():
        vec = cluster_vectors.get(lab)
        if vec is None or not a.get("contact_id"):
            continue
        ob_id, ob = _best(vec, other_vectors)[0]
        own = a.get("score") or 0.0
        if ob >= min_score and ob - own >= margin:
            log.info("Cluster %s sounds like non-participant %s (%.2f vs %.2f) — outsider.",
                     lab, ob_id[:8], ob, own)
            a.update(contact_id=None, status="unknown")
            n += 1
    return n


def refine_segment_speakers(
    audio: np.ndarray,
    sr: int,
    segments: list[dict],
    cluster_assignment: dict[str, dict],
    contact_vectors: dict[str, np.ndarray],
    backend,
    *,
    other_vectors: dict[str, np.ndarray] | None = None,
    min_sec: float | None = None,
    min_score: float | None = None,
    min_margin: float | None = None,
    min_gain: float | None = None,
    outsider_max_score: float | None = None,
    outsider_min_sec: float | None = None,
    outsider_min_words: int | None = None,
) -> int:
    """Second opinion per statement: fix statements a merged cluster mislabelled.

    Diarization sometimes lumps two people into one cluster (often a member and
    an outsider), and then every statement in it gets the cluster's name. Each
    statement is embedded on its own and compared to the meeting's voiceprints
    (``contact_vectors``) and, when given, to the voiceprints of enrolled people
    who are NOT in this meeting (``other_vectors``). In order:

      1. **Outsider, recognised** (``SPEAKER_OUTSIDER_CHECK_OTHERS``): it sounds
         clearly more like someone not in the meeting than like any participant.
      2. **Another member**: its best participant clears ``min_score``, beats the
         runner-up by ``min_margin`` and the cluster's member by ``min_gain``.
      3. **Outsider, unknown voice**: below ``outsider_max_score`` against its
         cluster's member and below ``min_score`` against everyone, at least
         ``outsider_min_sec`` long with ``outsider_min_words`` words.
      4. **Short reply** (``SPEAKER_SHORT_RELABEL``): a statement too short for 2
         ("Bye-bye") moves to another member only on a very clear lead.

    A statement in an UNKNOWN cluster is pulled into a member only when it matches
    them strongly (``SPEAKER_PULL_MIN_SCORE``). Overlapped statements are checked
    too unless ``SPEAKER_REFINE_OVERLAP`` is off.

    Sets ``seg["assignment"]`` on changed segments (same shape as a
    cluster_assignment entry, plus ``outsider``/``outsider_of`` for outsiders),
    keeps each checked statement's voiceprint in ``seg["_voice"]`` (used to group
    outsiders) and returns how many were changed.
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
    if not contact_vectors:
        return 0
    others = other_vectors if (other_vectors and settings.SPEAKER_OUTSIDER_CHECK_OTHERS) else {}
    short_on = settings.SPEAKER_SHORT_RELABEL
    short_min = settings.SPEAKER_SHORT_MIN_SEC
    shortest = min(min_sec, outsider_min_sec, short_min if short_on else min_sec)

    def assign(seg, contact_id, score, scored, **extra):
        seg["assignment"] = {
            "contact_id": contact_id,
            "score": score,
            "status": "matched" if contact_id else "unknown",
            "candidates": [cid for cid, _ in scored[:2]],
            **extra,
        }

    changed = 0
    for seg in segments:
        dur = seg["end"] - seg["start"]
        if dur < shortest or (seg.get("is_overlap") and not settings.SPEAKER_REFINE_OVERLAP):
            continue
        current = cluster_assignment.get(seg.get("speaker_label"), {}).get("contact_id")
        chunk = slice_audio(audio, sr, seg["start"], seg["end"])
        vec = normalize_embedding_vector(backend.embed_waveform(chunk, sr)) if chunk.size else None
        if vec is None or vec.shape[0] != EMBEDDING_DIM:
            continue
        seg["_voice"] = vec
        scored = _best(vec, contact_vectors)
        best_id, best = scored[0]
        second = scored[1][1] if len(scored) > 1 else -1.0
        ob_id, ob = _best(vec, others)[0] if others else (None, -1.0)
        n_words = len(seg.get("words") or seg.get("text", "").split())

        if current is None:
            # Unknown cluster: only a strong, clear match pulls it into a member.
            if (
                dur >= min_sec
                and best >= max(min_score, settings.SPEAKER_PULL_MIN_SCORE)
                and best - second >= min_margin
                and best - ob >= settings.SPEAKER_OUTSIDER_OTHER_MARGIN
            ):
                assign(seg, best_id, best, scored)
                changed += 1
                log.info("Statement @%.1fs pulled from unknown cluster -> %s (%.2f)",
                         seg["start"], best_id[:8], best)
            continue

        cur_score = dict(scored).get(current, -1.0)
        if (
            ob_id
            and dur >= outsider_min_sec
            and ob >= settings.SPEAKER_OUTSIDER_OTHER_MIN_SCORE
            and ob - best >= settings.SPEAKER_OUTSIDER_OTHER_MARGIN
        ):
            assign(seg, None, best, scored, outsider=True, outsider_of=ob_id)
            changed += 1
            log.info("Statement @%.1fs is a non-participant (%s %.2f vs member %.2f) — outsider",
                     seg["start"], ob_id[:8], ob, best)
        elif (
            dur >= min_sec
            and best_id != current
            and best >= min_score
            and best - second >= min_margin
            and best - cur_score >= min_gain
        ):
            assign(seg, best_id, best, scored)
            changed += 1
            log.info("Statement @%.1fs relabelled %s -> %s (%.2f vs %.2f)",
                     seg["start"], current[:8], best_id[:8], best, cur_score)
        elif (
            outsider_max_score > 0
            and cur_score < outsider_max_score
            and best < min_score
            and dur >= outsider_min_sec
            and n_words >= outsider_min_words
        ):
            assign(seg, None, best, scored, outsider=True)
            changed += 1
            log.info("Statement @%.1fs marked outsider (was %s %.2f, best %.2f)",
                     seg["start"], current[:8], cur_score, best)
        elif (
            short_on
            and dur < min_sec
            and best_id != current
            and best >= settings.SPEAKER_SHORT_MIN_SCORE
            and best - cur_score >= settings.SPEAKER_SHORT_MIN_GAIN
            and best - ob >= 0.1
        ):
            assign(seg, best_id, best, scored)
            changed += 1
            log.info("Short statement @%.1fs relabelled %s -> %s (%.2f vs %.2f)",
                     seg["start"], current[:8], best_id[:8], best, cur_score)
    return changed


def group_outsiders(
    segments: list[dict],
    cluster_assignment: dict[str, dict],
    other_vectors: dict[str, np.ndarray] | None = None,
    *,
    same_voice: float = 0.45,
    recent_sec: float = 30.0,
) -> int:
    """Number the outsiders by VOICE, so one outsider is one "OutSider N".

    Diarization often gives one outsider two clusters ("OutSider 1" and
    "OutSider 3"), and per-statement outsiders all shared a plain "OutSider".
    Every outsider statement (refined outsider, or statement in an unknown
    cluster) gets ``seg["outsider_no"]`` (1, 2, … in order of first appearance):

      * same recognised non-participant voice -> same number;
      * else a voiceprint like an existing outsider's -> that number;
      * else the same diarization cluster as an earlier outsider -> its number;
      * else (a reply too short to judge) the most recent outsider within
        ``recent_sec``; otherwise a new number.

    Returns how many outsiders were found.
    """
    others = other_vectors if (other_vectors and settings.SPEAKER_OUTSIDER_CHECK_OTHERS) else {}
    groups: list[dict] = []
    by_cluster: dict[str, int] = {}

    for seg in sorted(segments, key=lambda s: s["start"]):
        a = seg.get("assignment")
        if a is not None:
            is_out = not a.get("contact_id")
            from_cluster = False
        else:
            is_out = not cluster_assignment.get(seg.get("speaker_label"), {}).get("contact_id")
            from_cluster = True
        if not is_out:
            continue
        dur = seg["end"] - seg["start"]
        vec = seg.get("_voice")
        oscores = dict(_best(vec, others)) if (vec is not None and others) else {}
        ob_id, ob = max(oscores.items(), key=lambda x: x[1]) if oscores else (None, -1.0)
        need = settings.SPEAKER_OUTSIDER_OTHER_MIN_SCORE if dur >= 0.8 else 0.45
        ident = (a or {}).get("outsider_of") or (ob_id if ob >= need else None)

        g = None
        if ident is not None:
            # Join the outsider recognised as this voice. Two enrolled voiceprints
            # that score almost alike (one person enrolled twice) count as one.
            cands = [
                (oscores.get(gr["ident"], 1.0 if gr["ident"] == ident else -1.0), i)
                for i, gr in enumerate(groups)
                if gr["ident"] is not None
            ]
            cands = [(sc, i) for sc, i in cands if sc >= max(need, ob - 0.1)]
            if cands:
                g = max(cands)[1]
            elif dur < 0.8:
                ident = None  # a short clip may join an outsider, never found one
        if g is None and vec is not None and dur >= 0.8:
            sims = [
                (i, cosine(vec, np.mean(gr["vecs"], axis=0)))
                for i, gr in enumerate(groups)
                if gr["vecs"] and (ident is None or gr["ident"] in (None, ident))
            ]
            if sims:
                i, sim = max(sims, key=lambda x: x[1])
                if sim >= same_voice:
                    g = i
        if g is None and ident is None:
            if from_cluster and seg.get("speaker_label") in by_cluster:
                g = by_cluster[seg["speaker_label"]]
            elif (
                (vec is None or dur < 0.8)
                and groups
                and seg["start"] - max(gr["last"] for gr in groups) <= recent_sec
            ):
                g = max(range(len(groups)), key=lambda i: groups[i]["last"])
        if g is None:
            groups.append({"ident": ident, "vecs": [], "last": seg["end"]})
            g = len(groups) - 1
        gr = groups[g]
        if gr["ident"] is None and ident is not None:
            gr["ident"] = ident
        if vec is not None and dur >= 0.8:
            gr["vecs"].append(vec)
        gr["last"] = max(gr["last"], seg["end"])
        if from_cluster:
            by_cluster.setdefault(seg.get("speaker_label"), g)
        seg["outsider_no"] = g + 1
    return len(groups)
