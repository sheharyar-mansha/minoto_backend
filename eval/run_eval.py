"""Demo-grade accuracy check for the transcript pipeline.

Runs the REAL production pipeline (``pipeline.runner._run_pipeline``) on recorded
test meetings whose script is known, then scores:

  * word accuracy  = 1 - WER against the script lines that were actually spoken
  * speaker acc.   = share of aligned words labelled with the right person
  * unknown share  = share of words labelled "Speaker N" (no enrolled match)

Nothing is written to the database: the pipeline gets a fake session whose
add/commit are no-ops, and minutes generation (the only online step) is skipped.
Fully offline: HF_HUB_OFFLINE=1 is forced, so a model missing from the local
cache fails loudly instead of downloading.

Usage (from minoto_backend/):
    .venv/bin/python eval/run_eval.py                       # whole set
    .venv/bin/python eval/run_eval.py --only ce6cc3b8 a636c8e2
    .venv/bin/python eval/run_eval.py --set AUDIO_NORMALIZE=false --label raw
    .venv/bin/python eval/run_eval.py --no-asr-cache        # re-run Whisper too

Transcription results are cached in eval/.cache (keyed by the exact audio fed to
Whisper + model + prompt), so re-runs that only change speaker logic are fast.
"""

from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_OFFLINE", "1")

import argparse
import hashlib
import json
import logging
import pickle
import re
import sys
import time
import warnings
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
EVAL = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)  # settings read .env relative to cwd

warnings.filterwarnings("ignore")

import numpy as np  # noqa: E402
from scipy.optimize import linear_sum_assignment  # noqa: E402

# ----------------------------------------------------------------------------
# Text normalisation + word alignment
# ----------------------------------------------------------------------------

_NUM = {
    "0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five",
    "6": "six", "7": "seven", "8": "eight", "9": "nine", "10": "ten",
    "20": "twenty", "30": "thirty", "50": "fifty", "100": "hundred",
}


def normalize(text: str) -> list[str]:
    t = text.lower()
    t = t.replace("c#", " c sharp ").replace("%", " percent ")
    t = t.replace("’", "'")
    t = re.sub(r"(\d+)", lambda m: f" {_NUM.get(m.group(1), m.group(1))} ", t)
    t = re.sub(r"[-/]", " ", t)
    t = re.sub(r"[^a-z0-9' ]", " ", t)
    t = t.replace("'", "")  # don't -> dont, so "do not" vs "don't" still differs, fine for demo
    words = t.split()
    # common spelling variants whisper produces
    fix = {
        "alright": "all right", "ok": "okay", "colour": "color", "colours": "colors",
        # contractions: "they're" vs "they are" shouldn't count as an error
        "theyre": "they are", "im": "i am", "ill": "i will", "ive": "i have",
        "youre": "you are", "weve": "we have", "dont": "do not", "didnt": "did not",
        "lets": "let us", "thats": "that is", "theres": "there is", "wont": "will not",
        "isnt": "is not", "wasnt": "was not", "cant": "can not", "cannot": "can not",
        "whats": "what is", "itll": "it will", "theyll": "they will",
    }
    out: list[str] = []
    for w in words:
        out.extend(fix.get(w, w).split())
    return out


def align(ref: list[str], hyp: list[str]) -> list[tuple[int | None, int | None]]:
    """Levenshtein alignment -> list of (ref_idx|None, hyp_idx|None) pairs."""
    n, m = len(ref), len(hyp)
    d = np.zeros((n + 1, m + 1), dtype=np.int32)
    d[:, 0] = np.arange(n + 1)
    d[0, :] = np.arange(m + 1)
    for i in range(1, n + 1):
        ri = ref[i - 1]
        row, prev = d[i], d[i - 1]
        for j in range(1, m + 1):
            row[j] = min(prev[j] + 1, row[j - 1] + 1, prev[j - 1] + (ri != hyp[j - 1]))
    pairs = []
    i, j = n, m
    while i > 0 or j > 0:
        if i > 0 and j > 0 and d[i, j] == d[i - 1, j - 1] + (ref[i - 1] != hyp[j - 1]):
            pairs.append((i - 1, j - 1)); i -= 1; j -= 1
        elif i > 0 and d[i, j] == d[i - 1, j] + 1:
            pairs.append((i - 1, None)); i -= 1
        else:
            pairs.append((None, j - 1)); j -= 1
    return pairs[::-1]


def load_script(name: str) -> list[tuple[str, str]]:
    lines = []
    for raw in (EVAL / "references" / name).read_text().splitlines():
        if ":" in raw:
            role, text = raw.split(":", 1)
            lines.append((role.strip(), text.strip()))
    return lines


