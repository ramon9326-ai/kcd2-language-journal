"""Regression tests for the 2026-11-23 independent technical audit findings."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from journal_store import JournalStore  # noqa: E402
from journal_supervisor import ResilientLogTailer  # noqa: E402
from profile_db import JournalDatabase  # noqa: E402


class AuditFixesTests(unittest.TestCase):
    def test_kcdlj_rename_merge_and_linked_uid_survive_import(self) -> None:
        """Audit P1 bug reproducer: rename, merge, and linked_event_uid survive .kcdlj export/import."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            db1 = JournalDatabase(base / "src.db")
            ch = db1.append_event({
                "world_datetime": "23.11.2026 12:00:00",
                "source_kind": "player_choice",
                "interaction_type": "player_choice",
                "role": "protagonist",
                "speaker_ru": "Генри (Герой)",
                "text_key": "choice_1",
                "translations": {"Russian": ["Спросить про турнир"]},
            })
            e1 = db1.append_event({
                "world_datetime": "23.11.2026 12:00:02",
                "source_kind": "conversation",
                "role": "npc",
                "scene_group": "q1",
                "speaker_ru": "NPC (jan)",
                "speaker_address_ephemeral": "0x1111",
                "linked_event_uid": ch["event_uid"],
                "text_key": "q1_jan_1",
            })
            e2 = db1.append_event({
                "world_datetime": "23.11.2026 12:05:00",
                "source_kind": "conversation",
                "role": "npc",
                "scene_group": "q2",
                "speaker_ru": "NPC (petr)",
                "speaker_address_ephemeral": "0x2222",
                "text_key": "q2_petr_1",
            })
            groups_before = db1.get_conversation_groups()
            self.assertEqual(len(groups_before), 2)
            g1_id = groups_before[0]["conversation_group_id"]
            g2_id = groups_before[1]["conversation_group_id"]

            db1.add_group_override("merge", g1_id, {"source_group_id": g2_id})
            db1.add_group_override("rename", g1_id, {"title": "Проверочный разговор"})
            groups_merged = db1.get_conversation_groups()
            self.assertEqual(len(groups_merged), 1)
            self.assertEqual(groups_merged[0]["title"], "Проверочный разговор")

            kcdlj = base / "export.kcdlj"
            db1.export_profile_kcdlj("default", kcdlj)

            # Import as new profile
            db2 = JournalDatabase(base / "dst.db")
            res = db2.import_profile_kcdlj(kcdlj, mode="new")
            self.assertTrue(res["ok"])
            new_pid = res["profile_id"]
            pts = db2.list_playthroughs(new_pid)
            groups_after = db2.get_conversation_groups(profile_id=new_pid, playthrough_id=pts[0]["playthrough_id"])
            self.assertEqual(len(groups_after), 1)
            self.assertEqual(groups_after[0]["title"], "Проверочный разговор")

            # Also test merge into existing DB where event_uid collides (remapped via uid_map)
            res_merge = db2.import_profile_kcdlj(kcdlj, mode="merge", target_profile_id="default")
            self.assertTrue(res_merge["ok"])
            groups_merged_imp = db2.get_conversation_groups(profile_id="default")
            self.assertEqual(len(groups_merged_imp), 1)
            self.assertEqual(groups_merged_imp[0]["title"], "Проверочный разговор")
            evs_def = db2.get_events(profile_id="default")
            self.assertTrue(evs_def[1]["linked_event_uid"])
            self.assertEqual(evs_def[1]["linked_event_uid"], evs_def[0]["event_uid"])

    def test_sqlite_commit_failure_does_not_lose_or_reroute_event(self) -> None:
        """Audit P0: deleted target profile quarantines event (never reroutes), and rollback preserves _seen_raw."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            store = JournalStore(history_path=base / "h.jsonl", vocab_path=base / "v.json", seed_path=base / "no.jsonl")
            db = JournalDatabase(base / "j.db")
            line = "[2026-11-23 13:50:00.000] [INFO   ] :: SpeakLog: Localization/dialog/q/a_k1 key 'a_k1' volume '100' (speaker 0x1111)"

            # 1. Stage without persisting history; simulate DB failure and rollback
            added = store.ingest_speaklog_lines([line], persist_history=False)
            self.assertEqual(len(added), 1)
            store.rollback_ingested(added)
            self.assertEqual(len(store.events), 0)
            self.assertFalse((base / "h.jsonl").exists())
            # Line can be re-ingested after transient DB failure
            added_retry = store.ingest_speaklog_lines([line], persist_history=False)
            self.assertEqual(len(added_retry), 1)

            # 2. Missing/deleted target profile -> quarantine instead of rerouting to Default
            try:
                db.append_event(added_retry[0], profile_id="prof_deleted", playthrough_id="pt_deleted")
                self.fail("Expected IntegrityError for nonexistent profile")
            except sqlite3.IntegrityError:
                db.quarantine_event(added_retry[0], "prof_deleted", "pt_deleted", "target_profile_missing")

            self.assertEqual(len(db.get_events("default")), 0)
            q_rows = db.list_quarantine_events()
            self.assertEqual(len(q_rows), 1)
            self.assertEqual(q_rows[0]["intended_profile_id"], "prof_deleted")

    def test_tailer_checkpoint_persists_and_recovers_on_truncation(self) -> None:
        """Audit P1: ResilientLogTailer resumes from checkpoint offset and recovers on truncation."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            log_p = base / "sfw.log"
            cp_p = base / "cp.json"
            log_p.write_text("line1\nline2\n", encoding="utf-8")

            t1 = ResilientLogTailer(log_p, label="sfw", start_at_eof=False, checkpoint_path=cp_p)
            try:
                self.assertEqual(t1.poll_lines(), ["line1", "line2"])
                t1.save_checkpoint()
            finally:
                t1.close()

            # Append line3 while stopped; new tailer should resume from checkpoint and only read line3
            with log_p.open("a", encoding="utf-8") as fh:
                fh.write("line3\n")
            t2 = ResilientLogTailer(log_p, label="sfw", start_at_eof=False, checkpoint_path=cp_p)
            try:
                self.assertEqual(t2.poll_lines(), ["line3"])

                # Truncate log; tailer should recover and read new line4
                log_p.write_text("line4\n", encoding="utf-8")
                self.assertEqual(t2.poll_lines(), [])
                self.assertEqual(t2.poll_lines(), ["line4"])
            finally:
                t2.close()

    def test_conv_follow_modes_persist_and_switch_selection(self) -> None:
        """Desktop 3-mode focus toggle persists and switches between follow_new, lock_current, scroll_top_keep."""
        from desktop.app import MainWindow
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            db = JournalDatabase(base / "journal.db")
            e1 = db.append_event({"world_datetime": "23.11.2026 14:00:00", "source_kind": "conversation", "role": "protagonist", "scene_group": "q1", "speaker_ru": "Генри (Герой)", "text_key": "k1", "translations": {"Russian": ["Первая"]}})
            e2 = db.append_event({"world_datetime": "23.11.2026 14:00:05", "source_kind": "conversation", "role": "npc", "scene_group": "q1", "speaker_ru": "NPC (jan)", "text_key": "k2", "translations": {"Russian": ["Вторая"]}})

            win = MainWindow(db_path=base / "journal.db", game_dir=None, migrate_legacy=False)
            try:
                win.tabs.setCurrentWidget(win.tab_convs)
                # Switch to follow_new -> selects newest line (e2)
                idx_follow = win.cmb_conv_follow.findData("follow_new")
                win.cmb_conv_follow.setCurrentIndex(idx_follow)
                cur_ev = win.conv_lines.currentItem().data(0x0100)  # Qt.ItemDataRole.UserRole
                self.assertEqual(cur_ev["event_uid"], e2["event_uid"])

                # Switch to lock_current, select e1, add e3 -> selection stays on e1
                idx_lock = win.cmb_conv_follow.findData("lock_current")
                win.cmb_conv_follow.setCurrentIndex(idx_lock)
                win.conv_lines.setCurrentRow(0)
                db.append_event({"world_datetime": "23.11.2026 14:00:10", "source_kind": "conversation", "role": "npc", "scene_group": "q1", "speaker_ru": "NPC (jan)", "text_key": "k3", "translations": {"Russian": ["Третья"]}})
                win.refresh_all()
                cur_after = win.conv_lines.currentItem().data(0x0100)
                self.assertEqual(cur_after["event_uid"], e1["event_uid"])
            finally:
                win.close()

            # Persistence check after reopen
            win2 = MainWindow(db_path=base / "journal.db", game_dir=None, migrate_legacy=False)
            try:
                self.assertEqual(win2.cmb_conv_follow.currentData(), "lock_current")
            finally:
                win2.close()


if __name__ == "__main__":
    unittest.main()
