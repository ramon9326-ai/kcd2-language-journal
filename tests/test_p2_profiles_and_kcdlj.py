#!/usr/bin/env python3
"""Phase P2 acceptance tests: isolated profiles, playthroughs, safe clear, migration, and .kcdlj portability."""
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from profile_db import JournalDatabase, _normalize_rel_voice_path  # noqa: E402


class PhaseP2ProfilesAndKcdljTest(unittest.TestCase):
    def test_01_profile_isolation_200_vs_20_and_safe_clear_with_restore(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            db_path = troot / "journal.db"
            db = JournalDatabase(db_path)

            prof_a = db.create_profile("Прохождение A", select=True)["profile_id"]
            for i in range(1, 201):
                db.append_event(
                    {
                        "world_datetime": f"22.11.2026 10:00:{i % 60:02d}",
                        "voice_path": rf"D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Localization\dialog\a\line_{i}",
                        "text_key": f"key_a_{i}",
                        "translations": {"Russian": [f"Текст А {i}"], "Czech": [f"Text A {i}"]},
                    }
                )
            db.save_vocabulary_card(
                profile_id=prof_a,
                text_key="key_a_1",
                selected_text="Ahoj",
                source_lang="cs",
                user_translation="Привет",
                ab_start_s=0.2,
                ab_end_s=1.4,
            )

            prof_b = db.create_profile("Прохождение B", select=True)["profile_id"]
            for j in range(1, 21):
                db.append_event(
                    {
                        "world_datetime": f"22.11.2026 11:00:{j:02d}",
                        "voice_path": f"Localization/dialog/b/line_{j}",
                        "text_key": f"key_b_{j}",
                        "translations": {"Russian": [f"Текст Б {j}"], "Czech": [f"Text B {j}"]},
                    }
                )
            db.save_vocabulary_card(
                profile_id=prof_b,
                text_key="key_b_1",
                selected_text="Děkuji",
                source_lang="cs",
                user_translation="Спасибо",
                note="вежливая форма",
            )

            self.assertEqual(len(db.get_events(prof_a)), 200)
            self.assertEqual(len(db.get_events(prof_b)), 20)

            # Switch back to A -> isolated
            db.select_profile(prof_a)
            self.assertEqual(db.get_active_context()["profile_id"], prof_a)
            self.assertEqual(len(db.get_events()), 200)
            self.assertEqual(len(db.get_vocabulary(prof_a)), 1)

            # Safe clear of B dialogs: unconfirmed refused, confirmed creates backup & keeps B vocab + A intact
            refused = db.clear_profile_dialogs(prof_b, confirm=False)
            self.assertFalse(refused["ok"])
            self.assertEqual(refused["event_count"], 20)

            cleared = db.clear_profile_dialogs(prof_b, confirm=True)
            self.assertTrue(cleared["ok"])
            self.assertEqual(cleared["cleared_events"], 20)
            self.assertEqual(len(db.get_events(prof_b)), 0)
            self.assertEqual(len(db.get_vocabulary(prof_b)), 1)  # B vocab preserved!
            self.assertEqual(len(db.get_events(prof_a)), 200)    # A intact!
            self.assertTrue(Path(cleared["backup_path"]).is_file())

            # Reopen DB and restore B from pre-clear backup
            db2 = JournalDatabase(db_path)
            self.assertEqual(len(db2.get_events(prof_a)), 200)
            rest = db2.import_profile_kcdlj(Path(cleared["backup_path"]), mode="replace", target_profile_id=prof_b)
            self.assertTrue(rest["ok"])
            self.assertEqual(len(db2.get_events(prof_b)), 20)
            self.assertEqual(len(db2.get_vocabulary(prof_b)), 1)

    def test_02_playthroughs_legacy_migration_and_kcdlj_portability(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            hist = troot / "journal_history.jsonl"
            voc = troot / "vocabulary.json"
            hist.write_text(
                json.dumps(
                    {
                        "sequence_in_log": 1,
                        "world_datetime": "22.11.2026 09:00:00",
                        "voice_path": r"D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Localization\dialog\q\line1",
                        "text_key": "q_line1",
                        "translations": {"Russian": ["Привет"], "Czech": ["Ahoj"], "English": ["Hello"]},
                    },
                    ensure_ascii=False,
                ) + "\n",
                encoding="utf-8",
            )
            voc.write_text(
                json.dumps(
                    {
                        "1": {
                            "text_key": "q_line1",
                            "status": "learning",
                            "ab_start_s": 0.1,
                            "ab_end_s": 0.9,
                            "note": "Ahoj",
                            "translations": {"Russian": ["Привет"], "Czech": ["Ahoj"]},
                        }
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            db1 = JournalDatabase(troot / "pc1.db")
            mig1 = db1.migrate_legacy_storage(hist, voc)
            self.assertTrue(mig1["ok"])
            self.assertEqual(mig1["events_migrated"], 1)
            self.assertEqual(mig1["vocab_migrated"], 1)
            # Idempotent second run
            mig2 = db1.migrate_legacy_storage(hist, voc)
            self.assertTrue(mig2["already_migrated"])

            # Verify relative voice path normalization (no D:\...)
            evs = db1.get_events("default")
            self.assertEqual(evs[0]["voice_path"], "Localization/dialog/q/line1")
            self.assertEqual(_normalize_rel_voice_path(r"D:\Games\KCD2\Localization\dialog\x"), "Localization/dialog/x")

            # Multiple playthroughs inside same profile
            pt2 = db1.create_playthrough("default", "Второе прохождение")["playthrough_id"]
            db1.append_event({"text_key": "pt2_line", "translations": {"Russian": ["Новая ветка"]}})
            self.assertEqual(len(db1.get_events("default", playthrough_id="pt_default_1")), 1)
            self.assertEqual(len(db1.get_events("default", playthrough_id=pt2)), 1)

            # Export .kcdlj and verify NO .pak/.ogg binaries inside
            kcdlj_file = troot / "transfer" / "default.kcdlj"
            db1.export_profile_kcdlj("default", kcdlj_file)
            with zipfile.ZipFile(kcdlj_file, "r") as zf:
                names = set(zf.namelist())
                self.assertEqual(names, {"manifest.json", "events.json", "vocabulary.json"})

            # Import on PC2 without KCD2 installed -> text & vocab load, audio_available_langs=[]
            db_pc2 = JournalDatabase(troot / "pc2.db")
            fake_no_game = troot / "no_game_here"
            imp = db_pc2.import_profile_kcdlj(kcdlj_file, mode="new", game_dir=fake_no_game)
            self.assertTrue(imp["ok"])
            self.assertEqual(imp["imported_events"], 2)
            self.assertEqual(imp["imported_vocab"], 1)

            # Tampered checksum must be rejected
            bad_kcdlj = troot / "transfer" / "bad.kcdlj"
            with zipfile.ZipFile(kcdlj_file, "r") as src_z, zipfile.ZipFile(bad_kcdlj, "w") as dst_z:
                for item in src_z.namelist():
                    data = src_z.read(item)
                    if item == "events.json":
                        data = data + b" "
                    dst_z.writestr(item, data)
            bad_res = db_pc2.import_profile_kcdlj(bad_kcdlj, mode="new")
            self.assertFalse(bad_res["ok"])
            self.assertEqual(bad_res["reason"], "checksum_mismatch")


if __name__ == "__main__":
    unittest.main()
