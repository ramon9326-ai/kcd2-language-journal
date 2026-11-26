"""Reusable load test for 1k / 10k / 100k DBs, full-dataset grouping, and Desktop MainWindow."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "desktop"))

import conversation_grouping  # noqa: E402
import profile_db  # noqa: E402


def seed_db(db: profile_db.JournalDatabase, count: int) -> float:
    ctx = db.get_active_context()
    pid, pt_id, sess_id = ctx["profile_id"], ctx["playthrough_id"], ctx["session_id"]
    t0 = time.perf_counter()
    rows = []
    for i in range(1, count + 1):
        conv = (i - 1) // 20 + 1
        npc = f"NPC_{conv % 50:02d}"
        tr = json.dumps({
            "Russian": [f"Line {i} in conversation {conv} token_{i % 100}"],
            "Czech": [f"Radek {i} v rozhovoru {conv}"],
            "English": [f"Line {i} in conversation {conv}"],
        }, ensure_ascii=False)
        rows.append((
            f"uid_{i}", pid, pt_id, sess_id, i,
            f"25.11.2026 {(i // 3600) % 24:02d}:{(i // 60) % 60:02d}:{i % 60:02d}",
            "12:00", f"voice/line_{i % 100}.ogg", f"key_{i % 5000}",
            "npc" if i % 4 != 0 else "ambient",
            "conversation" if i % 4 != 0 else "ambient",
            "inferred", "world", npc, npc, "", "", f"id_{conv % 50}", tr, "",
        ))
    with db._connect() as conn:
        conn.executemany(
            """INSERT INTO events (
                event_uid, profile_id, playthrough_id, session_id, sequence_in_profile,
                world_datetime, game_time, voice_path, text_key, role,
                source_kind, grouping_confidence, scene_group,
                speaker_ru, speaker_en, speaker_cs, speaker_pl,
                speaker_address_ephemeral, translations_json, raw_line
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )
    return time.perf_counter() - t0


def run_all() -> dict:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["KCDLJ_STRICT_TEST_ISOLATION"] = "1"
    from PySide6.QtWidgets import QApplication
    import app as kcd_app

    qapp = QApplication.instance() or QApplication([])
    results = {}

    for count in (1000, 10000, 100000):
        print(f"Running count={count}...", file=sys.stderr, flush=True)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
            work = Path(td)
            game = work / "game"
            (game / "Localization").mkdir(parents=True)
            data = work / "data"
            data.mkdir()
            os.environ["KCDLJ_DATA_DIR"] = str(data)
            os.environ["KCD2_GAME_DIR"] = str(game)

            db = profile_db.JournalDatabase(data / "journal.db")
            t_seed = seed_db(db, count)

            t1 = time.perf_counter()
            fetched = db.get_events()
            t_fetch = time.perf_counter() - t1

            t2 = time.perf_counter()
            grouped = conversation_grouping.build_conversation_groups(fetched)
            t_group_full = time.perf_counter() - t2

            # Full Desktop MainWindow load, search, live append, and profile switch (including 100k!)
            (data / "steam_launch_state.json").write_text(
                json.dumps({"version": 1, "profiles": {"777": {"configured": True}}}),
                encoding="utf-8",
            )
            t3 = time.perf_counter()
            win = kcd_app.MainWindow(initial_mode="desktop", start_hidden=True)
            qapp.processEvents()
            t_ui_init = time.perf_counter() - t3

            t_ping0 = time.perf_counter()
            qapp.processEvents()
            t_ping = time.perf_counter() - t_ping0

            # Search filter responsiveness
            t_search0 = time.perf_counter()
            win.search_edit.setText("token_42")
            win._apply_filter()
            qapp.processEvents()
            t_search = time.perf_counter() - t_search0
            filtered_cnt = len(win.filtered_events)
            win.search_edit.setText("")
            win._apply_filter()
            qapp.processEvents()

            db.append_event({
                "event_uid": f"live_{count}",
                "text_key": "live_k",
                "speaker_ru": "Henry",
                "translations": {"Russian": ["Live incoming line"]},
            })
            win.refresh_all(full=False)
            qapp.processEvents()

            p2 = db.create_profile("AltProfile")
            t4 = time.perf_counter()
            db.select_profile(p2["profile_id"])
            win.refresh_all(full=True)
            qapp.processEvents()
            t_switch = time.perf_counter() - t4

            win._shutdown()
            win.deleteLater()
            qapp.processEvents()
            if (data / "supervisor.pid").exists():
                spid = (data / "supervisor.pid").read_text().strip()
                (data / f"supervisor.stop.{spid}").touch()
                deadline = time.monotonic() + 10
                while (data / "supervisor.pid").exists() and time.monotonic() < deadline:
                    time.sleep(0.2)

            results[count] = {
                "seed_s": round(t_seed, 3),
                "fetch_s": round(t_fetch, 3),
                "group_full_s": round(t_group_full, 3),
                "groups_count": len(grouped),
                "ui_init_s": round(t_ui_init, 3),
                "ui_ping_ms": round(t_ping * 1000, 2),
                "ui_search_s": round(t_search, 3),
                "ui_search_hits": filtered_cnt,
                "profile_switch_s": round(t_switch, 3),
            }
    return results


if __name__ == "__main__":
    print(json.dumps(run_all(), indent=2))
