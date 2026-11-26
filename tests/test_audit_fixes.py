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

    def test_p0_kcdlj_preserves_choice_options_across_new_merge_replace(self) -> None:
        """Audit P0-1: .kcdlj export/import must preserve choice_options across new, merge, and replace."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            db_src = JournalDatabase(base / "src.db")
            opts = [
                {
                    "index": 0,
                    "text_key": "k_opt_1",
                    "selected": True,
                    "translations": {"Russian": ["Вариант 1"], "Czech": ["Možnost 1"], "English": ["Option 1"]},
                },
                {
                    "index": 1,
                    "text_key": "k_opt_2",
                    "selected": False,
                    "translations": {"Russian": ["Вариант 2"], "Czech": ["Možnost 2"], "English": ["Option 2"]},
                },
            ]
            ch = db_src.append_event({
                "event_uid": "ch_p0_1",
                "world_datetime": "23.11.2026 15:00:00",
                "source_kind": "player_choice",
                "interaction_type": "player_choice",
                "role": "protagonist",
                "speaker_ru": "Генри (Выбор)",
                "text_key": "k_opt_1",
                "translations": {"Russian": ["Вариант 1"], "Czech": ["Možnost 1"], "English": ["Option 1"]},
                "choice_options": opts,
            })
            db_src.append_event({
                "event_uid": "npc_p0_1",
                "world_datetime": "23.11.2026 15:00:02",
                "source_kind": "conversation",
                "role": "npc",
                "speaker_ru": "NPC (Кузнец)",
                "text_key": "k_npc_1",
                "translations": {"Russian": ["Хорошо."]},
            })
            self.assertEqual(db_src.link_pending_choice_to_event("npc_p0_1"), 1)

            kcdlj = base / "choices.kcdlj"
            db_src.export_profile_kcdlj("default", kcdlj)

            for mode in ("new", "merge", "replace"):
                db_dst = JournalDatabase(base / f"dst_{mode}.db")
                if mode in ("merge", "replace"):
                    db_dst.append_event({"event_uid": "pre_ev", "text_key": "pre_k"})
                res = db_dst.import_profile_kcdlj(
                    kcdlj,
                    mode=mode,
                    target_profile_id=None if mode == "new" else "default",
                )
                self.assertTrue(res["ok"], f"mode={mode} failed: {res}")
                pid = res["profile_id"]
                evs = db_dst.get_events(profile_id=pid)
                ch_evs = [e for e in evs if e.get("interaction_type") == "player_choice"]
                self.assertEqual(len(ch_evs), 1, f"mode={mode} choice count")
                self.assertEqual(ch_evs[0]["choice_options"], opts, f"mode={mode} choice_options lost")
                self.assertEqual(ch_evs[0]["choice_node_id"], ch["choice_node_id"])
                npc_evs = [e for e in evs if e.get("text_key") == "k_npc_1"]
                self.assertEqual(len(npc_evs), 1)
                self.assertEqual(ch_evs[0]["linked_event_uid"], npc_evs[0]["event_uid"])

    def test_p0_append_event_keeps_captured_session_on_profile_switch(self) -> None:
        """Audit P0-2: switching active profile/session must not attach foreign session_id to captured profile."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            db = JournalDatabase(base / "journal.db")
            ctx_a = db.get_active_context()
            pid_a = ctx_a["profile_id"]
            pt_a = ctx_a["playthrough_id"]
            sess_a = ctx_a["session_id"]

            prof_b = db.create_profile("Profile B", select=True)
            ctx_b = db.get_active_context()
            self.assertNotEqual(ctx_b["session_id"], sess_a)

            # 1. Explicit session_id from captured ctx_a must bind to sess_a even though B is active
            res1 = db.append_event(
                {"event_uid": "ev_a1", "text_key": "k_a1"},
                profile_id=pid_a,
                playthrough_id=pt_a,
                session_id=sess_a,
            )
            self.assertEqual(res1["session_id"], sess_a)

            # 2. Even without explicit session_id, targeting profile A must resolve A's session, NEVER B's
            res2 = db.append_event(
                {"event_uid": "ev_a2", "text_key": "k_a2"},
                profile_id=pid_a,
                playthrough_id=pt_a,
            )
            self.assertEqual(res2["session_id"], sess_a)
            evs_a = db.get_events(pid_a, pt_a)
            self.assertTrue(all(e["session_id"] == sess_a for e in evs_a))

            # 3. Mismatched session_id (B's session with A's profile) must raise IntegrityError
            with self.assertRaises(sqlite3.IntegrityError):
                db.append_event(
                    {"event_uid": "ev_bad", "text_key": "k_bad"},
                    profile_id=pid_a,
                    playthrough_id=pt_a,
                    session_id=ctx_b["session_id"],
                )

    def test_p1_supervisor_batch_retry_on_sqlite_error_no_loss_no_dups(self) -> None:
        """Audit P0/P1 #3 & #4: transient SQLite error on N-th event retries in-process & across restart without loss/dups."""
        from journal_supervisor import _deterministic_event_uid, flush_event_batch

        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            db = JournalDatabase(base / "journal.db")
            ctx_a = db.get_active_context()

            # Build 5 SpeakLog events with deterministic UIDs (simulating tailer batch)
            batch = []
            for i in range(5):
                raw = f"[2026-11-23 16:00:0{i}.000] [INFO   ] :: SpeakLog: Localization/dialog/q/k{i} key 'k{i}' volume '100' (speaker 0x1111)"
                batch.append({
                    "event_uid": _deterministic_event_uid("ev", ctx_a["profile_id"], ctx_a["playthrough_id"], raw),
                    "world_datetime": f"23.11.2026 16:00:0{i}",
                    "text_key": f"k{i}",
                    "raw": raw,
                })

            # Simulate transient OperationalError on 2nd event
            orig_append = db.append_event
            calls = {"n": 0}

            def flaky_append(ev, **kwargs):
                calls["n"] += 1
                if calls["n"] == 2:
                    raise sqlite3.OperationalError("database is locked")
                return orig_append(ev, **kwargs)

            db.append_event = flaky_append
            done1, rem1 = flush_event_batch(db, batch, ctx_a, link_choices=False, label="sfw")
            self.assertEqual(len(done1), 1)
            self.assertEqual(len(rem1), 4)
            self.assertEqual(rem1[0]["text_key"], "k1")

            # Switch active profile to B before retry — remaining 4 must STILL go to ctx_a!
            db.create_profile("Profile B", select=True)
            db.append_event = orig_append
            done2, rem2 = flush_event_batch(db, rem1, ctx_a, link_choices=False, label="sfw")
            self.assertEqual(len(done2), 4)
            self.assertEqual(rem2, [])

            # Simulate process restart re-reading all 5 lines from un-advanced checkpoint -> zero duplicates
            done_restart, rem_restart = flush_event_batch(db, batch, ctx_a, link_choices=False, label="sfw")
            self.assertEqual(len(done_restart), 5)
            self.assertEqual(rem_restart, [])

            evs_a = db.get_events(ctx_a["profile_id"], ctx_a["playthrough_id"])
            self.assertEqual([e["text_key"] for e in evs_a], ["k0", "k1", "k2", "k3", "k4"])
            self.assertTrue(all(e["session_id"] == ctx_a["session_id"] for e in evs_a))

            # Same check for choice batch: transient error on 2nd of 3 choices
            choices = [
                {"event_uid": _deterministic_event_uid("ch", ctx_a["profile_id"], ctx_a["playthrough_id"], f"c{i}"), "text_key": f"ck{i}", "interaction_type": "player_choice", "source_kind": "player_choice", "role": "protagonist", "raw": f"c{i}"}
                for i in range(3)
            ]
            ch_calls = {"n": 0}

            def flaky_choice_append(ev, **kwargs):
                ch_calls["n"] += 1
                if ch_calls["n"] == 2:
                    raise sqlite3.OperationalError("database is locked")
                return orig_append(ev, **kwargs)

            db.append_event = flaky_choice_append
            cdone1, crem1 = flush_event_batch(db, choices, ctx_a, link_choices=False, label="choice")
            self.assertEqual(len(cdone1), 1)
            self.assertEqual(len(crem1), 2)
            db.append_event = orig_append
            cdone2, crem2 = flush_event_batch(db, crem1, ctx_a, link_choices=False, label="choice")
            self.assertEqual(len(cdone2), 2)
            self.assertEqual(crem2, [])
            ch_evs = [e for e in db.get_events(ctx_a["profile_id"], ctx_a["playthrough_id"]) if e.get("interaction_type") == "player_choice"]
            self.assertEqual([e["text_key"] for e in ch_evs], ["ck0", "ck1", "ck2"])

    def test_p1_choice_lang_autodetect_and_linking_scope(self) -> None:
        """Audit P1 #6 & #7: resolve_choice_options auto-detects CS/PL/EN; linking respects session, time gap, and cancelled."""
        import zipfile as _zf

        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            loc = base / "Localization"
            loc.mkdir(parents=True, exist_ok=True)
            for lang, txt in (
                ("Czech", "Kde je tady kovárna?"),
                ("Polish", "Gdzie jest kuźnia?"),
                ("English", "Where is the smithy?"),
                ("Russian", "Где здесь кузница?"),
            ):
                with _zf.ZipFile(loc / f"{lang}_xml.pak", "w") as zf:
                    zf.writestr("text_ui_dialog.xml", f"<Table><Row><Cell>dlg_k1</Cell><Cell>{txt}</Cell></Row></Table>")

            store = JournalStore(history_path=base / "h.jsonl", vocab_path=base / "v.json", game_dir=base)
            # Auto-detect Czech & Polish without game_lang_xml="Russian"
            tk_cs, tr_cs, _ = store.resolve_choice_options(["Kde je tady kovárna?"], 0, loc_dir=loc, game_lang_xml=None)
            self.assertEqual(tk_cs, "dlg_k1")
            self.assertEqual(tr_cs["Russian"], ["Где здесь кузница?"])
            tk_pl, tr_pl, _ = store.resolve_choice_options(["Gdzie jest kuźnia?"], 0, loc_dir=loc, game_lang_xml=None)
            self.assertEqual(tk_pl, "dlg_k1")
            self.assertEqual(tr_pl["English"], ["Where is the smithy?"])

            # Linking scope checks
            db = JournalDatabase(base / "journal.db")
            ctx1 = db.get_active_context()
            # Cancelled choice must NOT link
            db.append_event({
                "event_uid": "ch_cancel",
                "world_datetime": "23.11.2026 17:00:00",
                "interaction_type": "player_choice",
                "source_kind": "player_choice",
                "grouping_confidence": "cancelled",
                "text_key": "dlg_k1",
            })
            db.append_event({
                "event_uid": "npc_1",
                "world_datetime": "23.11.2026 17:00:02",
                "source_kind": "conversation",
                "text_key": "npc_k1",
            })
            self.assertEqual(db.link_pending_choice_to_event("npc_1"), 0)

            # Stale choice (>120s ago) must NOT link
            db.append_event({
                "event_uid": "ch_old",
                "world_datetime": "23.11.2026 17:05:00",
                "interaction_type": "player_choice",
                "source_kind": "player_choice",
                "grouping_confidence": "uncertain",
                "text_key": "dlg_k1",
            })
            db.append_event({
                "event_uid": "npc_late",
                "world_datetime": "23.11.2026 17:10:00",
                "source_kind": "conversation",
                "text_key": "npc_k2",
            })
            self.assertEqual(db.link_pending_choice_to_event("npc_late"), 0)

            # Different session must NOT link
            ctx2 = db.select_profile(ctx1["profile_id"], ctx1["playthrough_id"])
            db.append_event({
                "event_uid": "npc_sess2",
                "world_datetime": "23.11.2026 17:05:05",
                "source_kind": "conversation",
                "text_key": "npc_k3",
            }, profile_id=ctx2["profile_id"], playthrough_id=ctx2["playthrough_id"], session_id=ctx2["session_id"])
            self.assertEqual(db.link_pending_choice_to_event("npc_sess2"), 0)

    def test_safe_atomic_write_text_survives_permission_error(self) -> None:
        """Supervisor must not crash if os.replace raises PermissionError on active_records.jsonl."""
        from unittest.mock import patch
        from journal_supervisor import _safe_atomic_write_text

        with tempfile.TemporaryDirectory() as t:
            target = Path(t) / "active_records.jsonl"
            target.write_text("old\n", encoding="utf-8")
            with patch("os.replace", side_effect=PermissionError("locked")):
                ok = _safe_atomic_write_text(target, "new\n", retries=2)
            self.assertFalse(ok)
            self.assertEqual(target.read_text(encoding="utf-8"), "old\n")
            self.assertEqual(list(Path(t).glob("*.tmp")), [])

    def test_uncertain_choice_displays_uncertain_marker_in_desktop(self) -> None:
        """Unconfirmed player_choice (grouping_confidence='uncertain') must not claim 'Выбранный ответ'."""
        from desktop.app import MainWindow
        from PySide6.QtWidgets import QApplication

        QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            db = JournalDatabase(base / "journal.db")
            db.append_event({
                "event_uid": "ch_unc",
                "world_datetime": "23.11.2026 19:33:15",
                "source_kind": "player_choice",
                "interaction_type": "player_choice",
                "grouping_confidence": "uncertain",
                "role": "protagonist",
                "speaker_ru": "Генри (Выбор)",
                "text_key": "ui_end_topic",
                "translations": {"Russian": ["Закончить разговор"]},
            })
            win = MainWindow(db_path=base / "journal.db", game_dir=None, migrate_legacy=False)
            try:
                win.tabs.setCurrentWidget(win.tab_convs)
                line_item = win.conv_lines.item(0)
                line_txt = line_item.text()
                self.assertIn("Генри (Выбор)", line_txt)
                self.assertIn("неподтверждённый", line_item.toolTip())
                self.assertNotIn("Выбранный ответ", line_txt)
                top = win.choices_tree.topLevelItem(0)
                self.assertIn("[В1 ?]", top.child(0).text(0))
            finally:
                win.close()


if __name__ == "__main__":
    unittest.main()
