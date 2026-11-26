"""Targeted, cross-platform regressions for the 2026-11-23 Desktop stabilization patch."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from conversation_grouping import event_datetime, npc_identity, can_join, update_group
from profile_db import load_capture_settings, save_capture_settings
from journal_store import JournalStore


class ConversationGroupingTests(unittest.TestCase):
    @staticmethod
    def ev(seq, time_str, speaker, role="npc", session="session1"):
        return {
            "sequence_in_log": seq,
            "source_kind": "conversation", "role": role,
            "scene_group": "pocestny", "speaker_ru": speaker,
            "session_id": session, "world_datetime": time_str,
        }

    def test_five_and_ten_minute_pause_do_not_split_same_npc(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            store = JournalStore(history_path=base/"history.jsonl", vocab_path=base/"vocab.json", seed_path=base/"missing.jsonl")
            store.events = [
                self.ev(1, "23.11.2026 01:00:00", "NPC (jimbo)"),
                self.ev(2, "23.11.2026 01:07:00", "Генри (Герой)", "protagonist"),
                self.ev(3, "23.11.2026 01:15:00", "NPC (jimbo)"),
            ]
            groups=store.group_conversations()
            self.assertEqual(len(groups),1)
            self.assertEqual(groups[0]["event_sequences"],[1,2,3])

    def test_different_npc_and_session_split_even_in_same_scene_and_time(self):
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            store = JournalStore(history_path=base/"history.jsonl", vocab_path=base/"vocab.json", seed_path=base/"missing.jsonl")
            store.events = [
                self.ev(1, "23.11.2026 01:00:00", "NPC (jimbo)"),
                self.ev(2, "23.11.2026 01:02:00", "NPC (stepan)"),
                self.ev(3, "23.11.2026 01:03:00", "NPC (jimbo)", session="session2"),
            ]
            groups=store.group_conversations()
            self.assertEqual(len(groups),3)
            self.assertEqual([g["event_sequences"] for g in groups], [[1],[2],[3]])

    def test_dialogue_branch_scene_prefix_still_merges(self):
        first = self.ev(1, "23.11.2026 01:00:00", "NPC (jimbo)")
        second = self.ev(2, "23.11.2026 01:04:00", "Генри", "protagonist")
        second["scene_group"]="pocestny_branch2"
        g = {"scene_group":"pocestny", "_last_dt":event_datetime(first)}
        update_group(g,first,event_datetime(first))
        self.assertTrue(can_join(g,second,event_datetime(second)))


class DesktopPreferencesTests(unittest.TestCase):
    def test_conversation_sort_setting_persists(self):
        with tempfile.TemporaryDirectory() as t:
            base=Path(t)
            save_capture_settings({"conv_newest_first":True, "record_ambient":True},base)
            self.assertTrue(load_capture_settings(base)["conv_newest_first"])
            save_capture_settings({"dedup_ambient":False},base)
            cfg=load_capture_settings(base)
            self.assertTrue(cfg["conv_newest_first"])
            self.assertFalse(cfg["dedup_ambient"])
            save_capture_settings({"conv_newest_first":False},base)
            self.assertFalse(load_capture_settings(base)["conv_newest_first"])

    def test_deprecated_dedup_ambient_not_written_by_default(self):
        with tempfile.TemporaryDirectory() as t:
            base=Path(t)
            cfg=load_capture_settings(base)
            self.assertNotIn("dedup_ambient",cfg)
            saved=save_capture_settings({"record_ambient":True},base)
            self.assertNotIn("dedup_ambient",saved)


if __name__=="__main__":
    unittest.main()
