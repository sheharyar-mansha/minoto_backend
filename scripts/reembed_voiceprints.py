"""Re-compute every contact's voiceprint with the configured embedding model.

Needed after changing PYANNOTE_EMBEDDING_MODEL: voiceprints from different models
are not comparable, and the pipeline ignores stored ones of the wrong size. The
voiceprint is rebuilt from the contact's stored voice sample (no re-recording),
so contacts whose sample file is missing are listed and must re-record.

Fully offline (uses the local model cache). Before writing, all current
voiceprints are saved to a JSON backup so the change can be undone with
``--restore <file>``.

Run from the backend folder:

    .venv/bin/python -m scripts.reembed_voiceprints --dry-run
    .venv/bin/python -m scripts.reembed_voiceprints
    .venv/bin/python -m scripts.reembed_voiceprints --restore uploads/voiceprint_backup_<ts>.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime

os.environ.setdefault("HF_HUB_OFFLINE", "1")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config.settings import UPLOAD_DIR, settings  # noqa: E402
from db.session import SessionLocal  # noqa: E402
from models.contact import Contact  # noqa: E402


def _restore(path: str) -> None:
    backup = json.loads(open(path).read())
    db = SessionLocal()
    try:
        for c in db.query(Contact).all():
            if c.id in backup["voiceprints"]:
                c.voice_embedding_json = backup["voiceprints"][c.id]
        db.commit()
        print(f"Restored {len(backup['voiceprints'])} voiceprint(s) from {path} "
              f"(model was {backup['model']}). Set PYANNOTE_EMBEDDING_MODEL back to match.")
    finally:
        db.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="compute and report, write nothing")
    ap.add_argument("--restore", help="restore voiceprints from a backup file")
    args = ap.parse_args()
    if args.restore:
        _restore(args.restore)
        return

    from pipeline.audio_io import load_mono_wav
    from pipeline.speaker.backends import EMBEDDING_DIM, get_embedding_backend, serialize_embedding

    print(f"Model: {settings.PYANNOTE_EMBEDDING_MODEL} ({EMBEDDING_DIM}-dim)")
    backend = get_embedding_backend()
    db = SessionLocal()
    try:
        contacts = db.query(Contact).order_by(Contact.name.asc()).all()
        backup = {
            "model": "previous",
            "voiceprints": {c.id: c.voice_embedding_json for c in contacts if c.voice_embedding_json},
        }
        updated, missing = 0, []
        for c in contacts:
            if not c.has_voice_sample:
                continue
            path = UPLOAD_DIR / c.voice_file_path if c.voice_file_path else None
            if path is None or not path.is_file():
                missing.append(c.name)
                continue
            audio, sr = load_mono_wav(path)
            vec = backend.embed_waveform(audio, sr) if audio.size >= sr // 2 else None
            if vec is None or vec.shape[0] != EMBEDDING_DIM:
                missing.append(f"{c.name} (could not embed)")
                continue
            if not args.dry_run:
                c.voice_embedding_json = serialize_embedding(vec)
            updated += 1
            print(f"  {'would update' if args.dry_run else 'updated'}: {c.name}")

        if not args.dry_run and updated:
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            bpath = UPLOAD_DIR / f"voiceprint_backup_{ts}.json"
            bpath.write_text(json.dumps(backup))
            db.commit()
            print(f"Backup of previous voiceprints: {bpath}")
        print(f"{updated} voiceprint(s) {'would be ' if args.dry_run else ''}re-embedded.")
        if missing:
            print("Need to re-record (voice sample missing):", ", ".join(missing))
    finally:
        db.close()


if __name__ == "__main__":
    main()
