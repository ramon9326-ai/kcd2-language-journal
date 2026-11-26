"""Stage 1 profiler: break down search cost across 1k, 10k, and 100k events."""
from __future__ import annotations

import gc
import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "desktop"))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ["KCDLJ_STRICT_TEST_ISOLATION"] = "1"

from PySide6.QtWidgets import QApplication  # noqa: E402
import app as desktop_app  # noqa: E402
from profile_db import JournalDatabase  # noqa: E402


def _seed(db: JournalDatabase, pid: str, ptid: str, count: int) -> None:
    rows = []
    for i in range(1, count + 1):
        rows.append((
            f"ev_prof_{i}", pid, ptid, "sess_1", i,
            f"26.11.2026 12:{(i // 60) % 60:02d}:{i % 60:02d}",
            "День 1",
            f"Localization/dialog/kutnohorsko/npc_{i % 25}/line_{i}",
            f"k_prof_{i}",
            "npc" if i % 3 else "protagonist",
            "conversation", "inferred", "world",
            f"НПС {i % 25}", f"NPC {i % 25}", f"NPC {i % 25}", f"NPC {i % 25}", "",
            json.dumps({"Russian": [f"Фраза номер {i}"], "English": [f"Line {i}"], "Czech": [f"Věta {i}"]}, ensure_ascii=False),
            "", "dialogue", f"npc_{i % 25}", "high", "subtitle_ui", f"ds_{i // 500}", "", "", "[]",
        ))
    with db._connect() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO sessions(session_id, profile_id, playthrough_id, started_at) VALUES(?,?,?,?)",
            ("sess_1", pid, ptid, "2026-11-26T12:00:00"),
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


def profile_size(qt_app: QApplication, count: int) -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        fake_game = root / "game"
        (fake_game / "Localization").mkdir(parents=True)
        os.environ["KCD2_GAME_DIR"] = str(fake_game)
        os.environ["KCDLJ_DATA_DIR"] = str(root / "data")
        db_path = root / f"p_{count}.db"
        db = JournalDatabase(db_path)
        ctx = db.get_active_context()
        _seed(db, ctx["profile_id"], ctx["playthrough_id"], count)

        win = desktop_app.MainWindow(db_path=db_path, game_dir=fake_game, migrate_legacy=False)

        def measure_search(query: str, filter_mode: bool) -> dict:
            win.chk_search_filter.setChecked(filter_mode)
            win.global_search_edit.setText(query)
            t0 = time.perf_counter()
            win._apply_filter()
            t1 = time.perf_counter()
            win._refresh_conversations(preserve_selection=True)
            t2 = time.perf_counter()
            win._refresh_choices_tab()
            win._refresh_vocab()
            win._update_search_matches_badge()
            t3 = time.perf_counter()
            return {
                "apply_filter_ms": round((t1 - t0) * 1000, 1),
                "refresh_conversations_ms": round((t2 - t1) * 1000, 1),
                "choices_vocab_badge_ms": round((t3 - t2) * 1000, 1),
                "total_ms": round((t3 - t0) * 1000, 1),
            }

        res = {
            "count": count,
            "highlight_first": measure_search(f"номер {count - 1}", False),
            "highlight_cached": measure_search(f"номер {count // 2}", False),
            "filter_cached": measure_search(f"номер {count // 3}", True),
        }
        win.close()
        qt_app.processEvents()
        del win
        gc.collect()
        return res


def main() -> int:
    qt_app = QApplication.instance() or QApplication([])
    desktop_app.MainWindow._ensure_supervisor_running = lambda self: None
    out = [profile_size(qt_app, n) for n in (1000, 10000, 100000)]
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
