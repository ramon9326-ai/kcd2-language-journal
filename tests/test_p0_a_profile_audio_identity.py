#!/usr/bin/env python3
"""Regression tests for P0-A: profile/playthrough audio identity & cache isolation."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
PROBE_DIR = ROOT / "experiments" / "04-player-controls"
BRIDGE_DIR = ROOT / "experiments" / "05-game-bridge"
for p in (TOOLS_DIR, PROBE_DIR, BRIDGE_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import audio_probe  # noqa: E402
from audio_worker import Player  # noqa: E402
import log_bridge  # noqa: E402
from profile_db import JournalDatabase  # noqa: E402


def _make_ogg_bytes(freq_hz: float, duration_s: float = 0.25, sr: int = 24000) -> bytes:
    t = np.linspace(0.0, duration_s, int(sr * duration_s), endpoint=False, dtype=np.float32)
    samples = 0.2 * np.sin(2.0 * np.pi * freq_hz * t)
    buf = io.BytesIO()
    sf.write(buf, samples, sr, format="OGG", subtype="VORBIS")
    return buf.getvalue()


class FakeWorker:
    """In-process wrapper around Player mimicking subprocess stdin/stdout for log_bridge."""

    def __init__(self) -> None:
        self.player = Player.__new__(Player)
        self.player.handle = None
        self.player.header = None
        self.player.prepared = False
        self.player.buffer = None
        self.player.pcm = None
        self.player.raw_pcm = None
        self.player.speed = 1.0
        self.player.rate = self.player.channels = self.player.total = self.player.cursor = 0
        self.player.state = "empty"
        self.player.meta = None
        self.player.clip_cache = {}
        self.player.max_cached_clips = 24
        self.player.max_cache_bytes = 128 * 1024 * 1024
        self.player.clip_cache_bytes = 0
        self.player.ab_start_s = 0.0
        self.player.ab_end_s = 0.0
        self.player.ab_loop = False
        self.player.close_device = lambda: None
        self.player.open_and_play = lambda paused=False: setattr(self.player, "state", "playing")
        self.player.position = lambda: 0

        self._last_reply = None

        class _Stdin:
            def __init__(self, outer):
                self._outer = outer

            def write(self, data: str) -> None:
                req = json.loads(data)
                try:
                    res = self._outer.player.command(req)
                    self._outer._last_reply = json.dumps({"ok": True, **res}, ensure_ascii=False) + "\n"
                except Exception as exc:
                    self._outer._last_reply = json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False) + "\n"

            def flush(self) -> None:
                pass

        class _Stdout:
            def __init__(self, outer):
                self._outer = outer

            def readline(self) -> str:
                return self._outer._last_reply or ""

        self.stdin = _Stdin(self)
        self.stdout = _Stdout(self)


class P0AProfileAudioIdentityTest(unittest.TestCase):
    def test_two_profiles_same_sequence_play_distinct_voices_and_no_cache_or_legacy_leak(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            loc_dir = troot / "Game" / "Localization"
            loc_dir.mkdir(parents=True)

            ogg_a = _make_ogg_bytes(330.0)
            ogg_b = _make_ogg_bytes(880.0)
            with zipfile.ZipFile(loc_dir / "czech-part0.pak", "w") as zf:
                zf.writestr("dialog/a.ogg", ogg_a)
                zf.writestr("dialog/b.ogg", ogg_b)
            with zipfile.ZipFile(loc_dir / "IPL_czech.pak", "w") as zf:
                zf.writestr("dummy.txt", b"ok")

            # Legacy global journal_history.jsonl has seq=1 -> KEY_A_OLD / dialog/a.ogg
            legacy_hist = troot / "journal_history.jsonl"
            legacy_hist.write_text(
                json.dumps({
                    "sequence_in_log": 1,
                    "text_key": "KEY_A_OLD",
                    "voice_path": "Localization/dialog/a.ogg",
                    "translations": {"Czech": ["Stará věta A"]},
                }) + "\n",
                encoding="utf-8",
            )

            db = JournalDatabase(troot / "journal.db")
            ev_a = db.append_event(
                {
                    "text_key": "KEY_A_OLD",
                    "voice_path": "Localization/dialog/a.ogg",
                    "translations": {"Czech": ["Stará věta A"]},
                },
                profile_id="default",
                playthrough_id="pt_default_1",
            )
            prof_b = db.create_profile("Czech Run B", select=True)
            ev_b = db.append_event(
                {
                    "text_key": "KEY_B_NEW",
                    "voice_path": "Localization/dialog/b.ogg",
                    "translations": {"Czech": ["Nová věta B"]},
                },
                profile_id=prof_b["profile_id"],
                playthrough_id=prof_b["playthrough_id"],
            )
            self.assertEqual(ev_a["sequence_in_profile"], 1)
            self.assertEqual(ev_b["sequence_in_profile"], 1)
            self.assertNotEqual(ev_a["event_uid"], ev_b["event_uid"])

            active_records = troot / "active_records.jsonl"

            def _write_active(pid: str, ptid: str) -> None:
                rows = []
                for ev in db.get_events(pid, ptid):
                    rows.append(json.dumps({
                        "sequence_in_log": ev["sequence_in_profile"],
                        "sequence_in_profile": ev["sequence_in_profile"],
                        "event_uid": ev["event_uid"],
                        "profile_id": ev["profile_id"],
                        "playthrough_id": ev["playthrough_id"],
                        "voice_path": ev["voice_path"],
                        "text_key": ev["text_key"],
                        "translations": ev["translations"],
                        "voice_candidates": {},
                    }, ensure_ascii=False))
                active_records.write_text("\n".join(rows) + "\n", encoding="utf-8")

            worker = FakeWorker()
            with patch.object(audio_probe, "GAME_LOC", loc_dir), \
                 patch.object(audio_probe, "CACHE", troot / "unused_cache"):
                # 1. Play seq=1 in Profile A -> must load dialog/a.ogg & KEY_A_OLD
                _write_active("default", "pt_default_1")
                req_id = log_bridge.dispatch_bridge_line(
                    "[LJBRIDGE_PLAY] seq=1 lang=czech",
                    worker,
                    0,
                    records_path=active_records,
                )
                self.assertEqual(req_id, 1)
                self.assertEqual(worker.player.meta["text_key"], "KEY_A_OLD")
                self.assertEqual(worker.player.meta["entry"], "dialog/a.ogg")
                self.assertEqual(worker.player.meta["event_uid"], ev_a["event_uid"])

                # 2. Switch to Profile B (also seq=1!) -> must NOT hit Profile A cache or legacy JSONL
                _write_active(prof_b["profile_id"], prof_b["playthrough_id"])
                req_id = log_bridge.dispatch_bridge_line(
                    "[LJBRIDGE_PLAY] seq=1 lang=czech",
                    worker,
                    req_id,
                    records_path=active_records,
                )
                self.assertEqual(req_id, 2)
                self.assertEqual(worker.player.meta["text_key"], "KEY_B_NEW")
                self.assertEqual(worker.player.meta["entry"], "dialog/b.ogg")
                self.assertEqual(worker.player.meta["event_uid"], ev_b["event_uid"])

                # 3. Missing sequence in active_records must fail loudly, NEVER fall back to legacy JSONL
                with self.assertRaises(ValueError):
                    audio_probe.read_entry(active_records, 999, "czech")

                # 4. Mismatched event_uid vs sequence must fail loudly
                with self.assertRaisesRegex(ValueError, "Event identity mismatch"):
                    audio_probe.read_entry(active_records, 2, "czech", event_uid=ev_b["event_uid"])


if __name__ == "__main__":
    unittest.main()
