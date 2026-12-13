#!/usr/bin/env python3
"""Phase P4 acceptance test: standalone PySide6 Desktop app without running KCD2."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "desktop"))

from PySide6.QtWidgets import QApplication  # noqa: E402
import pytest  # noqa: E402
from app import MainWindow  # noqa: E402
from profile_db import JournalDatabase  # noqa: E402

pytestmark = pytest.mark.real_game_pak_ro


class PhaseP4DesktopTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_01_desktop_mvp_loads_plays_seeks_and_persists_vocab(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            db_path = troot / "desktop_test.db"
            seed_db = JournalDatabase(db_path)
            seed_db.append_event(
                {
                    "world_datetime": "22.11.2026 18:00:00",
                    "voice_path": "Localization/dialog/kutnohorsko/hladAZmar/drus_cert_suchy_cert_jsem_nast_JrzF",
                    "text_key": "cert_suchy_cert_jsem_nast_JrzF",
                    "speaker_ru": "Сухой Чёрт (NPC)",
                    "translations": {
                        "Russian": ["Эй! Иди сюда!"],
                        "Czech": ["Hej! Pojď sem!"],
                        "English": ["Hey! Come here!"],
                    },
                }
            )
            kcdlj = troot / "export.kcdlj"
            seed_db.export_profile_kcdlj("default", kcdlj)

            # Boot Desktop window on a separate DB, import .kcdlj, verify RU/CS/EN & audio playback
            db2_path = troot / "desktop_pc2.db"
            win = MainWindow(db_path=db2_path, migrate_legacy=False)
            try:
                imp = win.db.import_profile_kcdlj(kcdlj, mode="new", game_dir=win.game_dir)
                self.assertTrue(imp["ok"])
                win.db.select_profile(imp["profile_id"])
                win.refresh_all()

                self.assertEqual(win.ev_list.count(), 1)
                self.assertEqual(win.lane_widgets[0]["text"].toPlainText(), "Эй! Иди сюда!")
                self.assertEqual(win.lane_widgets[1]["text"].toPlainText(), "Hej! Pojď sem!")
                self.assertEqual(win.lane_widgets[2]["text"].toPlainText(), "Hey! Come here!")

                # Play Czech directly from local game PAK via audio_worker without KCD2 running
                win._play_lane(1)
                st = win.audio.cmd({"command": "status"})
                self.assertIn(st["state"], ("playing", "ready", "ended"))
                self.assertGreater(st["duration_seconds"], 0.5)

                # Seek & A-B loop state
                win.ab_start_s = 0.2
                win.ab_end_s = 0.8
                win._ui_toggle_ab()
                st2 = win.audio.cmd({"command": "status"})
                self.assertTrue(st2["ab_loop"])
                win._ui_stop()

                # Save vocabulary card and verify persistence after reopen
                win.db.save_vocabulary_card(
                    text_key="cert_suchy_cert_jsem_nast_JrzF",
                    selected_text="Pojď sem",
                    source_lang="cs",
                    user_translation="Иди сюда",
                    ab_start_s=0.2,
                    ab_end_s=0.8,
                )
                win._refresh_vocab()
                self.assertEqual(win.vocab_list.count(), 1)
            finally:
                win.close()

            # Reopen DB -> vocabulary card persists
            reopened = JournalDatabase(db2_path)
            self.assertEqual(len(reopened.get_vocabulary(imp["profile_id"])), 1)

    def test_02_p5_installer_shortcuts_and_uninstall_preserves_data(self) -> None:
        """P5 acceptance: install Desktop + shortcuts, verify no game assets, uninstall preserving user DB."""
        import json
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            inst_dir = troot / "AppInstall"
            desk_dir = troot / "Desktop"
            sm_dir = troot / "StartMenu"
            user_data_db = troot / "UserData" / "journal.db"
            JournalDatabase(user_data_db)  # simulates %LOCALAPPDATA%\KCD2LanguageJournal\journal.db

            inst_ps1 = ROOT / "desktop" / "installer" / "install_desktop.ps1"
            res = subprocess.run(
                [
                    "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(inst_ps1),
                    "-InstallDir", str(inst_dir),
                    "-DesktopDir", str(desk_dir),
                    "-StartMenuDir", str(sm_dir),
                    "-DataDir", str(troot / "UserData"),
                    "-SkipGameComponents",
                    "-NoPrompt",
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue((inst_dir / "Uninstall_KCD2_Language_Journal.bat").is_file())
            self.assertTrue((desk_dir / "KCD2 Language Journal.lnk").is_file())
            self.assertTrue((sm_dir / "KCD2 Language Journal.lnk").is_file())
            manifest = json.loads((inst_dir / "install_manifest.json").read_text(encoding="utf-8"))
            paths = [f["path"] for f in manifest["files"]]
            self.assertTrue(
                "KCD2LanguageJournalDesktop.exe" in paths or "desktop/app.py" in paths,
                f"Neither EXE nor app.py found in manifest paths: {paths}",
            )
            # Zero game PAK/OGG assets in installer output
            self.assertFalse(any(p.endswith((".pak", ".ogg")) for p in paths))

            uninst_ps1 = inst_dir / "uninstall_desktop.ps1"
            res_u = subprocess.run(
                [
                    "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                    "-File", str(uninst_ps1),
                    "-InstallDir", str(inst_dir),
                    "-DesktopDir", str(desk_dir),
                    "-StartMenuDir", str(sm_dir),
                    "-DataDir", str(troot / "UserData"),
                    "-KeepSteamIntegration",
                ],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(res_u.returncode, 0, res_u.stderr)
            self.assertFalse((desk_dir / "KCD2 Language Journal.lnk").exists())
            self.assertFalse((sm_dir / "KCD2 Language Journal.lnk").exists())
            self.assertFalse(inst_dir.exists())
            self.assertTrue(user_data_db.is_file())

    def test_03_ambient_classification_coherent_conversations_and_desktop_cards(self) -> None:
        """Verify random_events ambient classification, coherent conversation grouping, and Desktop role buttons + 8 voice cards."""
        from desktop.app import MainWindow, TEXT_LANGS
        from journal_store import JournalStore, classify_speech_event
        from PySide6.QtWidgets import QApplication, QFrame

        cls_hlasatel = classify_speech_event(
            "localization/cs/voice/random_events/hlasatel_01.wem",
            "rnd_hlasatel_1",
        )
        self.assertEqual(cls_hlasatel["source_kind"], "ambient_npc")
        self.assertEqual(cls_hlasatel["role"], "ambient")

        evs = [
            {
                "sequence_in_log": 1,
                "sequence_in_profile": 1,
                "source_kind": "conversation",
                "role": "npc",
                "scene_group": "quest_a",
                "speaker_ru": "NPC (stepan)",
                "world_datetime": "22.11.2026 20:00:00",
                "voice_path": "localization/cs/voice/quest_a/stepan_1.wem",
            },
            {
                "sequence_in_log": 2,
                "sequence_in_profile": 2,
                "source_kind": "conversation",
                "role": "protagonist",
                "scene_group": "quest_a_branch2",
                "speaker_ru": "Генри",
                "world_datetime": "22.11.2026 20:00:35",
                "voice_path": "localization/cs/voice/quest_a_branch2/henry_2.wem",
            },
            {
                "sequence_in_log": 3,
                "sequence_in_profile": 3,
                "source_kind": "conversation",
                "role": "npc",
                "scene_group": "quest_a_branch2",
                "speaker_ru": "NPC (stepan)",
                "world_datetime": "22.11.2026 20:00:50",
                "voice_path": "localization/cs/voice/quest_a_branch2/stepan_3.wem",
            },
            {
                "sequence_in_log": 4,
                "sequence_in_profile": 4,
                "source_kind": "conversation",
                "role": "npc",
                "scene_group": "random_events",
                "speaker_ru": "NPC (hlasatel)",
                "world_datetime": "22.11.2026 20:00:55",
                "voice_path": "localization/cs/voice/random_events/hlasatel_01.wem",
            },
        ]

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            store = JournalStore(
                history_path=troot / "history.jsonl",
                vocab_path=troot / "vocab.json",
                seed_path=troot / "no_seed.jsonl",
                game_dir=troot / "no_game",
            )
            store.events = list(evs)
            groups = store.group_conversations()
            self.assertEqual(len(groups), 1)
            self.assertEqual(len(groups[0]["event_sequences"]), 3)

            db = JournalDatabase(troot / "journal.db")
            pid = db.get_active_context()["profile_id"]
            pt_id = db.get_active_context()["playthrough_id"]
            for idx, ev in enumerate(evs, start=1):
                db.append_event(
                    {
                        "event_uid": f"uid_{idx}",
                        "voice_path": ev["voice_path"],
                        "text_key": f"key_{idx}",
                        "source_kind": ev["source_kind"],
                        "role": ev["role"],
                        "scene_group": ev["scene_group"],
                        "speaker_ru": ev["speaker_ru"],
                        "world_datetime": ev["world_datetime"],
                        "translations": {"Russian": [f"Текст {idx}"]},
                    },
                    profile_id=pid,
                    playthrough_id=pt_id,
                )

            win = MainWindow(db_path=troot / "journal.db", migrate_legacy=False)
            try:
                self.assertEqual(set(win.role_filter_btns.keys()), {"all", "npc", "protagonist", "ambient"})
                win._set_role_filter("ambient")
                self.assertEqual(len(win.filtered_events), 1)
                win._set_role_filter("all")
                self.assertEqual(len(win.filtered_events), 4)
                self.assertEqual(win.conv_list.count(), 1)

                cards = [
                    win.voice_cards_lay.itemAt(i).widget()
                    for i in range(win.voice_cards_lay.count())
                    if isinstance(win.voice_cards_lay.itemAt(i).widget(), QFrame)
                ]
                if win.game_dir:
                    self.assertEqual(len(cards), len(TEXT_LANGS))
                self.assertTrue(hasattr(win, "btn_steam_hook"))
                self.assertIn("Steam:", win.btn_steam_hook.text())
            finally:
                win.close()

    def test_04_steam_launch_vdf_config_and_indicator(self) -> None:
        """Verify Steam LaunchOptions injection/removal in localconfig.vdf preserves existing args and creates backup."""
        from steam_launch import (
            configure_steam_launch,
            get_steam_launch_options,
            is_steam_launch_configured,
            unconfigure_steam_launch,
        )

        with tempfile.TemporaryDirectory() as tmp:
            troot = Path(tmp)
            fake_steam = troot / "Steam"
            cfg_dir = fake_steam / "userdata" / "12345" / "config"
            cfg_dir.mkdir(parents=True, exist_ok=True)
            vdf = cfg_dir / "localconfig.vdf"
            vdf.write_text(
                '"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
                '\t\t\t\t"apps"\n\t\t\t\t{\n\t\t\t\t\t"1771300"\n\t\t\t\t\t{\n'
                '\t\t\t\t\t\t"LastPlayed"\t\t"1795378226"\n'
                '\t\t\t\t\t\t"LaunchOptions"\t\t"-devmode"\n'
                '\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n',
                encoding="utf-8",
            )
            data_dir = troot / "Data"
            self.assertFalse(is_steam_launch_configured(steam_path=fake_steam, data_dir=data_dir))
            res = configure_steam_launch(ROOT, steam_path=fake_steam, data_dir=data_dir, restart_steam=False)
            self.assertTrue(res["ok"])
            self.assertTrue(is_steam_launch_configured(steam_path=fake_steam, data_dir=data_dir))
            opts = get_steam_launch_options(vdf) or ""
            self.assertIn("steam_launch_wrapper.cmd", opts)
            self.assertIn("%command%", opts)
            self.assertIn("-devmode", opts)
            self.assertTrue(vdf.with_suffix(".vdf.lj_bak").is_file())

            res_u = unconfigure_steam_launch(steam_path=fake_steam, data_dir=data_dir, restart_steam=False)
            self.assertTrue(res_u["ok"])
            self.assertFalse(is_steam_launch_configured(steam_path=fake_steam, data_dir=data_dir))
            self.assertEqual(get_steam_launch_options(vdf), "-devmode")


if __name__ == "__main__":
    unittest.main()
