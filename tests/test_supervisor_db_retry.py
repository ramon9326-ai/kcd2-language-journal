"""Regression tests for SQLite transient error retry and subtitle tailer preservation."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from profile_db import JournalDatabase  # noqa: E402


def test_connect_retries_transient_disk_io_error(tmp_path: Path) -> None:
    db = JournalDatabase(tmp_path / "journal.db")
    real_connect = sqlite3.connect
    calls = {"n": 0}

    def _flaky_connect(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] < 3:
            raise sqlite3.OperationalError("disk I/O error")
        return real_connect(*args, **kwargs)

    with patch("profile_db.sqlite3.connect", side_effect=_flaky_connect):
        ctx = db.get_active_context()
    assert calls["n"] == 3
    assert ctx["profile_id"] == "default"


def test_subtitle_retry_preserves_lines_without_loss_or_duplicates(tmp_path: Path) -> None:
    db = JournalDatabase(tmp_path / "journal.db")
    ctx = db.get_active_context()
    db.append_event(
        {
            "world_datetime": "28.11.2026 19:00:00",
            "voice_path": "Localization/dialog/test/dcol_test_line_1",
            "text_key": "test_line_1",
            "speaker_ru": "NPC #1",
            "translations": {"Russian": ["Привет"], "English": ["Hello"]},
        },
        profile_id=ctx["profile_id"],
        playthrough_id=ctx["playthrough_id"],
    )

    pending = [json.dumps({"speaker": "Корчмарь Крот", "text": "test_line_1", "is_player": False})]
    real_apply = db.apply_subtitle_speaker
    attempts = {"n": 0}

    def _flaky_apply(*args, **kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise sqlite3.OperationalError("disk I/O error")
        return real_apply(*args, **kwargs)

    # First attempt fails: line must stay in pending_sub_lines
    processed_idx = 0
    try:
        with patch.object(db, "apply_subtitle_speaker", side_effect=_flaky_apply):
            for sl in pending:
                obj = json.loads(sl)
                db.apply_subtitle_speaker(obj["speaker"], obj["text"], is_player=obj["is_player"])
                processed_idx += 1
            pending = pending[processed_idx:]
    except sqlite3.Error:
        pending = pending[processed_idx:]

    assert len(pending) == 1

    # Second attempt succeeds: line is applied and queue is drained
    processed_idx = 0
    with patch.object(db, "apply_subtitle_speaker", side_effect=_flaky_apply):
        for sl in pending:
            obj = json.loads(sl)
            upd = db.apply_subtitle_speaker(obj["speaker"], obj["text"], is_player=obj["is_player"])
            assert upd >= 1
            processed_idx += 1
        pending = pending[processed_idx:]

    assert len(pending) == 0
    evs = db.get_events(ctx["profile_id"], ctx["playthrough_id"])
    assert len(evs) == 1
    assert "Корчмарь Крот" in evs[0]["speaker_ru"]
