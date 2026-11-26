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

    def test_vocab_voice_path_survives_deleted_events_and_strict_import(self) -> None:
        import os
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            src_db = JournalDatabase(troot / "src.db")
            src_db.append_event({
                "event_uid": "ev_voice_1",
                "text_key": "k_voice",
                "voice_path": "Localization/dialog/kutnohorsko/k_voice",
                "translations": {"Czech": ["Ahoj!"], "Russian": ["Привет!"]},
            })
            ev = src_db.get_events("default")[0]
            src_db.save_vocabulary_card(
                event_uid=ev["event_uid"],
                sequence_in_profile=ev["sequence_in_profile"],
                text_key=ev["text_key"],
                voice_path=ev["voice_path"],
                selected_text="Ahoj!",
                source_lang="cs",
                translations=ev["translations"],
            )
            src_db.clear_profile_dialogs("default", confirm=True)
            self.assertEqual(src_db.get_events("default"), [])
            pkg = troot / "vocab_only.kcdlj"
            src_db.export_profile_kcdlj("default", pkg)

            dst_db = JournalDatabase(troot / "dst.db")
            old_strict = os.environ.get("KCDLJ_STRICT_TEST_ISOLATION")
            old_gdir = os.environ.get("KCD2_GAME_DIR")
            os.environ["KCDLJ_STRICT_TEST_ISOLATION"] = "1"
            os.environ.pop("KCD2_GAME_DIR", None)
            try:
                res = dst_db.import_profile_kcdlj(pkg, mode="new", game_dir=None)
            finally:
                if old_strict is None:
                    os.environ.pop("KCDLJ_STRICT_TEST_ISOLATION", None)
                else:
                    os.environ["KCDLJ_STRICT_TEST_ISOLATION"] = old_strict
                if old_gdir is not None:
                    os.environ["KCD2_GAME_DIR"] = old_gdir

            self.assertTrue(res["ok"], res)
            imported_vocab = dst_db.get_vocabulary(res["profile_id"])
            self.assertEqual(len(imported_vocab), 1)
            self.assertEqual(imported_vocab[0]["voice_path"], "Localization/dialog/kutnohorsko/k_voice")

    def test_kcdlj_rejects_malformed_manifest_duplicates_unexpected_and_bad_numbers(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            db = JournalDatabase(troot / "db.db")
            db.append_event({"text_key": "keep_me"})
            db.save_vocabulary_card(selected_text="uchovat")

            def _make_pkg(name: str, man_raw: bytes, ev_raw: bytes = b"[]", voc_raw: bytes = b"[]", extra: list[tuple[str, bytes]] | None = None) -> Path:
                p = troot / name
                with zipfile.ZipFile(p, "w") as zf:
                    zf.writestr("manifest.json", man_raw)
                    zf.writestr("events.json", ev_raw)
                    zf.writestr("vocabulary.json", voc_raw)
                    for ename, ebytes in (extra or []):
                        zf.writestr(ename, ebytes)
                return p

            valid_ev = b"[]"
            valid_voc = b"[]"
            base_cs = {"events.json": hashlib.sha256(valid_ev).hexdigest(), "vocabulary.json": hashlib.sha256(valid_voc).hexdigest()}

            cases = [
                ("non_dict_manifest.kcdlj", json.dumps([1, 2, 3]).encode(), valid_ev, valid_voc, None, "invalid_schema_types"),
                ("bad_sv_bool.kcdlj", json.dumps({"format": "kcdlj-v1", "schema_version": True, "checksums": base_cs}).encode(), valid_ev, valid_voc, None, "incompatible_schema_version"),
                ("bad_sv_str.kcdlj", json.dumps({"format": "kcdlj-v1", "schema_version": "1", "checksums": base_cs}).encode(), valid_ev, valid_voc, None, "incompatible_schema_version"),
                ("bad_checksums.kcdlj", json.dumps({"format": "kcdlj-v1", "schema_version": 1, "checksums": ["bad"]}).encode(), valid_ev, valid_voc, None, "invalid_checksums_type"),
                ("dup_zip.kcdlj", json.dumps({"format": "kcdlj-v1", "schema_version": 1, "checksums": base_cs}).encode(), valid_ev, valid_voc, [("events.json", valid_ev)], "duplicate_zip_entries"),
                ("extra_zip.kcdlj", json.dumps({"format": "kcdlj-v1", "schema_version": 1, "checksums": base_cs}).encode(), valid_ev, valid_voc, [("evil.txt", b"x")], "unexpected_zip_entries"),
            ]
            for fname, man_b, ev_b, voc_b, extra, expected_prefix in cases:
                p = _make_pkg(fname, man_b, ev_b, voc_b, extra)
                res = db.import_profile_kcdlj(p, mode="replace", target_profile_id="default")
                self.assertFalse(res["ok"], fname)
                self.assertTrue(res["reason"].startswith(expected_prefix), (fname, res))

            # Bad numeric value in vocabulary
            bad_voc = json.dumps([{"selected_text": "x", "ab_start_s": "not_a_number"}]).encode()
            bad_num_man = json.dumps({
                "format": "kcdlj-v1",
                "schema_version": 1,
                "checksums": {"events.json": hashlib.sha256(valid_ev).hexdigest(), "vocabulary.json": hashlib.sha256(bad_voc).hexdigest()},
            }).encode()
            p_num = _make_pkg("bad_num.kcdlj", bad_num_man, valid_ev, bad_voc)
            res_num = db.import_profile_kcdlj(p_num, mode="replace", target_profile_id="default")
            self.assertFalse(res_num["ok"])
            self.assertEqual(res_num["reason"], "invalid_numeric_value")

            # Numeric voice_path -> controlled error (no AttributeError)
            bad_vp_ev = json.dumps([{"text_key": "k", "voice_path": 12345}]).encode()
            bad_vp_man = json.dumps({
                "format": "kcdlj-v1",
                "schema_version": 1,
                "checksums": {"events.json": hashlib.sha256(bad_vp_ev).hexdigest(), "vocabulary.json": hashlib.sha256(valid_voc).hexdigest()},
            }).encode()
            res_vp = db.import_profile_kcdlj(_make_pkg("bad_vp.kcdlj", bad_vp_man, bad_vp_ev, valid_voc), mode="replace", target_profile_id="default")
            self.assertFalse(res_vp["ok"])
            self.assertEqual(res_vp["reason"], "invalid_record_field")

            # Huge sequence_in_profile (10**30) -> controlled error (no OverflowError)
            bad_seq_ev = json.dumps([{"text_key": "k", "sequence_in_profile": 10**30}]).encode()
            bad_seq_man = json.dumps({
                "format": "kcdlj-v1",
                "schema_version": 1,
                "checksums": {"events.json": hashlib.sha256(bad_seq_ev).hexdigest(), "vocabulary.json": hashlib.sha256(valid_voc).hexdigest()},
            }).encode()
            res_seq = db.import_profile_kcdlj(_make_pkg("bad_seq.kcdlj", bad_seq_man, bad_seq_ev, valid_voc), mode="replace", target_profile_id="default")
            self.assertFalse(res_seq["ok"])
            self.assertEqual(res_seq["reason"], "invalid_numeric_value")

            # Boundary sequence_in_profile=2**63-1 followed by 0 must not OverflowError
            max_seq_ev = json.dumps([
                {"text_key": "k1", "sequence_in_profile": 9223372036854775807},
                {"text_key": "k2", "sequence_in_profile": 0},
            ]).encode()
            max_seq_man = json.dumps({
                "format": "kcdlj-v1",
                "schema_version": 1,
                "checksums": {"events.json": hashlib.sha256(max_seq_ev).hexdigest(), "vocabulary.json": hashlib.sha256(valid_voc).hexdigest()},
            }).encode()
            res_max_seq = db.import_profile_kcdlj(_make_pkg("max_seq.kcdlj", max_seq_man, max_seq_ev, valid_voc), mode="replace", target_profile_id="default")
            self.assertFalse(res_max_seq["ok"])
            self.assertEqual(res_max_seq["reason"], "invalid_numeric_value")

            # Non-string field in manifest.profile (ui_lang={"bad":1}) must not raise ProgrammingError
            bad_prof_man = json.dumps({
                "format": "kcdlj-v1",
                "schema_version": 1,
                "profile": {"name": "X", "ui_lang": {"bad": 1}},
                "checksums": base_cs,
            }).encode()
            res_prof = db.import_profile_kcdlj(_make_pkg("bad_prof.kcdlj", bad_prof_man, valid_ev, valid_voc), mode="new")
            self.assertFalse(res_prof["ok"])
            self.assertEqual(res_prof["reason"], "invalid_profile_meta")

            # User DB must remain completely intact after all rejected imports
            self.assertEqual(len(db.get_events("default")), 1)
            self.assertEqual(len(db.get_vocabulary("default")), 1)


if __name__ == "__main__":
    unittest.main()
