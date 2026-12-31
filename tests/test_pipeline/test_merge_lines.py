"""Back-to-back statements by one speaker are stored as one line."""

from __future__ import annotations

from types import SimpleNamespace

from pipeline.runner import _persist_resolved, merge_same_speaker_runs


def _seg(speaker, text, start, end, **flags):
    return {
        "speaker_label": speaker, "label_name": speaker, "name_source": "spoken",
        "match_status": "matched", "text": text, "start": start, "end": end,
        "confidence": 0.9, "words": [{"word": text, "start": start, "end": end}], **flags,
    }


class _Capture:
    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)

    def commit(self):
        pass


def test_runs_of_one_speaker_are_grouped():
    segs = [_seg("Shery", "abcd. ef.", 0, 2), _seg("Shery", "ghi. jkl.", 2.5, 4),
            _seg("Kashf", "ok.", 5, 6), _seg("Shery", "mno.", 7, 8)]
    assert [len(g) for g in merge_same_speaker_runs(segs)] == [2, 1, 1]


def test_expunged_and_command_lines_stay_separate():
    segs = [
        _seg("Shery", "abcd. ef.", 0, 2), _seg("Shery", "ghi.", 2.5, 3),
        _seg("Shery", "jkl.", 3.5, 4, is_expunged=True),
        _seg("Shery", "Expunge my last statement.", 4.5, 6, is_command=True),
        _seg("Shery", "pqr.", 7, 8, is_important=True), _seg("Shery", "stu.", 9, 10),
    ]
    assert [len(g) for g in merge_same_speaker_runs(segs)] == [2, 1, 1, 1, 1]


def test_persist_merges_text_and_keeps_per_statement_mapping():
    db = _Capture()
    segs = [_seg("Shery", "abcd. ef.", 0, 2), _seg("Shery", "ghi.", 2.5, 3),
            _seg("Shery", "jkl.", 3.5, 4, is_expunged=True)]
    lines, items = _persist_resolved(db, SimpleNamespace(id="m1"), segs, merge=True)

    assert [r.text for r in db.rows] == ["abcd. ef. ghi.", "jkl."]
    assert (db.rows[0].start_sec, db.rows[0].end_sec) == (0, 3)
    assert db.rows[1].is_expunged and not db.rows[0].is_expunged
    assert [line["text"] for line in lines] == ["abcd. ef. ghi.", "jkl."]
    # One item per statement, each pointing at the row it went into.
    assert [i["text"] for i in items] == ["abcd. ef.", "ghi.", "jkl."]
    assert items[0]["segment_id"] == items[1]["segment_id"] == db.rows[0].id
    assert items[2]["segment_id"] == db.rows[1].id


def test_merge_off_keeps_one_row_per_statement():
    db = _Capture()
    segs = [_seg("Shery", "abcd.", 0, 1), _seg("Shery", "ef.", 1.5, 2)]
    lines, items = _persist_resolved(db, SimpleNamespace(id="m1"), segs, merge=False)
    assert len(db.rows) == len(lines) == len(items) == 2
