#!/usr/bin/env python3
"""Unit and regression tests for Phases P3, P4 & P5:
- JournalStore (SpeechEvent persistence, unclassified event retention, atomic writes + .bak)
- Conversation Grouper (explicit grouping_confidence='inferred')
- LanguageRegistry (16 text PAKs vs 2 voice PAK sets)
- Vocabulary persistence (statuses 'new'/'learning'/'learned', A-B range) and JSON/TXT export
- AudioWorker speed control (0.75x, 1.0x, 1.25x)
"""
from __future__ import annotations

import json
import queue
import sys
import tempfile
import threading
import time
import unittest
from array import array
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "experiments" / "04-player-controls"))
sys.path.insert(0, str(ROOT / "experiments" / "05-game-bridge"))

from audio_worker import Player
from journal_store import SEED_ENRICHED, JournalStore, LanguageRegistry, classify_speech_event
from journal_supervisor import run_supervisor
from profile_db import save_capture_settings

FAKE_WORKER = ROOT / "tests" / "fixtures" / "fake_audio_worker.py"


class PhasesP3ToP5Test(unittest.TestCase):
    def test_01_unclassified_events_are_never_dropped(self) -> None:
        """Regression Test 7: Unclassified/empty events must be kept with source_kind='unknown'."""
        cls = classify_speech_event(None, None)
        self.assertEqual(cls["source_kind"], "unknown")
        self.assertTrue(cls["speaker_unresolved"])
        self.assertEqual(cls["grouping_confidence"], "unknown")

    def test_02_store_persistence_atomic_backup_and_vocab_export(self) -> None:
        """Verify atomic history/vocabulary storage, .bak creation, live SpeakLog ingestion, and JSON/TXT export."""
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            hist_p = tdir / "history.jsonl"
            vocab_p = tdir / "vocab.json"
            exp_dir = tdir / "exports"

            store = JournalStore(
                history_path=hist_p,
                vocab_path=vocab_p,
                seed_path=SEED_ENRICHED,
                game_dir=Path(tmp) / "no_game",
                seed_default_vocab=True,
            )
            self.assertEqual(len(store.events), 62)
            self.assertIn("1", store.vocabulary)
            self.assertIn("4", store.vocabulary)

            # Ingest a new live SpeakLog line (including an unclassified one)
            new_lines = [
                "[2026-11-22 02:50:12.100] [INFO   ] :: SpeakLog: Localization/dialog/open_world/bark_test key 'test_bark_key' volume '80' (speaker 0x0000015B99999999)",
                "[2026-11-22 02:50:15.200] [INFO   ] :: SpeakLog:  key '' volume '50' (speaker 0x0)",
            ]
            added = store.ingest_speaklog_lines(new_lines, game_time_hint="День 14, 15:20")
            self.assertEqual(len(added), 2)
            self.assertEqual(added[0]["world_datetime"], "22.11.2026 02:50:12")
            self.assertEqual(added[0]["game_time"], "День 14, 15:20")
            self.assertEqual(added[1]["source_kind"], "unknown")
            self.assertTrue((tdir / "history.jsonl.bak").is_file())

            # Conversation grouping
            groups = store.group_conversations()
            self.assertGreater(len(groups), 0)
            self.assertEqual(groups[0]["grouping_confidence"], "inferred")

            # Save with A-B loop and export
            store.save_to_vocabulary(2, status="learned", ab_start_s=0.8, ab_end_s=2.4, note="Slang phrase")
            paths = store.export_vocabulary(exp_dir)
            self.assertTrue(Path(paths["json"]).is_file())
            self.assertTrue(Path(paths["txt"]).is_file())

            # Ambient toggle & deduplication check
            amb_lines = [
                "[2026-11-22 20:10:01.100] [INFO   ] :: SpeakLog: Localization/dialog/open_world/bark_a key 'bark_repeat_k' volume '80' (speaker 0x1)",
                "[2026-11-22 20:10:02.100] [INFO   ] :: SpeakLog: Localization/dialog/open_world/bark_b key 'bark_repeat_k' volume '80' (speaker 0x2)",
                "[2026-11-22 20:10:03.100] [INFO   ] :: SpeakLog: Localization/dialog/kutnohorsko/pcol_stepan_k key 'conv_stepan_k' volume '100' (speaker 0x3)",
            ]
            # record_ambient=False skips ambient lines, keeps conversation
            res_off = store.ingest_speaklog_lines(amb_lines, record_ambient=False)
            self.assertEqual([e["text_key"] for e in res_off], ["conv_stepan_k"])
            # Legacy dedup settings cannot suppress two distinct ambient occurrences.
            amb_lines2 = [
                "[2026-11-22 20:11:01.100] [INFO   ] :: SpeakLog: Localization/dialog/open_world/bark_c key 'bark_dup_k' volume '80' (speaker 0x1)",
                "[2026-11-22 20:11:02.100] [INFO   ] :: SpeakLog: Localization/dialog/open_world/bark_d key 'bark_dup_k' volume '80' (speaker 0x2)",
            ]
            res_dedup = store.ingest_speaklog_lines(amb_lines2, record_ambient=True, dedup_ambient=True)
            self.assertEqual([ev["text_key"] for ev in res_dedup], ["bark_dup_k", "bark_dup_k"])
            exported_json = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
            self.assertEqual(exported_json["count"], 3)
            exported_txt = Path(paths["txt"]).read_text(encoding="utf-8")
            self.assertIn("0.8s..2.4s", exported_txt)

    @pytest.mark.real_game_pak_ro
    def test_03_language_registry_separates_text_and_voice_paks(self) -> None:
        """Verify LanguageRegistry detects all 16 text PAKs and 2 voice sets without conflating them."""
        from app_settings import locate_kcd2_game_dir
        game_dir = locate_kcd2_game_dir()
        if game_dir is None:
            self.skipTest("Game Localization directory not mounted")
        reg = LanguageRegistry(game_dir)
        if not reg.loc_dir.is_dir():
            self.skipTest("Game Localization directory not mounted")
        langs = {item["code"]: item for item in reg.inspect_all()}
        self.assertEqual(len(langs), 16)
        self.assertTrue(langs["ru"]["text_installed"])
        self.assertFalse(langs["ru"]["voice_installed"])
        self.assertEqual(langs["ru"]["voice_status"], "not_supported_officially")
        self.assertTrue(langs["cs"]["text_installed"])
        self.assertIn(langs["cs"]["voice_status"], ("installed", "not_installed_available_in_steam"))
        self.assertIn(langs["en"]["voice_status"], ("installed", "not_installed_available_in_steam"))
        self.assertTrue(any(item["voice_installed"] for item in langs.values()))
        self.assertTrue(langs["ja"]["text_installed"])
        self.assertTrue(langs["pl"]["text_installed"])
        self.assertFalse(langs["pl"]["voice_installed"])

    def test_04_pitch_preserving_ola_speed_and_clipboard_format(self) -> None:
        """Verify OLA pitch-preserving speed scaling (0.75x / 1.25x) and clipboard card formatting."""
        import math

        # Generate 0.4 s sine wave at 48 kHz (19200 frames)
        rate = 48000
        total_in = int(rate * 0.4)
        sine_samples = array("h", [int(12000 * math.sin(2.0 * math.pi * 220.0 * i / rate)) for i in range(total_in)])
        raw_pcm = sine_samples.tobytes()

        player = Player.__new__(Player)
        out_slow, n_slow = player._apply_speed(raw_pcm, channels=1, speed=0.75, sample_rate=rate)
        out_fast, n_fast = player._apply_speed(raw_pcm, channels=1, speed=1.25, sample_rate=rate)

        self.assertGreater(n_slow, int(total_in * 1.15))
        self.assertLess(n_fast, int(total_in * 0.90))
        arr_slow = array("h"); arr_slow.frombytes(out_slow)
        arr_fast = array("h"); arr_fast.frombytes(out_fast)
        self.assertGreater(max(abs(x) for x in arr_slow), 1000)
        self.assertGreater(max(abs(x) for x in arr_fast), 1000)

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            store = JournalStore(
                history_path=tdir / "history.jsonl",
                vocab_path=tdir / "vocab.json",
                seed_path=SEED_ENRICHED,
                game_dir=tdir / "no_game",
                seed_default_vocab=True,
            )
            card = store.format_clipboard_card(1, primary_lang="ru", lane1_lang="cs", lane2_lang="en")
            self.assertIn("Запись #1", card)
            self.assertIn("[RU]:", card)
            self.assertIn("[CS]:", card)
            self.assertIn("[EN]:", card)
            self.assertIn("Эй! Иди сюда!", card)

    def test_05_supervisor_recovers_from_log_truncation(self) -> None:
        """Verify journal_supervisor recovers seamlessly when kcd.log is truncated on game restart."""
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            save_capture_settings({"ui_mode": "classic_scaleform"}, tdir)
            kcd_log = tdir / "kcd.log"
            sfw_log = tdir / "KCD2_SoundFramework.log"
            hist_p = tdir / "history.jsonl"
            pid_p = tdir / "supervisor.pid"

            kcd_log.write_bytes(b"old line before startup [LJBRIDGE_TEST] PLAY_CZECH\n")
            sfw_log.write_bytes(b"")

            stop_ev = threading.Event()
            buf = io.StringIO()

            def runner():
                with redirect_stdout(buf):
                    run_supervisor(
                        kcd_log=kcd_log,
                        sfw_log=sfw_log,
                        worker_path=FAKE_WORKER,
                        history_path=hist_p,
                        pid_file=pid_p,
                        poll=0.02,
                        cleanup_stale=False,
                        stop_event=stop_ev,
                    )

            th = threading.Thread(target=runner, daemon=True)
            th.start()
            try:
                deadline = time.time() + 10
                while "SUPERVISOR_READY" not in buf.getvalue():
                    self.assertLess(time.time(), deadline, f"Supervisor did not become ready: {buf.getvalue()}")
                    time.sleep(0.02)

                # Simulate KCD2 restart: truncate kcd.log to 0 bytes
                kcd_log.write_bytes(b"")
                deadline = time.time() + 5
                while "SUPERVISOR_LOG_RECOVERED" not in buf.getvalue():
                    self.assertLess(time.time(), deadline, f"Supervisor did not recover after truncation: {buf.getvalue()}")
                    time.sleep(0.02)

                # Write a new playback marker after truncation and verify supervisor processes it
                with kcd_log.open("ab") as f:
                    f.write(b"[2026-11-22 12:55:00.000] [INFO] :: [LJBRIDGE_PLAY] seq=4 lang=english\n")
                    f.flush()

                deadline = time.time() + 5
                while "BRIDGE_PLAY id=1 seq=4" not in buf.getvalue():
                    self.assertLess(time.time(), deadline, f"Supervisor did not play after recovery: {buf.getvalue()}")
                    time.sleep(0.02)
            finally:
                stop_ev.set()
                th.join(timeout=5)
                self.assertFalse(pid_p.exists())

    def test_06_speaker_resolution_address_propagation_and_gap_split(self) -> None:
        """Verify named NPC matching, address-based speaker propagation, and time-gap conversation splitting."""
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            store = JournalStore(
                history_path=troot / "history.jsonl",
                vocab_path=troot / "vocab.json",
                game_dir=troot / "no_game",
            )
            lines = [
                "[2026-11-22 10:00:00.100] [INFO   ] :: SpeakLog: Localization/dialog/kutnohorsko/oblehaniSuchdole/hben_lece_musa_line1 key 'lece_musa_line1' volume '100' (speaker 0x0000015B611D87C0)",
                "[2026-11-22 10:00:05.200] [INFO   ] :: SpeakLog: Localization/dialog/kutnohorsko/oblehaniSuchdole/hben_lece_unknown_line2 key 'lece_unknown_line2' volume '100' (speaker 0x0000015B611D87C0)",
                "[2026-11-22 10:05:00.300] [INFO   ] :: SpeakLog: Localization/dialog/kutnohorsko/oblehaniSuchdole/ptac_ptacek_line3 key 'ptac_ptacek_line3' volume '100' (speaker 0x0000015C6C98CC50)",
            ]
            added = store.ingest_speaklog_lines(lines)
            self.assertEqual(len(added), 3)
            self.assertEqual(added[0]["speaker_ru"], "Муса (NPC)")
            self.assertEqual(added[0]["grouping_confidence"], "key_matched")
            # Second line had unknown key, but shared ephemeral address 0x...87C0 -> propagated!
            self.assertEqual(added[1]["speaker_ru"], "Муса (NPC)")
            self.assertEqual(added[1]["grouping_confidence"], "address_propagated")
            self.assertEqual(added[2]["speaker_ru"], "Ян Птачек (NPC)")

            convs = store.group_conversations(max_gap_seconds=25.0)
            self.assertGreaterEqual(len(convs), 2)
            seq_a = added[0]["sequence_in_log"]
            seq_b = added[1]["sequence_in_log"]
            seq_c = added[2]["sequence_in_log"]
            grp_ab = [c for c in convs if seq_a in c["event_sequences"]]
            self.assertEqual(len(grp_ab), 1)
            self.assertEqual(grp_ab[0]["event_sequences"], [seq_a, seq_b])
            self.assertTrue(any(c["event_sequences"] == [seq_c] for c in convs))

    def test_07_p0_safe_voice_pack_manager_and_cache_separation(self) -> None:
        """P0 acceptance: dry-run, single-language delete, partial status, locked file, and separated cache cleanup."""
        import zipfile
        from journal_store import (
            clear_app_audio_cache,
            clear_steam_depot_cache,
            detect_ready_steam_depots,
            get_voice_pack_status,
            remove_voice_pack,
        )

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            fake_game = troot / "steamapps" / "common" / "KingdomComeDeliverance2"
            loc = fake_game / "Localization"
            loc.mkdir(parents=True)
            acf = troot / "steamapps" / "appmanifest_1771300.acf"
            acf.write_text('"AppState"\n{\n\t"UserConfig"\n\t{\n\t\t"language"\t\t"english"\n\t}\n}\n', encoding="utf-8")

            def _make_pak(path: Path) -> None:
                path.parent.mkdir(parents=True, exist_ok=True)
                with zipfile.ZipFile(path, "w") as zf:
                    zf.writestr("dummy.ogg", b"OggS" + b"\x00" * 16)

            # Complete en + cs + fr; partial ja (only part0 without IPL_japanese.pak)
            _make_pak(loc / "english-part0.pak")
            _make_pak(loc / "IPL_english.pak")
            _make_pak(loc / "czech-part0.pak")
            _make_pak(loc / "IPL_czech.pak")
            _make_pak(loc / "french-part0.pak")
            _make_pak(loc / "IPL_french.pak")
            _make_pak(loc / "japanese-part0.pak")

            st = get_voice_pack_status(fake_game)
            self.assertEqual(st["fr"]["status"], "installed")
            self.assertTrue(st["fr"]["installed"])
            self.assertEqual(st["ja"]["status"], "partial")
            self.assertFalse(st["ja"]["installed"])

            # Dry-run shows exact plan without deleting
            dry = remove_voice_pack("fr", game_dir=fake_game, dry_run=True, check_game_running=False)
            self.assertTrue(dry["ok"])
            self.assertEqual(dry["file_count"], 2)
            self.assertTrue((loc / "french-part0.pak").is_file())

            # Unconfirmed removal is refused
            unconf = remove_voice_pack("fr", game_dir=fake_game, confirm=False, check_game_running=False)
            self.assertFalse(unconf["ok"])
            self.assertEqual(unconf["reason"], "confirmation_required")

            # Confirmed removal deletes ONLY French, preserving Czech and English
            rem_fr = remove_voice_pack("fr", game_dir=fake_game, confirm=True, check_game_running=False)
            self.assertTrue(rem_fr["ok"])
            self.assertFalse((loc / "french-part0.pak").is_file())
            self.assertTrue((loc / "czech-part0.pak").is_file())
            self.assertTrue((loc / "english-part0.pak").is_file())

            # Active language ('en') cannot be removed
            rem_en = remove_voice_pack("en", game_dir=fake_game, confirm=True, check_game_running=False)
            self.assertFalse(rem_en["ok"])
            self.assertEqual(rem_en["reason"], "cannot_remove_active_game_language")

            # Depot cache cleanup refuses None and unconfirmed calls, and only deletes targeted language
            content_root = troot / "steamapps" / "content" / "app_1771300"
            _make_pak(content_root / "depot_1771307" / "Localization" / "french-part0.pak")
            _make_pak(content_root / "depot_1771307" / "Localization" / "IPL_french.pak")
            _make_pak(content_root / "depot_1771308" / "Localization" / "german-part0.pak")

            ready = detect_ready_steam_depots(game_dir=fake_game, content_root=content_root)
            self.assertEqual([d["lang"] for d in ready], ["fr"])

            self.assertFalse(clear_steam_depot_cache(None, game_dir=fake_game, content_root=content_root)["ok"])
            self.assertFalse(clear_steam_depot_cache("fr", game_dir=fake_game, content_root=content_root, confirm=False)["ok"])
            clr_fr = clear_steam_depot_cache("fr", game_dir=fake_game, content_root=content_root, confirm=True)
            self.assertTrue(clr_fr["ok"])
            self.assertFalse((content_root / "depot_1771307").exists())
            self.assertTrue((content_root / "depot_1771308").exists())

            # App audio cache cleanup never touches game PAKs or Steam depots
            app_cache = troot / "app_audio_cache"
            app_cache.mkdir()
            (app_cache / "clip1.pcm").write_bytes(b"\x01\x02\x03\x04")
            clr_app = clear_app_audio_cache(app_cache)
            self.assertTrue(clr_app["ok"])
            self.assertEqual(clr_app["removed_files"], 1)
            self.assertTrue((loc / "english-part0.pak").is_file())

    @pytest.mark.real_game_pak_ro
    def test_08_p3_audio_worker_byte_cache_limit_and_ab_state(self) -> None:
        """P3 acceptance: byte-limited LRU cache eviction, clear_cache, and engine-level set_ab."""
        import subprocess
        worker_path = ROOT / "experiments" / "04-player-controls" / "audio_worker.py"
        p = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(worker_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        try:
            def _cmd(obj: dict) -> dict:
                p.stdin.write(json.dumps(obj) + "\n")
                p.stdin.flush()
                return json.loads(p.stdout.readline())

            # Preload czech seq=1 into RAM cache
            r1 = _cmd({"command": "preload", "sequence": 1, "language": "czech"})
            self.assertTrue(r1["ok"])
            st = _cmd({"command": "status"})
            self.assertGreater(st["cache_bytes"], 0)
            self.assertEqual(st["cache_clips"], 1)

            # Set engine-level A-B loop
            ab = _cmd({"command": "set_ab", "ab_start_s": 0.25, "ab_end_s": 0.85, "ab_loop": True})
            self.assertTrue(ab["ok"])
            self.assertTrue(ab["ab_loop"])
            self.assertAlmostEqual(ab["ab_start_s"], 0.25)
            self.assertAlmostEqual(ab["ab_end_s"], 0.85)

            # Restrict byte limit below clip size -> forces immediate LRU eviction
            lim = _cmd({"command": "set_cache_limit", "max_bytes": 1024})
            self.assertTrue(lim["ok"])
            self.assertEqual(lim["cache_bytes"], 0)
            self.assertEqual(lim["cache_clips"], 0)

            # Clear cache command works cleanly
            clr = _cmd({"command": "clear_cache"})
            self.assertTrue(clr["ok"])
            self.assertEqual(clr["cache_bytes"], 0)
            _cmd({"command": "quit"})
        finally:
            p.wait(timeout=5)
            p.stdin.close()
            p.stdout.close()


if __name__ == "__main__":
    unittest.main()
