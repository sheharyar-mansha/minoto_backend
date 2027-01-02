from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_NAME: str = "Minoto API"
    DEBUG: bool = False
    API_V1_PREFIX: str = "/api/v1"

    CORS_ORIGINS: str = "http://localhost:3000,http://localhost:5173"

    DATABASE_URL: str = "sqlite:///./minoto.db"  # dev default; prod uses PostgreSQL in .env

    SECRET_KEY: str = "minoto-localhost-dev-jwt-secret-do-not-use-in-prod"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60 * 24 * 7

    UPLOAD_ROOT: str = "uploads"
    MAX_VOICE_UPLOAD_MB: int = 25

    # --- Pipeline (single-device) ---
    PIPELINE_VERSION: str = "v3.0.0"

    # Compute target. One knob picks the device for every model; the per-engine
    # resolver (pipeline/device.py) adapts it because the engines differ:
    #   - faster-whisper (CTranslate2) supports only cpu/cuda (NO Metal) -> on a
    #     Mac, ASR runs on cpu/int8 even when COMPUTE_DEVICE=mps.
    #   - pyannote (PyTorch) supports cpu/mps/cuda.
    # "auto" => cuda if available, else mps if available, else cpu.
    COMPUTE_DEVICE: str = "auto"  # auto | cpu | mps | cuda
    TRANSCRIBE_MODEL_SIZE: str = "small"  # small (Mac dev) | medium | large-v3 | distil-large-v3 (GPU)
    TRANSCRIBE_COMPUTE_TYPE: str = "int8"  # CPU int8; CUDA float16 (resolved in device.py)
    TRANSCRIBE_LANGUAGE: str = "en"  # "" / "auto" to auto-detect
    TRANSCRIBE_BEAM_SIZE: int = 5

    # Audio pre-processing (applied once, right after decode, before diarization
    # and ASR). Loudness normalization brings quiet recordings up to a consistent
    # level WITHOUT clipping (a peak guard caps the gain), which mainly helps
    # under-recorded meetings and the level-sensitive diarization/embedding steps.
    # Normalization is applied only to the ASR copy (diarization/matching use raw
    # audio), so it can't disturb speaker separation. The gain cap is deliberately
    # gentle so a quiet, roomy clip isn't over-amplified into its own noise floor.
    AUDIO_NORMALIZE: bool = True  # set false to feed the raw decoded audio to the ASR too
    AUDIO_TARGET_RMS: float = 0.1  # ~ -20 dBFS; target loudness to amplify a quiet speaker toward
    AUDIO_MAX_GAIN: float = 3.0  # cap amplification (~ +9.5 dB) so near-silence/noise isn't blown up

    # Speaker identification (match diarized clusters to enrolled contacts).
    PYANNOTE_DIARIZATION_MODEL: str = "pyannote/speaker-diarization-3.1"
    # Voiceprint model, used for BOTH enrollment and matching. wespeaker (256-dim)
    # is the model diarization-3.1 itself uses, already in the local cache, and
    # separates voices far better than the legacy "pyannote/embedding" (512-dim).
    # Changing it requires re-embedding stored voiceprints:
    #   .venv/bin/python scripts/reembed_voiceprints.py
    PYANNOTE_EMBEDDING_MODEL: str = "pyannote/wespeaker-voxceleb-resnet34-LM"
    PYANNOTE_AUTH_TOKEN: str | None = None  # needs the gated diarization models accepted on HF
    SPEAKER_MATCH_MIN_SCORE: float = 0.35  # min cosine to accept a cluster->contact match
    SPEAKER_MATCH_MIN_MARGIN: float = 0.05  # best match must beat 2nd-best by this much
    SPEAKER_MATCH_MIN_SEGMENT_SEC: float = 0.8  # ignore sub-second snippets when embedding
    # Per-statement second opinion (fixes statements inside a cluster that merged
    # two people). Only statements at least this long are re-checked, and one is
    # relabelled only if its best contact beats the cluster's contact by MIN_GAIN.
    SPEAKER_REFINE: bool = True
    SPEAKER_REFINE_MIN_SEC: float = 1.0
    SPEAKER_REFINE_MIN_GAIN: float = 0.1
    # Outsiders: a statement (at least OUTSIDER_MIN_SEC long) that scores below
    # OUTSIDER_MAX_SCORE against its cluster's member AND below MATCH_MIN_SCORE
    # against everyone is someone not enrolled (e.g. a passer-by diarization lumped
    # into a member's cluster) -> shown as "OutSider". 0 disables. Very short
    # replies ("Not yet.") carry too little voice to judge, hence MIN_WORDS.
    # (Was 1.5 s / 4 words: that let short outsider lines such as "Do you want a
    # coffee?" (about 1 s) keep a member's name.)
    SPEAKER_OUTSIDER_MAX_SCORE: float = 0.25
    SPEAKER_OUTSIDER_MIN_SEC: float = 0.8
    SPEAKER_OUTSIDER_MIN_WORDS: int = 2
    # Outsiders who ARE enrolled (a teammate who walks in but isn't in this
    # meeting): compare every statement, and every cluster, with the voiceprints
    # of enrolled people NOT in the meeting. A statement that sounds like one of
    # them (>= OTHER_MIN_SCORE) clearly more than like any participant (by
    # OTHER_MARGIN) is an OutSider. A whole cluster needs CLUSTER_MIN_SCORE.
    # False = only the meeting's own voiceprints are used (the old behaviour).
    SPEAKER_OUTSIDER_CHECK_OTHERS: bool = True
    SPEAKER_OUTSIDER_OTHER_MIN_SCORE: float = 0.35
    SPEAKER_OUTSIDER_OTHER_MARGIN: float = 0.15
    SPEAKER_OUTSIDER_CLUSTER_MIN_SCORE: float = 0.45
    # Also re-check statements that overlap someone else's speech (they used to
    # be skipped, so an outsider talking over a member kept the member's name).
    SPEAKER_REFINE_OVERLAP: bool = True
    # Short replies ("Bye-bye", under REFINE_MIN_SEC) move to another member only
    # on a very clear lead: >= SHORT_MIN_SCORE and SHORT_MIN_GAIN above the
    # cluster's member. False = short replies keep their cluster's name.
    SPEAKER_SHORT_RELABEL: bool = True
    SPEAKER_SHORT_MIN_SEC: float = 0.3
    SPEAKER_SHORT_MIN_SCORE: float = 0.28
    SPEAKER_SHORT_MIN_GAIN: float = 0.3
    # A statement in an unknown (outsider) cluster that matches a member at least
    # this strongly is given back to that member.
    SPEAKER_PULL_MIN_SCORE: float = 0.5
    # Number outsiders by voice: one outsider = one "OutSider N" (1, 2, … in order
    # of appearance), even when diarization split them into several clusters.
    # False = old naming (cluster-based "OutSider N", plain "OutSider" for
    # per-statement outsiders).
    SPEAKER_GROUP_OUTSIDERS: bool = True
    # Diarization speaker-count handling: pyannote estimates how many people spoke,
    # capped at (meeting participants + this) so far-field audio can't explode into
    # many clusters, while leaving room for un-enrolled outsiders. Never an exact
    # count (that merges an outsider into a member). 0 = no ceiling at all.
    DIARIZATION_MAX_EXTRA_SPEAKERS: int = 2
    # Floor the speaker count at the number of participants with a voiceprint.
    # Every participant is enrolled and expected to talk, and on far-field audio
    # pyannote tends to UNDER-count (lumping 2-3 people into one cluster). Any
    # over-split this causes is absorbed by the matcher (same-voice clusters share
    # a name), so the floor is the safer error.
    DIARIZATION_MIN_SPEAKERS_FROM_PARTICIPANTS: bool = True
    # Tag tea/coffee interruptions as side talk (is_chatter): an OutSider's "Would
    # you like tea or coffee?" (and quick answers to it) is kept out of the merged
    # text, the minutes and the stats; the app hides it or shows it highlighted.
    # A real message in the same statement stays meeting talk. See
    # pipeline/refreshments.py. False = nothing is tagged.
    MARK_REFRESHMENT_CHATTER: bool = True
    # Also check members' own lines for tea/coffee offers ("Anyone want tea?"),
    # not only OutSiders'. Stricter for members: the line needs an offer phrase or
    # must be very short. False = only OutSiders' offers are side talk.
    CHATTER_INCLUDE_MEMBERS: bool = True
    # Spoken confidential commands ("off the record" … "back on the record", "mark my
    # last statement as confidential", "that was confidential"). Confidential parts
    # are kept out of the transcript, summary and stats, and shown to the owner only
    # after re-entering their password. False = the words stay in the transcript.
    DETECT_CONFIDENTIAL_COMMANDS: bool = True
    # Spoken "revert the expunge" / "undo the last expunge" / "unexpunge": brings back
    # the statement removed by the most recent expunge command (said twice, the one
    # before that too). False = those words stay in the transcript as normal talk.
    DETECT_EXPUNGE_REVERT: bool = True
    # Anti-spam for "expunge last statement of <name>": each person can strike off
    # at most EXPUNGE_OTHERS_MAX of OTHER people's statements per meeting; further
    # such commands are still hidden but remove nothing. Expunging your own
    # statements ("expunge my last statement") is never limited. False = no limit.
    LIMIT_EXPUNGE_OTHERS: bool = True
    EXPUNGE_OTHERS_MAX: int = Field(default=2, ge=0)
    # Spoken "mark that as important" / "mark my last statement as important" / "mark
    # the last statement of Sara as important" / "mark the next statement as
    # important". The statement is tagged is_important (shown in the transcript and in
    # an "Important points" card, to the owner and members). False = no detection;
    # the words stay in the transcript as normal talk.
    DETECT_IMPORTANT_COMMANDS: bool = True
    # Tell the AI summary which statements were marked important, so it makes sure
    # to cover them. Only affects the summary (the one step that needs internet).
    IMPORTANT_IN_SUMMARY: bool = True
    # Back-to-back statements by the same speaker are stored and shown as ONE line
    # ("Shery: abcd. ef." + "Shery: ghi." -> "Shery: abcd. ef. ghi."). Commands are
    # detected first, statement by statement, so "expunge my last statement" still
    # removes only the last statement: an expunged, command, confidential,
    # side-talk or important statement always stays its own line. False = one
    # line per statement, as before.
    MERGE_SAME_SPEAKER_LINES: bool = True

    # How many voice samples each member can keep (oldest first). Recording a new
    # one adds it until this many are stored; after that the owner picks which
    # old one it replaces. The active one is used to recognise the member.
    VOICE_SAMPLES_MAX: int = Field(default=3, ge=1)

    # The AI summary is written only when the owner presses "Generate summary" in
    # the app (POST /meetings/{id}/summary), so restored expunges and fixed
    # speakers can reach it. True = also write it automatically when a meeting is
    # processed (the old behaviour).
    AUTO_GENERATE_SUMMARY: bool = False
    # One person saying exactly the same statement twice in a row (or the
    # recording repeating it): the second one is left out of the transcript.
    # Compared ignoring case, extra spaces and punctuation; commands are never
    # dropped; another person's identical words stay. False = keep both.
    DROP_REPEATED_LINES: bool = True

    GEMINI_API_KEY: str | None = None
    GEMINI_MODEL: str = "gemini-2.5-flash"


settings = Settings()

UPLOAD_DIR = Path(__file__).resolve().parent.parent / settings.UPLOAD_ROOT