def score(script: list[tuple[str, str]], hyp_segs: list[dict], roles: dict | None) -> dict:
    """hyp_segs: [{text, contact (name|None), label}] in time order."""
    hyp_w, hyp_who = [], []
    for s in hyp_segs:
        for w in normalize(s["text"]):
            hyp_w.append(w); hyp_who.append(s["contact"])

    # Pass 1: align against the whole script to find which lines were spoken.
    ref_w, ref_line = [], []
    for li, (_role, text) in enumerate(script):
        for w in normalize(text):
            ref_w.append(w); ref_line.append(li)
    pairs = align(ref_w, hyp_w)
    hits = [0] * len(script); size = [0] * len(script)
    for li in ref_line:
        size[li] += 1
    for r, h in pairs:
        if r is not None and h is not None and ref_w[r] == hyp_w[h]:
            hits[ref_line[r]] += 1
    spoken = [li for li in range(len(script)) if size[li] and hits[li] / size[li] >= 0.4]

    # Pass 2: WER + speaker attribution against only the spoken lines.
    ref_w, ref_role = [], []
    for li in spoken:
        for w in normalize(script[li][1]):
            ref_w.append(w); ref_role.append(script[li][0])
    pairs = align(ref_w, hyp_w)
    sub = sum(1 for r, h in pairs if r is not None and h is not None and ref_w[r] != hyp_w[h])
    dele = sum(1 for r, h in pairs if h is None)
    ins = sum(1 for r, h in pairs if r is None)
    # Retakes / crosstalk / ad-libs are real speech that isn't in the script, so
    # extra words (insertions) are reported separately, not counted as errors.
    wer = (sub + dele) / max(1, len(ref_w))

    matched = [(ref_role[r], hyp_who[h]) for r, h in pairs if r is not None and h is not None]
    role_names = sorted({r for r, _ in matched})
    if roles is None:
        # best consistent role -> contact mapping (Speaker N never counts)
        people = sorted({p for _, p in matched if p})
        if people and role_names:
            M = np.zeros((len(role_names), len(people)))
            for r, p in matched:
                if p:
                    M[role_names.index(r), people.index(p)] += 1
            ri, ci = linear_sum_assignment(-M)
            roles = {role_names[a]: people[b] for a, b in zip(ri, ci)}
        else:
            roles = {}
    correct = sum(1 for r, p in matched if p is not None and roles.get(r) == p)
    unknown = sum(1 for _, p in matched if p is None)
    return {
        "spoken_lines": len(spoken),
        "ref_words": len(ref_w),
        "word_acc": max(0.0, 1 - wer),
        "extra_words": ins,
        "speaker_acc": correct / max(1, len(matched)),
        "unknown_share": unknown / max(1, len(matched)),
        "role_map": roles,
    }


# ----------------------------------------------------------------------------
# Pipeline harness
# ----------------------------------------------------------------------------


class _FakeDB:
    """Stands in for the SQLAlchemy session inside the pipeline: captures rows."""

    def __init__(self):
        self.rows = []

    def add(self, obj):
        self.rows.append(obj)

    def commit(self):
        pass

    def execute(self, *a, **k):
        pass


def _install_asr_cache(enabled: bool):
    import pipeline.transcribe as T
    from config.settings import settings

    real = T.transcribe_file
    cache_dir = EVAL / ".cache"
    cache_dir.mkdir(exist_ok=True)

    def cached(audio, initial_prompt=None):
        a = np.ascontiguousarray(np.asarray(audio, dtype=np.float32))
        key = hashlib.sha1(
            a.tobytes()
            + repr((settings.TRANSCRIBE_MODEL_SIZE, settings.TRANSCRIBE_BEAM_SIZE,
                    initial_prompt, T._TEMPERATURE_LADDER,
                    getattr(T, "ASR_CACHE_SALT", ""))).encode()
        ).hexdigest()
        f = cache_dir / f"asr-{key}.pkl"
        if enabled and f.is_file():
            return pickle.loads(f.read_bytes())
        out = real(audio, initial_prompt=initial_prompt)
        f.write_bytes(pickle.dumps(out))
        return out

    T.transcribe_file = cached


def _install_inmemory_voiceprints():
    """Compute contact voiceprints from their stored voice samples with the
    CURRENTLY configured model, instead of reading the DB — so a model switch can
    be measured before any voiceprint is rewritten."""
    from config.settings import UPLOAD_DIR
    from pipeline import runner
    from pipeline.audio_io import load_mono_wav
    from pipeline.speaker.backends import get_embedding_backend, normalize_embedding_vector

    cache: dict[str, object] = {}

    def load(contacts):
        backend = get_embedding_backend()
        out = {}
        for c in contacts:
            if not c.voice_file_path or not (UPLOAD_DIR / c.voice_file_path).is_file():
                print(f"      ! {c.name}: voice sample missing — not identifiable")
                continue
            if c.voice_file_path not in cache:
                audio, sr = load_mono_wav(UPLOAD_DIR / c.voice_file_path)
                cache[c.voice_file_path] = normalize_embedding_vector(backend.embed_waveform(audio, sr))
            out[c.id] = cache[c.voice_file_path]
        return out

    runner._load_contact_vectors = load


