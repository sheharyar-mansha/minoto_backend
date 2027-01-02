"""Transcript generation entry point — the real single-device pipeline.

Orchestrates, for one completed meeting:

    load -> diarize -> re-embed clusters & identify contacts -> transcribe ->
    assign words to speakers -> resolve labels -> persist segments + merged text
    -> generate minutes (Gemini)

Design: pyannote-first closed-set speaker IDENTIFICATION. Because every member is
enrolled, each diarized cluster is matched 1:1 to a contact (see ``pipeline.match``).

Graceful degradation: if diarization is unavailable (no HF token / model access),
we fall back to an ASR-only transcript with a single ``OutSider 1`` label rather
than failing. Minutes generation is always non-fatal (skipped without a Gemini
key). Any hard error marks the transcript ``failed`` with a message, never crashes
the worker thread.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete
from sqlalchemy.orm import Session

from config.settings import UPLOAD_DIR, settings
from models.meeting import Meeting
from models.meeting_transcript import MeetingTranscript
from models.meeting_transcript_segment import MeetingTranscriptSegment
from pipeline import OUTSIDER_LABEL, PIPELINE_VERSION
from pipeline.assemble import (
    assign_words_to_turns,
    flatten_words,
    format_merged_text,
    group_words_into_segments,
)
from pipeline.confidential import apply_confidential_commands
from pipeline.conflicts import detect_conflict_commands
from pipeline.expunge import apply_expunge_commands
from pipeline.important import apply_important_commands
from pipeline.refreshments import mark_refreshment_chatter
from pipeline.reminders import detect_reminder_commands
from utils.ids import new_id

log = logging.getLogger(__name__)


@dataclass
class _MinutesSeg:
    """Duck-typed segment for gemini_minutes.generate_minutes (.text/.speaker_name)."""

    text: str
    speaker_name: str
    important: bool = False  # marked "important" in the meeting (IMPORTANT_IN_SUMMARY)


def _set_stage(db: Session, tx: MeetingTranscript, stage: str) -> None:
    tx.pipeline_stage = stage
    db.commit()


# Overlaps shorter than this are diarization boundary jitter, not crosstalk.
_MIN_OVERLAP_SEC = 0.3


def _mark_overlaps(turns: list[dict]) -> list[dict]:
    """Flag each turn that overlaps a different-speaker turn by > _MIN_OVERLAP_SEC."""
    for i, a in enumerate(turns):
        a["is_overlap"] = False
    for i, a in enumerate(turns):
        for j, b in enumerate(turns):
            if i == j or a["speaker_label"] == b["speaker_label"]:
                continue
            if min(a["end"], b["end"]) - max(a["start"], b["start"]) > _MIN_OVERLAP_SEC:
                a["is_overlap"] = True
                break
    return turns


def _speaker_label_map(labels: list[str]) -> dict[str, str]:
    """Stable 'OutSider N' names (people with no enrolled voice match), in order of first appearance."""
    mapping: dict[str, str] = {}
    n = 0
    for lab in labels:
        if lab not in mapping:
            n += 1
            mapping[lab] = f"{OUTSIDER_LABEL} {n}"
    return mapping


def _build_initial_prompt(contacts, meeting_title: str) -> str | None:
    names = []
    for c in contacts:
        nm = (c.spoken_name or c.name or "").strip()
        if nm:
            names.append(nm)
    parts = []
    if meeting_title:
        parts.append(f"Meeting: {meeting_title}.")
    if names:
        parts.append("Participants: " + ", ".join(dict.fromkeys(names)) + ".")
    return " ".join(parts) if parts else None


def generate_meeting_transcript(
    db: Session,
    *,
    meeting_id: str,
    conducted_at: datetime,
    final_elapsed_seconds: int | None,
) -> None:
    """Populate/refresh the MeetingTranscript (+ segments + minutes) for a meeting."""
    meeting = db.get(Meeting, meeting_id)
    if meeting is None:
        log.warning("Transcript requested for missing meeting=%s", meeting_id)
        return

    tx = db.get(MeetingTranscript, meeting_id)
    if tx is None:
        tx = MeetingTranscript(meeting_id=meeting_id)
        db.add(tx)
    tx.pipeline_version = PIPELINE_VERSION
    tx.status = "processing"
    tx.pipeline_stage = "queued"
    tx.error_message = None
    tx.minutes_json = None
    tx.merged_text = None
    db.commit()

    # Clear any previous segments (regenerate is idempotent).
    db.execute(delete(MeetingTranscriptSegment).where(MeetingTranscriptSegment.meeting_id == meeting_id))
    db.commit()

    try:
        _run_pipeline(db, meeting, tx)
    except Exception as exc:  # noqa: BLE001 — pipeline must never crash the worker
        log.exception("Transcript pipeline failed for meeting=%s", meeting_id)
        tx.status = "failed"
        tx.pipeline_stage = "failed"
        tx.error_message = f"{type(exc).__name__}: {exc}"[:1000]
        db.commit()


def _run_pipeline(
    db: Session, meeting: Meeting, tx: MeetingTranscript, *, minutes: bool = True
) -> None:
    from pipeline.audio_io import load_mono_wav

    # --- Load ---------------------------------------------------------------
    _set_stage(db, tx, "loading")
    recording = meeting.recording
    if recording is None or not recording.file_path:
        raise RuntimeError("Meeting has no recording to transcribe.")
    audio_path = UPLOAD_DIR / recording.file_path
    if not audio_path.is_file():
        raise RuntimeError(f"Recording file is missing: {recording.file_path}")

    contacts = list(meeting.contacts)
    raw_audio, sr = load_mono_wav(audio_path)
    if raw_audio.size == 0:
        raise RuntimeError("Recording decoded to empty audio.")

    # Loudness normalization is applied ONLY to the copy fed to the ASR, where
    # amplifying a quiet/distant speaker improves word accuracy. Diarization and
    # speaker-matching keep the RAW audio on purpose: both are loudness-robust,
    # and boosting a quiet, roomy recording also lifts background noise and the
    # pauses between turns toward speech level, which can blur speaker boundaries
    # and merge adjacent turns into one. Toggle via AUDIO_NORMALIZE.
    asr_audio = raw_audio
    if settings.AUDIO_NORMALIZE:
        from pipeline.audio_io import normalize_loudness

        asr_audio, gain = normalize_loudness(
            raw_audio,
            target_rms=settings.AUDIO_TARGET_RMS,
            max_gain=settings.AUDIO_MAX_GAIN,
        )
        if gain != 1.0:
            log.info("Loudness-normalized ASR audio for meeting=%s (gain x%.2f)", meeting.id, gain)

    # Enrolled voiceprints for identification (same model as cluster embeddings).
    contact_vectors = _load_contact_vectors(contacts)
    # Voiceprints of enrolled people NOT in this meeting: an outsider who walks in
    # is often a teammate, and recognising their voice beats guessing.
    other_vectors = (
        _load_other_vectors(meeting, contacts) if settings.SPEAKER_OUTSIDER_CHECK_OTHERS else {}
    )

    # --- Diarize ------------------------------------------------------------
    _set_stage(db, tx, "diarizing")
    from pipeline.diarize import diarize

    # Let pyannote estimate the count, capped at participants + headroom for
    # outsiders. An exact count merges an outsider into a member; no ceiling lets
    # far-field audio over-split one voice into several clusters.
    extra = settings.DIARIZATION_MAX_EXTRA_SPEAKERS
    max_speakers = (len(contacts) + extra) if (contacts and extra > 0) else None
    min_speakers = 1
    if settings.DIARIZATION_MIN_SPEAKERS_FROM_PARTICIPANTS and len(contact_vectors) > 1:
        min_speakers = len(contact_vectors)
    if max_speakers is not None:
        max_speakers = max(max_speakers, min_speakers)
    turns = diarize(
        audio_path,
        waveform=raw_audio,
        sample_rate=sr,
        min_speakers=min_speakers,
        max_speakers=max_speakers,  # None => pyannote estimates the count itself
    )

    initial_prompt = _build_initial_prompt(contacts, meeting.title)

    if turns is None:
        # Graceful degradation: no diarization -> ASR-only, single speaker.
        log.warning("Diarization unavailable for meeting=%s — ASR-only transcript.", meeting.id)
        _run_asr_only(db, meeting, tx, asr_audio, initial_prompt, minutes=minutes)
        return

    turns = _mark_overlaps(turns)

    # --- Identify speakers --------------------------------------------------
    _set_stage(db, tx, "matching")
    try:
        cluster_assignment = _match_speakers(raw_audio, sr, turns, contact_vectors, other_vectors)
    except Exception:
        # Embedding/matching failure must not sink an otherwise-good diarized
        # transcript — label every cluster unknown and keep going.
        log.exception("Speaker matching failed for meeting=%s — labelling all unknown.", meeting.id)
        cluster_assignment = {
            lab: {"contact_id": None, "score": None, "status": "unknown", "candidates": []}
            for lab in {t["speaker_label"] for t in turns}
        }

    # --- Transcribe ---------------------------------------------------------
    _set_stage(db, tx, "transcribing")
    from pipeline.transcribe import transcribe_file

    asr_segments = transcribe_file(asr_audio, initial_prompt=initial_prompt)

    # --- Assemble -----------------------------------------------------------
    _set_stage(db, tx, "assembling")
    words = assign_words_to_turns(flatten_words(asr_segments), turns)
    grouped = group_words_into_segments(words)

    if settings.SPEAKER_REFINE and contact_vectors:
        try:
            from pipeline.match import refine_segment_speakers
            from pipeline.speaker.backends import get_embedding_backend

            n = refine_segment_speakers(
                raw_audio, sr, grouped, cluster_assignment, contact_vectors, get_embedding_backend(),
                other_vectors=other_vectors,
            )
            log.info("Per-statement check relabelled %d statement(s) for meeting=%s.", n, meeting.id)
        except Exception:
            log.exception("Per-statement speaker check failed for meeting=%s (non-fatal).", meeting.id)

    if settings.SPEAKER_GROUP_OUTSIDERS:
        try:
            from pipeline.match import group_outsiders

            n = group_outsiders(grouped, cluster_assignment, other_vectors)
            log.info("Found %d outsider(s) for meeting=%s.", n, meeting.id)
        except Exception:
            log.exception("Outsider grouping failed for meeting=%s (non-fatal).", meeting.id)

    contacts_by_id = {c.id: c for c in contacts}
    label_fallback = _speaker_label_map([t["speaker_label"] for t in turns])

    persisted = _persist_segments(
        db, meeting, grouped, cluster_assignment, contacts_by_id, label_fallback
    )

    # Command utterances ("expunge …") are control, not content — keep them out of
    # the plain-text record, like tea/coffee side talk. Expunged statements stay
    # (the app shows them blue).
    tx.merged_text = format_merged_text(_plain_text_lines(persisted))
    db.commit()

    # --- Minutes ------------------------------------------------------------
    # The summary is written on demand (POST /meetings/{id}/summary) unless
    # AUTO_GENERATE_SUMMARY is on.
    if minutes and settings.AUTO_GENERATE_SUMMARY:
        _generate_minutes(db, meeting, tx, persisted)

    tx.status = "completed"
    tx.pipeline_stage = "completed"
    tx.generated_at = datetime.now()
    db.commit()
    log.info("Transcript completed for meeting=%s (%d segments)", meeting.id, len(persisted))


def _run_asr_only(
    db: Session,
    meeting: Meeting,
    tx: MeetingTranscript,
    audio,
    initial_prompt: str | None,
    *,
    minutes: bool = True,
) -> None:
    """Fallback path when diarization is unavailable: transcribe, label OutSider 1."""
    _set_stage(db, tx, "transcribing")
    from pipeline.transcribe import transcribe_file

    asr_segments = transcribe_file(audio, initial_prompt=initial_prompt)

    _set_stage(db, tx, "assembling")
    words = assign_words_to_turns(flatten_words(asr_segments), [])  # no turns
    grouped = group_words_into_segments(words)

    # One unknown speaker (label None). "expunge my last statement" still resolves
    # (same speaker); "expunge last statement of <name>" finds no match and no-ops.
    resolved: list[dict] = [
        {
            "speaker_label": None,
            "names": [],
            "text": seg["text"].strip(),
            "label_name": f"{OUTSIDER_LABEL} 1",
            "name_source": "fallback",
            "match_status": "unknown",
            "contact_id": None,
            "score": None,
            "candidates": [],
            "start": seg["start"],
            "end": seg["end"],
            "confidence": seg["confidence"],
            "is_overlap": False,
            "words": seg["words"],
        }
        for seg in grouped
        if seg["text"].strip()
    ]
    resolved = _drop_repeats(meeting, resolved)
    resolved = _mark_confidential_and_chatter(meeting, resolved)
    content = _meeting_talk(resolved)
    _mark_important(meeting, content)
    apply_expunge_commands(
        content,
        allow_revert=settings.DETECT_EXPUNGE_REVERT,
        others_limit=settings.EXPUNGE_OTHERS_MAX if settings.LIMIT_EXPUNGE_OTHERS else None,
    )
    # Unknown speaker: conflict commands are hidden but nothing is recorded.
    actions = detect_conflict_commands(content, {})
    reminders = detect_reminder_commands(content, _meeting_start(meeting))
    # One unidentified voice throughout: merging would make one giant line.
    persisted, items = _persist_resolved(db, meeting, resolved, merge=False)
    _store_conflicts(db, meeting, actions, _meeting_talk(items))
    _store_reminders(db, meeting, reminders, _meeting_talk(items))

    tx.merged_text = format_merged_text(_plain_text_lines(persisted))
    db.commit()

    # The summary is written on demand (POST /meetings/{id}/summary) unless
    # AUTO_GENERATE_SUMMARY is on.
    if minutes and settings.AUTO_GENERATE_SUMMARY:
        _generate_minutes(db, meeting, tx, persisted)

    tx.status = "completed"
    tx.pipeline_stage = "completed"
    tx.generated_at = datetime.now()
    db.commit()
    log.info("ASR-only transcript completed for meeting=%s (%d segments)", meeting.id, len(persisted))


class _CaptureSession:
    """Stands in for the DB session in a preview run: keeps added rows, writes nothing."""

    def __init__(self) -> None:
        self.rows: list = []

    def add(self, obj) -> None:
        self.rows.append(obj)

    def commit(self) -> None:
        pass

    def execute(self, *a, **k) -> None:
        pass

    def rollback(self) -> None:
        pass


def preview_meeting_transcript(meeting: Meeting) -> list[MeetingTranscriptSegment]:
    """Run the full offline pipeline on a meeting and return its segments WITHOUT
    saving anything (no transcript row, no segments, no minutes). For trying the
    current pipeline from Postman/curl and comparing with what is stored."""
    from types import SimpleNamespace

    capture = _CaptureSession()
    tx = SimpleNamespace(pipeline_stage=None, merged_text=None, minutes_json=None,
                         status=None, generated_at=None)
    _run_pipeline(capture, meeting, tx, minutes=False)  # type: ignore[arg-type]
    segs = [r for r in capture.rows if isinstance(r, MeetingTranscriptSegment)]
    return sorted(segs, key=lambda r: r.start_sec)


def _load_contact_vectors(contacts) -> dict[str, "object"]:
    from pipeline.speaker.backends import EMBEDDING_DIM, deserialize_embedding

    vectors: dict[str, object] = {}
    for c in contacts:
        vec = deserialize_embedding(c.voice_embedding_json)
        if vec is None:
            continue
        if vec.shape[0] != EMBEDDING_DIM:
            log.warning(
                "Voiceprint of contact %s (%s) is %d-dim but the configured model gives %d-dim "
                "— ignored. Run scripts/reembed_voiceprints.py.",
                c.id, c.name, vec.shape[0], EMBEDDING_DIM,
            )
            continue
        vectors[c.id] = vec
    log.info("Loaded %d enrolled voiceprint(s) of %d contact(s).", len(vectors), len(contacts))
    return vectors


def _load_other_vectors(meeting: Meeting, contacts) -> dict[str, "object"]:
    """Voiceprints of every enrolled contact who is NOT in this meeting."""
    from sqlalchemy.orm import object_session

    from models.contact import Contact

    sess = object_session(meeting)
    if sess is None:
        return {}
    in_meeting = {c.id for c in contacts}
    others = [
        c for c in sess.query(Contact).filter(Contact.voice_embedding_json.isnot(None)).all()
        if c.id not in in_meeting
    ]
    return _load_contact_vectors(others)


def _match_speakers(audio, sr, turns, contact_vectors, other_vectors=None) -> dict[str, dict]:
    from pipeline.match import build_cluster_vectors, flag_outsider_clusters, match_clusters
    from pipeline.speaker.backends import get_embedding_backend

    if not contact_vectors:
        # No enrolled voiceprints -> everyone unknown, but we still diarize.
        labels = {t["speaker_label"] for t in turns}
        return {lab: {"contact_id": None, "score": None, "status": "unknown", "candidates": []} for lab in labels}

    backend = get_embedding_backend()
    cluster_vectors = build_cluster_vectors(audio, sr, turns, backend)
    assignment = match_clusters(cluster_vectors, contact_vectors)
    flag_outsider_clusters(cluster_vectors, assignment, other_vectors)
    return assignment


def _persist_segments(
    db: Session,
    meeting: Meeting,
    grouped: list[dict],
    cluster_assignment: dict[str, dict],
    contacts_by_id: dict,
    label_fallback: dict[str, str],
) -> list[dict]:
    # 1. Resolve each segment's speaker identity + display name.
    resolved: list[dict] = []
    for seg in grouped:
        text = seg["text"].strip()
        if not text:
            continue
        label = seg["speaker_label"]
        assignment = seg.get("assignment") or (
            cluster_assignment.get(label, {}) if label is not None else {}
        )
        contact_id = assignment.get("contact_id")
        score = assignment.get("score")
        candidates = assignment.get("candidates") or []

        names: list[str] = []
        if contact_id and contact_id in contacts_by_id:
            contact = contacts_by_id[contact_id]
            if contact.spoken_name:
                label_name, name_source = contact.spoken_name, "spoken"
            else:
                label_name, name_source = contact.name, "fallback"
            match_status = "matched"
            names = [contact.spoken_name or "", contact.name or ""]
        elif seg.get("outsider_no"):
            # Outsiders numbered by voice (one person = one "OutSider N").
            n = seg["outsider_no"]
            label_name, name_source, match_status = f"{OUTSIDER_LABEL} {n}", "fallback", "unknown"
            contact_id, label = None, f"OUTSIDER_{n}"
        elif assignment.get("outsider"):
            # Sounds like nobody enrolled, though diarization put it in a member's
            # cluster: its own anonymous speaker, never that member's statement.
            label_name, name_source, match_status = OUTSIDER_LABEL, "fallback", "unknown"
            contact_id, label = None, "OUTSIDER"
        else:
            label_name = label_fallback.get(label, f"{OUTSIDER_LABEL} 1")
            name_source = "fallback"
            match_status = "unknown"
            contact_id = None

        resolved.append(
            {
                # A matched person is ONE speaker even if diarization split them
                # across clusters, so "expunge my last statement" finds all of it.
                "speaker_label": contact_id or label,
                "names": names,
                "text": text,
                "label_name": label_name,
                "name_source": name_source,
                "match_status": match_status,
                "contact_id": contact_id,
                "score": score,
                "candidates": candidates,
                "start": seg["start"],
                "end": seg["end"],
                "confidence": seg["confidence"],
                "is_overlap": bool(seg["is_overlap"]),
                "words": seg["words"],
            }
        )

    # 1b. "Off the record …" confidential parts are tagged is_confidential (shown to
    #     the owner only, behind their password); tea/coffee side talk is tagged
    #     is_chatter.
    #     Commands below only look at meeting talk; positions in `content` line up
    #     with the meeting-talk rows of `persisted`.
    resolved = _drop_repeats(meeting, resolved)
    resolved = _mark_confidential_and_chatter(meeting, resolved)
    content = _meeting_talk(resolved)

    # 1c. "Mark that as important" (before expunge/reminders, so their look-back
    #     skips these command lines). Annotates is_command / is_important.
    _mark_important(meeting, content)

    # 2. Detect + apply spoken expunge commands (annotates is_command/is_expunged).
    apply_expunge_commands(
        content,
        allow_revert=settings.DETECT_EXPUNGE_REVERT,
        others_limit=settings.EXPUNGE_OTHERS_MAX if settings.LIMIT_EXPUNGE_OTHERS else None,
    )

    # 2b. "Don't put me in a meeting with X" commands (after expunge, so an
    #     expunged command is ignored). Marks them is_command too.
    participants = {
        cid: [c.spoken_name or "", c.name or ""] for cid, c in contacts_by_id.items()
    }
    actions = detect_conflict_commands(content, participants)
    # 2c. "Remind us of this on 23rd Dec" (the time capsule). Marks is_command too.
    reminders = detect_reminder_commands(content, _meeting_start(meeting))

    # 3. Persist rows (back-to-back lines of one speaker stored as one line) and
    #    return the lightweight list for merged-text/minutes. Commands keep
    #    pointing at their own statement through `items` (one per statement).
    persisted, items = _persist_resolved(
        db, meeting, resolved, merge=settings.MERGE_SAME_SPEAKER_LINES
    )
    _store_conflicts(db, meeting, actions, _meeting_talk(items))
    _store_reminders(db, meeting, reminders, _meeting_talk(items))
    return persisted


def _drop_repeats(meeting: Meeting, resolved: list[dict]) -> list[dict]:
    """Leave out word-for-word repeats by the same speaker (``settings.DROP_REPEATED_LINES``)."""
    if not settings.DROP_REPEATED_LINES:
        return resolved
    try:
        from pipeline.repeats import drop_repeated_statements

        kept, n = drop_repeated_statements(resolved)
        if n:
            log.info("Dropped %d repeated statement(s) for meeting=%s.", n, meeting.id)
        return kept
    except Exception:
        log.exception("Repeated-statement check failed for meeting=%s (non-fatal).", meeting.id)
        return resolved


def _mark_chatter(meeting: Meeting, resolved: list[dict]) -> list[dict]:
    """Tag tea/coffee side talk ``is_chatter`` (``settings.MARK_REFRESHMENT_CHATTER``)."""
    if not settings.MARK_REFRESHMENT_CHATTER:
        return resolved
    marked, tagged = mark_refreshment_chatter(
        resolved, include_members=settings.CHATTER_INCLUDE_MEMBERS
    )
    if tagged:
        log.info("Tagged %d tea/coffee sentence(s) as side talk in meeting=%s.", tagged, meeting.id)
    return marked


def _mark_important(meeting: Meeting, content: list[dict]) -> None:
    """Spoken "mark … as important" commands (``settings.DETECT_IMPORTANT_COMMANDS``)."""
    if not settings.DETECT_IMPORTANT_COMMANDS:
        return
    n = apply_important_commands(content)
    if n:
        log.info("Marked %d statement(s) important in meeting=%s.", n, meeting.id)


def _mark_confidential_and_chatter(meeting: Meeting, resolved: list[dict]) -> list[dict]:
    """Confidential commands first (``settings.DETECT_CONFIDENTIAL_COMMANDS``), then
    tea/coffee side talk on what is not confidential. Order is kept."""
    if settings.DETECT_CONFIDENTIAL_COMMANDS:
        resolved, n = apply_confidential_commands(resolved)
        if n:
            log.info("Kept %d confidential piece(s) out of the transcript for meeting=%s.", n, meeting.id)
    else:
        resolved = [{**s, "is_confidential": False} for s in resolved]
    for i, s in enumerate(resolved):
        s["_pos"] = i
    public = [s for s in resolved if not s["is_confidential"]]
    marked = _mark_chatter(meeting, public)
    # Put confidential pieces back where they were (side talk may have split statements).
    out: list[dict] = []
    conf = iter(s for s in resolved if s["is_confidential"])
    nxt = next(conf, None)
    for s in marked:
        while nxt is not None and nxt["_pos"] < s["_pos"]:
            out.append(nxt)
            nxt = next(conf, None)
        out.append(s)
    while nxt is not None:
        out.append(nxt)
        nxt = next(conf, None)
    for s in out:
        s.pop("_pos", None)
        s.setdefault("is_chatter", False)
    return out


def _meeting_talk(items: list[dict]) -> list[dict]:
    """Everything except tea/coffee side talk and confidential parts."""
    return [s for s in items if not s.get("is_chatter") and not s.get("is_confidential")]


def _plain_text_lines(persisted: list[dict]) -> list[dict]:
    """Lines for the merged plain-text record: no commands, side talk or confidential parts."""
    return [
        p for p in persisted
        if not p["is_command"] and not p.get("is_chatter") and not p.get("is_confidential")
    ]


def _meeting_start(meeting: Meeting) -> datetime | None:
    """When recording began: completion time minus the recorded length (falls back
    to the scheduled start). Reminder dates/times are worked out from this."""
    if meeting.conducted_at is not None and meeting.final_elapsed_seconds:
        return meeting.conducted_at - timedelta(seconds=int(meeting.final_elapsed_seconds))
    return meeting.scheduled_at


def _store_reminders(db: Session, meeting: Meeting, reminders, persisted: list[dict]) -> None:
    """Save detected time-capsule reminders (non-fatal)."""
    if isinstance(db, _CaptureSession):
        return  # preview run: nothing is saved
    try:
        from services.reminders import apply_meeting_reminders

        n = apply_meeting_reminders(db, meeting.id, reminders, persisted)
        if n:
            log.info("Stored %d time-capsule reminder(s) for meeting=%s.", n, meeting.id)
    except Exception:
        db.rollback()
        log.exception("Storing reminders failed for meeting=%s (non-fatal).", meeting.id)


def _store_conflicts(db: Session, meeting: Meeting, actions, persisted: list[dict]) -> None:
    """Save detected conflict commands (non-fatal: the transcript still completes)."""
    if isinstance(db, _CaptureSession):
        return  # preview run: nothing is saved
    try:
        from services.conflicts import apply_meeting_conflicts

        n = apply_meeting_conflicts(db, meeting.id, actions, [p["segment_id"] for p in persisted])
        if n:
            log.info("Stored %d member conflict change(s) for meeting=%s.", n, meeting.id)
    except Exception:
        db.rollback()
        log.exception("Storing member conflicts failed for meeting=%s (non-fatal).", meeting.id)


_SPECIAL_FLAGS = ("is_command", "is_expunged", "is_chatter", "is_confidential", "is_important")


def _mergeable(a: dict, b: dict) -> bool:
    """Two back-to-back statements that can be shown as one line: same speaker and
    neither is a command, expunged, side talk, confidential or important (those
    stay their own line so they can be shown, restored or marked on their own)."""
    if any(a.get(f) or b.get(f) for f in _SPECIAL_FLAGS):
        return False
    return a.get("speaker_label") == b.get("speaker_label") and a.get("label_name") == b.get("label_name")


def merge_same_speaker_runs(resolved: list[dict]) -> list[list[dict]]:
    """Group statements into stored lines: runs of back-to-back plain statements by
    the same speaker become one group; everything else is a group of one."""
    groups: list[list[dict]] = []
    for seg in resolved:
        if groups and _mergeable(groups[-1][-1], seg):
            groups[-1].append(seg)
        else:
            groups.append([seg])
    return groups


def _join_group(group: list[dict]) -> dict:
    """One statement made from a run of statements (text, times, words joined)."""
    if len(group) == 1:
        return group[0]
    first, last = group[0], group[-1]
    spans = [max(g["end"] - g["start"], 0.0) for g in group]
    confs = [(g.get("confidence"), d) for g, d in zip(group, spans) if g.get("confidence") is not None]
    total = sum(d for _, d in confs)
    return {
        **first,
        "text": " ".join(g["text"].strip() for g in group if g["text"].strip()),
        "end": last["end"],
        "confidence": (sum(c * d for c, d in confs) / total) if total else first.get("confidence"),
        "is_overlap": any(g.get("is_overlap") for g in group),
        "words": [w for g in group for w in (g.get("words") or [])],
    }


def _line_entry(segment_id: str, seg: dict) -> dict:
    return {
        "segment_id": segment_id,
        "start": seg["start"],
        "label_name": seg["label_name"],
        "text": seg["text"],
        **{f: bool(seg.get(f)) for f in _SPECIAL_FLAGS},
    }


def _persist_resolved(
    db: Session, meeting: Meeting, resolved: list[dict], *, merge: bool = False
) -> tuple[list[dict], list[dict]]:
    """Write resolved+annotated segments.

    With ``merge``, back-to-back plain statements by one speaker are stored as ONE
    line ("abcd. ef." + "ghi." -> "abcd. ef. ghi."); an expunged, command,
    confidential, side-talk or important statement always stays its own line.

    Returns ``(lines, items)``: ``lines`` has one {segment_id,start,label_name,
    text,flags} per stored row (merged text / minutes); ``items`` has one per
    statement in ``resolved`` (same order, own text) with the id of the row it
    went into, so commands found by position still point at the right line.
    """
    groups = merge_same_speaker_runs(resolved) if merge else [[seg] for seg in resolved]
    lines: list[dict] = []
    items: list[dict] = []
    for group in groups:
        seg = _join_group(group)
        candidates = seg.get("candidates") or []
        row = MeetingTranscriptSegment(
            id=new_id(),
            meeting_id=meeting.id,
            matched_contact_id=seg.get("contact_id"),
            label_name=seg["label_name"],
            name_source=seg["name_source"],
            match_status=seg["match_status"],
            match_score=seg.get("score"),
            candidate_contact_ids=(json.dumps(candidates) if candidates else None),
            is_overlap=bool(seg.get("is_overlap")),
            is_command=bool(seg.get("is_command")),
            is_expunged=bool(seg.get("is_expunged")),
            is_chatter=bool(seg.get("is_chatter")),
            is_confidential=bool(seg.get("is_confidential")),
            is_important=bool(seg.get("is_important")),
            start_sec=seg["start"],
            end_sec=seg["end"],
            text=seg["text"],
            confidence=seg.get("confidence"),
            word_timestamps_json=_dump_words(seg.get("words") or []),
        )
        db.add(row)
        lines.append(_line_entry(row.id, seg))
        items.extend(_line_entry(row.id, part) for part in group)
    db.commit()
    return lines, items


def _dump_words(words: list[dict]) -> str | None:
    if not words:
        return None
    slim = [{"word": w["word"], "start": w["start"], "end": w["end"]} for w in words]
    return json.dumps(slim)


def _generate_minutes(db: Session, meeting: Meeting, tx: MeetingTranscript, persisted: list[dict]) -> None:
    """Non-fatal structured minutes via Gemini; skipped without a key.

    Expunged statements and the command utterances themselves are excluded — the
    whole point of expunging is to keep that content out of the official minutes.
    """
    if not persisted:
        return
    tx.pipeline_stage = "minutes"
    db.commit()
    if not settings.GEMINI_API_KEY:
        log.info("GEMINI_API_KEY not set — skipping minutes for meeting=%s.", meeting.id)
        return
    usable = [
        p for p in persisted
        # Confidential parts are never sent to the AI summary.
        if not p.get("is_command") and not p.get("is_expunged") and not p.get("is_chatter")
        and not p.get("is_confidential")
    ]
    if not usable:
        log.info("All content expunged/command-only for meeting=%s — no minutes.", meeting.id)
        return
    try:
        from pipeline.minutes.gemini_minutes import generate_minutes

        segs = [
            _MinutesSeg(
                text=p["text"],
                speaker_name=p["label_name"],
                important=settings.IMPORTANT_IN_SUMMARY and bool(p.get("is_important")),
            )
            for p in usable
        ]
        draft = generate_minutes(segs, meeting.title)
        tx.minutes_json = json.dumps(dataclasses.asdict(draft))
        db.commit()
    except Exception:
        log.exception("Minutes generation failed for meeting=%s (non-fatal).", meeting.id)
