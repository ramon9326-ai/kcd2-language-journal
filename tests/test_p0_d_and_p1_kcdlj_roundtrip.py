#!/usr/bin/env python3
"""Regression tests for P0-D (playthrough/generation reset), P1-1 (.kcdlj multi-playthrough round-trip), and P1-6 (safe import)."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from profile_db import JournalDatabase  # noqa: E402


class P0DAndP1KcdljTest(unittest.TestCase):
    def test_p0_d_playthrough_and_clear_bump_history_generation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db = JournalDatabase(Path(td) / "journal.db")
            ctx0 = db.get_active_context()
            gen0 = ctx0["history_generation"]

            # New playthrough in SAME profile bumps generation & changes playthrough_id
            pt2 = db.create_playthrough("default", "Вторая кампания", select=True)
            ctx1 = db.get_active_context()
            self.assertEqual(ctx1["profile_id"], "default")
            self.assertEqual(ctx1["playthrough_id"], pt2["playthrough_id"])
            self.assertGreater(ctx1["history_generation"], gen0)

            # Clear dialogs bumps generation
            db.append_event({"text_key": "line_1"})
            clr = db.clear_profile_dialogs("default", confirm=True)
            self.assertTrue(clr["ok"])
            ctx2 = db.get_active_context()
            self.assertGreater(ctx2["history_generation"], ctx1["history_generation"])

        # Verify Lua script in build_p1_journal.py tracks _lastContextKey & okL ack
        lua_src = (ROOT / "experiments" / "08-core-dialogue-slice" / "build_p1_journal.py").read_text(encoding="utf-8")
        self.assertIn("LJUIProbe._lastContextKey", lua_src)
        self.assertIn("LJ_DL_STATUS.playthrough_id", lua_src)
        self.assertIn("LJ_DL_STATUS.history_generation", lua_src)
        self.assertIn("if okL then\n            LJUIProbe._maxLiveSeq = sq", lua_src)

    def test_p1_1_kcdlj_preserves_three_playthroughs_on_clean_and_same_db(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            db1 = JournalDatabase(troot / "src.db")
            pt1 = db1.get_active_context()["playthrough_id"]
            for i in range(2):
                db1.append_event({"text_key": f"pt1_k{i}", "translations": {"Czech": [f"PT1 {i}"]}}, playthrough_id=pt1)

            pt2 = db1.create_playthrough("default", "Второе прохождение", select=True)["playthrough_id"]
            db1.append_event({"text_key": "pt2_k0", "translations": {"Czech": ["PT2 0"]}}, playthrough_id=pt2)

            pt3 = db1.create_playthrough("default", "Третье прохождение", select=True)["playthrough_id"]
            for i in range(3):
                db1.append_event({"text_key": f"pt3_k{i}", "translations": {"Czech": [f"PT3 {i}"]}}, playthrough_id=pt3)

            evs_pt2 = db1.get_events("default", pt2)
            db1.save_vocabulary_card(
                profile_id="default",
                event_uid=evs_pt2[0]["event_uid"],
                sequence_in_profile=evs_pt2[0]["sequence_in_profile"],
                text_key="pt2_k0",
                selected_text="PT2 0",
            )

            kcdlj_path = troot / "multi_pt.kcdlj"
            db1.export_profile_kcdlj("default", kcdlj_path)

            # Import onto a clean DB
            db_clean = JournalDatabase(troot / "clean.db")
            res_clean = db_clean.import_profile_kcdlj(kcdlj_path, mode="new")
            self.assertTrue(res_clean["ok"])
            self.assertEqual(res_clean["imported_playthroughs"], 3)
            self.assertEqual(res_clean["imported_events"], 6)
            self.assertEqual(res_clean["imported_vocab"], 1)

            pts_clean = db_clean.list_playthroughs(res_clean["profile_id"])
            self.assertEqual([p["name"] for p in pts_clean], ["Основное прохождение", "Второе прохождение", "Третье прохождение"])
            counts = [len(db_clean.get_events(res_clean["profile_id"], p["playthrough_id"])) for p in pts_clean]
            self.assertEqual(counts, [2, 1, 3])

            # Import mode="new" onto the SAME DB (must remap colliding event_uids cleanly)
            res_same = db1.import_profile_kcdlj(kcdlj_path, mode="new")
            self.assertTrue(res_same["ok"])
            self.assertEqual(res_same["imported_events"], 6)
            pts_same = db1.list_playthroughs(res_same["profile_id"])
            self.assertEqual([len(db1.get_events(res_same["profile_id"], p["playthrough_id"])) for p in pts_same], [2, 1, 3])

    def test_p1_6_invalid_kcdlj_does_not_wipe_existing_profile_on_replace(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            db = JournalDatabase(troot / "db.db")
            db.append_event({"text_key": "keep_me"})
            db.save_vocabulary_card(selected_text="uchovat")

            bad_kcdlj = troot / "bad_types.kcdlj"
            ev_bytes = b'{"not": "a list"}'
            voc_bytes = b"[]"
            manifest = {
                "format": "kcdlj-v1",
                "schema_version": 1,
                "profile": {"name": "Bad"},
                "checksums": {
                    "events.json": hashlib.sha256(ev_bytes).hexdigest(),
                    "vocabulary.json": hashlib.sha256(voc_bytes).hexdigest(),
                },
            }
            with zipfile.ZipFile(bad_kcdlj, "w") as zf:
                zf.writestr("manifest.json", json.dumps(manifest))
                zf.writestr("events.json", ev_bytes)
                zf.writestr("vocabulary.json", voc_bytes)

            res = db.import_profile_kcdlj(bad_kcdlj, mode="replace", target_profile_id="default")
            self.assertFalse(res["ok"])
            self.assertEqual(res["reason"], "invalid_schema_types")
            # Existing data must remain completely intact!
            self.assertEqual(len(db.get_events("default")), 1)
            self.assertEqual(len(db.get_vocabulary("default")), 1)


if __name__ == "__main__":
    unittest.main()