def run_meeting(session, meeting_id_prefix: str) -> tuple[list[dict], dict]:
    from sqlalchemy import select

    from models.meeting import Meeting
    from pipeline import runner

    meeting = session.scalars(select(Meeting).where(Meeting.id.like(f"{meeting_id_prefix}%"))).one()
    contacts = {c.id: c.name for c in meeting.contacts}
    db = _FakeDB()
    tx = SimpleNamespace(pipeline_stage=None, merged_text=None, minutes_json=None,
                         status=None, generated_at=None)
    runner._run_pipeline(db, meeting, tx)
    segs = []
    for row in db.rows:
        if getattr(row, "is_command", False):
            continue
        segs.append({
            "start": row.start_sec,
            "text": row.text,
            "label": row.label_name,
            "contact": contacts.get(row.matched_contact_id),
            "score": row.match_score,
        })
    segs.sort(key=lambda s: s["start"])
    return segs, contacts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="meeting id prefixes to run")
    ap.add_argument("--set", nargs="*", default=[], help="settings overrides KEY=VALUE")
    ap.add_argument("--label", default="run", help="name for the results file")
    ap.add_argument("--no-asr-cache", action="store_true")
    ap.add_argument("--reembed", action="store_true",
                    help="build voiceprints from stored voice samples with the configured model (no DB write)")
    ap.add_argument("-v", "--verbose", action="store_true", help="print each transcript")
    args = ap.parse_args()

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if args.verbose:
        logging.getLogger("pipeline").setLevel(logging.INFO)

    from config.settings import settings

    settings.GEMINI_API_KEY = None  # minutes are the only online step: skip
    for kv in args.set:
        k, v = kv.split("=", 1)
        cur = getattr(settings, k)
        if isinstance(cur, bool):
            v = v.lower() in {"1", "true", "yes", "on"}
        elif isinstance(cur, int):
            v = int(v)
        elif isinstance(cur, float):
            v = float(v)
        setattr(settings, k, v)

    _install_asr_cache(not args.no_asr_cache)
    if args.reembed:
        _install_inmemory_voiceprints()

    from db.session import SessionLocal

    cfg = json.loads((EVAL / "meetings.json").read_text())["meetings"]
    if args.only:
        cfg = [m for m in cfg if any(m["id"].startswith(p) for p in args.only)]

    results = []
    with SessionLocal() as session:
        for m in cfg:
            t0 = time.time()
            try:
                segs, _contacts = run_meeting(session, m["id"])
            except Exception as exc:  # keep going; report the failure
                print(f"{m['id']}  {m['title']:<28}  FAILED: {type(exc).__name__}: {exc}")
                continue
            s = score(load_script(m["script"]), segs, m["roles"])
            s.update(id=m["id"], title=m["title"], strict=m["roles"] is not None,
                     labels=sorted({x["label"] for x in segs}), secs=round(time.time() - t0, 1))
            results.append(s)
            print(f"{m['id']}  {m['title']:<28} {'strict' if s['strict'] else 'auto  '}  "
                  f"words {s['word_acc']:6.1%}   speaker {s['speaker_acc']:6.1%}   "
                  f"unknown {s['unknown_share']:5.1%}  extra {s['extra_words']:3d}  lines {s['spoken_lines']:2d}  labels={s['labels']}  ({s['secs']}s)",
                  flush=True)
            if args.verbose:
                for x in segs:
                    print(f"      [{x['start']:6.1f}] {x['label']:<10} {x['text']}")

    if results:
        def avg(k, rs):
            return sum(r[k] for r in rs) / len(rs)
        strict = [r for r in results if r["strict"]]
        print("\nAVERAGE  all({}): words {:.1%}  speaker {:.1%}  unknown {:.1%}".format(
            len(results), avg("word_acc", results), avg("speaker_acc", results), avg("unknown_share", results)))
        if strict:
            print("AVERAGE  strict({}): words {:.1%}  speaker {:.1%}  unknown {:.1%}".format(
                len(strict), avg("word_acc", strict), avg("speaker_acc", strict), avg("unknown_share", strict)))
        out = EVAL / "results"
        out.mkdir(exist_ok=True)
        (out / f"{args.label}.json").write_text(json.dumps(results, indent=2, default=str))


if __name__ == "__main__":
    main()
