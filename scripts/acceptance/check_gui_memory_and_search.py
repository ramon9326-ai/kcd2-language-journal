"""Verify GUI memory behavior (search, profile switch, open/close release) and 100k search latency."""
from __future__ import annotations

import gc
import json
import os
import sys
import tempfile
import time
import tracemalloc
import weakref
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "desktop"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["KCDLJ_STRICT_TEST_ISOLATION"] = "1"

from PySide6.QtWidgets import QApplication  # noqa: E402
import app as desktop_app  # noqa: E402
from profile_db import JournalDatabase  # noqa: E402


def _seed_events(db: JournalDatabase, profile_id: str, playthrough_id: str, count: int) -> None:
    rows = []
    for i in range(1, count + 1):
        rows.append((
            f"ev_mem_{profile_id}_{i}",
            profile_id,
            playthrough_id,
            "sess_1",
            i,
            f"25.11.2026 12:{(i // 60) % 60:02d}:{i % 60:02d}",
            "День 1",
            f"Localization/dialog/kutnohorsko/npc_{i % 20}/line_{i}",
            f"k_mem_{i}",
            "npc" if i % 3 else "protagonist",
            "conversation",
            "inferred",
            "world",
            f"НПС {i % 20}",
            f"NPC {i % 20}",
            f"NPC {i % 20}",
            f"NPC {i % 20}",
            "",
            json.dumps({"Russian": [f"Тестовая фраза номер {i}"], "English": [f"Test line {i}"]}, ensure_ascii=False),
            "",
            "dialogue",
            f"npc_{i % 20}",
            "high",
            "subtitle_ui",
            f"ds_{i // 500}",
            "",
            "",
            "[]",
        ))
    with db._connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO sessions(session_id, profile_id, playthrough_id, started_at) VALUES(?,?,?,?)",
            ("sess_1", profile_id, playthrough_id, "2026-11-25T12:00:00"),
        )
        conn.executemany(
            """INSERT INTO events(
                event_uid, profile_id, playthrough_id, session_id, sequence_in_profile,
                world_datetime, game_time, voice_path, text_key, role, source_kind,
                grouping_confidence, scene_group, speaker_ru, speaker_en, speaker_cs,
                speaker_pl, speaker_address_ephemeral, translations_json, raw_line,
                interaction_type, speaker_id, speaker_confidence, speaker_origin,
                dialogue_session_id, choice_node_id, linked_event_uid, choice_options_json
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )
        db._bump_history_generation(conn)


def main() -> int:
    qt_app = QApplication.instance() or QApplication([])
    desktop_app.MainWindow._ensure_supervisor_running = lambda self: None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        fake_game = root / "game"
        (fake_game / "Localization").mkdir(parents=True)
        os.environ["KCD2_GAME_DIR"] = str(fake_game)
        os.environ["KCDLJ_DATA_DIR"] = str(root / "data")

        # 1. Open/close MainWindow cycle + search + profile switch memory check (5k events)
        db_path = root / "mem.db"
        db = JournalDatabase(db_path)
        p1 = db.get_active_context()["profile_id"]
        pt1 = db.get_active_context()["playthrough_id"]
        p2 = db.create_profile("AltMem")["profile_id"]
        db.select_profile(p2)
        pt2 = db.get_active_context()["playthrough_id"]
        _seed_events(db, p1, pt1, 2500)
        _seed_events(db, p2, pt2, 500)
        db.select_profile(p1)

        tracemalloc.start()
        refs: list[weakref.ref] = []
        for cycle in range(3):
            win = desktop_app.MainWindow(db_path=db_path, game_dir=fake_game, migrate_legacy=False)
            refs.append(weakref.ref(win))
            for term in ("номер 123", "НПС 5", ""):
                win.global_search_edit.setText(term)
                win._apply_global_search()
            for pid in (p2, p1):
                db.select_profile(pid)
                win.refresh_all(full=False)
            win.close()
            qt_app.processEvents()
            del win
            gc.collect()
            if cycle == 0:
                snap_after_1 = tracemalloc.take_snapshot()
        snap_after_3 = tracemalloc.take_snapshot()
        alive_windows = sum(1 for r in refs if r() is not None)
        mem_cur_mb, mem_peak_mb = [x / (1024 * 1024) for x in tracemalloc.get_traced_memory()]
        diff_kb = sum(d.size_diff for d in snap_after_3.compare_to(snap_after_1, "lineno")) / 1024.0
        tracemalloc.stop()

        # 2. 100k search latency benchmark (index build + cached subsequent search)
        db100_path = root / "bench100k.db"
        db100 = JournalDatabase(db100_path)
        ctx100 = db100.get_active_context()
        _seed_events(db100, ctx100["profile_id"], ctx100["playthrough_id"], 100000)
        win100 = desktop_app.MainWindow(db_path=db100_path, game_dir=fake_game, migrate_legacy=False)

        t0 = time.perf_counter()
        win100.global_search_edit.setText("номер 99999")
        win100._apply_global_search()
        t_first_search = time.perf_counter() - t0

        t1 = time.perf_counter()
        win100.global_search_edit.setText("номер 54321")
        win100._apply_global_search()
        t_cached_search = time.perf_counter() - t1

        win100.close()
        qt_app.processEvents()
        del win100
        gc.collect()

        report = {
            "alive_windows_after_close": alive_windows,
            "traced_current_mb": round(mem_cur_mb, 2),
            "traced_peak_mb": round(mem_peak_mb, 2),
            "cycle3_vs_cycle1_diff_kb": round(diff_kb, 1),
            "search_100k_first_s": round(t_first_search, 3),
            "search_100k_cached_s": round(t_cached_search, 3),
        }
        print(json.dumps(report, indent=2))
        assert alive_windows == 0, report
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
