#!/usr/bin/env python3
"""Regression tests for P0-B (unified SQLite vocabulary/bridge) and P1-2 (shared_vocab)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
BRIDGE_DIR = ROOT / "experiments" / "05-game-bridge"
for p in (TOOLS_DIR, BRIDGE_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import log_bridge  # noqa: E402
from profile_db import JournalDatabase  # noqa: E402


class P0BUnifiedSqliteVocabTest(unittest.TestCase):
    def test_game_save_remove_export_syncs_with_sqlite_after_migration(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            db = JournalDatabase(troot / "journal.db")
            # Mark legacy migration as already completed
            mig = db.migrate_legacy_storage(troot / "no_hist.jsonl", troot / "no_vocab.json")
            self.assertTrue(mig["ok"])

            ev1 = db.append_event({
                "text_key": "k_czech_1",
                "speaker_ru": "Ян Птачек",
                "translations": {"Russian": ["Привет"], "Czech": ["Nazdar"], "English": ["Hello"]},
            })
            active_rec = troot / "active_records.jsonl"
            active_rec.write_text(
                json.dumps({
                    "sequence_in_log": ev1["sequence_in_profile"],
                    "sequence_in_profile": ev1["sequence_in_profile"],
                    "event_uid": ev1["event_uid"],
                    "profile_id": ev1["profile_id"],
                    "playthrough_id": ev1["playthrough_id"],
                    "text_key": "k_czech_1",
                }) + "\n",
                encoding="utf-8",
            )

            # 1. Save from game bridge -> must appear in SQLite without re-migration
            log_bridge.dispatch_bridge_line(
                "[LJBRIDGE_SAVE_WORD] seq=1 status=learning a=0.25 b=1.10",
                worker=None,
                request_id=0,
                records_path=active_rec,
            )
            cards = db.get_vocabulary()
            self.assertEqual(len(cards), 1)
            self.assertEqual(cards[0]["event_uid"], ev1["event_uid"])
            self.assertEqual(cards[0]["text_key"], "k_czech_1")
            self.assertAlmostEqual(cards[0]["ab_start_s"], 0.25)
            self.assertAlmostEqual(cards[0]["ab_end_s"], 1.10)

            # 2. Update status from game -> updates in place, no duplicate
            log_bridge.dispatch_bridge_line(
                "[LJBRIDGE_SAVE_WORD] seq=1 status=learned a=0.30 b=1.20",
                worker=None,
                request_id=0,
                records_path=active_rec,
            )
            cards = db.get_vocabulary()
            self.assertEqual(len(cards), 1)
            self.assertEqual(cards[0]["status"], "learned")

            # 3. Export from game -> writes SQLite cards to exports dir
            log_bridge.dispatch_bridge_line(
                "[LJBRIDGE_EXPORT_VOCAB]",
                worker=None,
                request_id=0,
                records_path=active_rec,
            )
            exp_json = troot / "exports" / "vocabulary_export.json"
            self.assertTrue(exp_json.is_file())
            exp_data = json.loads(exp_json.read_text(encoding="utf-8"))
            self.assertEqual(exp_data["count"], 1)
            self.assertEqual(exp_data["items"][0]["event_uid"], ev1["event_uid"])

            # 4. Switch to Profile B -> isolated from Profile A
            prof_b = db.create_profile("Isolated B", shared_vocab=False, select=True)
            self.assertEqual(db.get_vocabulary(prof_b["profile_id"]), [])

            # 5. Switch back to default and remove from game -> deleted in SQLite
            db.select_profile("default")
            log_bridge.dispatch_bridge_line(
                "[LJBRIDGE_SAVE_WORD] seq=1 status=remove a=0.0 b=0.0",
                worker=None,
                request_id=0,
                records_path=active_rec,
            )
            self.assertEqual(db.get_vocabulary("default"), [])

    def test_shared_vocab_visible_across_shared_profiles(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = JournalDatabase(Path(td) / "journal.db")
            p1 = db.create_profile("Shared 1", shared_vocab=True, select=True)
            res = db.save_vocabulary_card(selected_text="pozdrav", source_lang="cs")
            self.assertEqual(res["profile_id"], "__shared__")

            # Visible in Shared 1
            self.assertEqual([c["selected_text"] for c in db.get_vocabulary()], ["pozdrav"])

            # Visible in Shared 2 (also shared_vocab=True)
            p2 = db.create_profile("Shared 2", shared_vocab=True, select=True)
            self.assertEqual([c["selected_text"] for c in db.get_vocabulary()], ["pozdrav"])
            self.assertEqual([c["selected_text"] for c in db.get_vocabulary(p2["profile_id"])], ["pozdrav"])

            # NOT visible in Private profile (shared_vocab=False)
            p3 = db.create_profile("Private 3", shared_vocab=False, select=True)
            self.assertEqual(db.get_vocabulary(p3["profile_id"]), [])


if __name__ == "__main__":
    unittest.main()
