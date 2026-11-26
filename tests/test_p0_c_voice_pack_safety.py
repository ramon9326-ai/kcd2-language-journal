#!/usr/bin/env python3
"""Regression tests for P0-C: voice pack removal safety across custom game dirs, fail-closed process check, and Steam download lock."""
from __future__ import annotations

import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import journal_store  # noqa: E402
import steam_voice_packs  # noqa: E402


class P0CVoicePackSafetyTest(unittest.TestCase):
    def _setup_fake_game(self, root: Path) -> Path:
        game_dir = root / "CustomSteam" / "steamapps" / "common" / "KingdomComeDeliverance2"
        loc = game_dir / "Localization"
        loc.mkdir(parents=True)
        (root / "CustomSteam" / "steamapps" / "appmanifest_1771300.acf").write_text(
            '"AppState"\n{\n\t"UserConfig"\n\t{\n\t\t"language"\t\t"english"\n\t}\n}\n',
            encoding="utf-8",
        )
        for name in ("english-part0.pak", "IPL_english.pak", "french-part0.pak", "IPL_french.pak"):
            with zipfile.ZipFile(loc / name, "w") as zf:
                zf.writestr("dummy.ogg", b"OggS")
        return game_dir

    def test_blocks_removal_on_custom_game_dir_when_game_running_or_uncertain(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            game_dir = self._setup_fake_game(Path(td))
            with patch.object(steam_voice_packs, "_is_game_process_running", return_value=True):
                res = journal_store.remove_voice_pack("fr", game_dir=game_dir, confirm=True, check_game_running=True)
                self.assertFalse(res["ok"])
                self.assertEqual(res["reason"], "game_running_locked")
                self.assertTrue((game_dir / "Localization" / "french-part0.pak").is_file())

            # Fail-closed when tasklist / process check is uncertain (None)
            with patch.object(steam_voice_packs, "_is_game_process_running", return_value=None):
                res2 = journal_store.remove_voice_pack("fr", game_dir=game_dir, confirm=True, check_game_running=True)
                self.assertFalse(res2["ok"])
                self.assertEqual(res2["reason"], "game_process_check_uncertain")
                self.assertTrue((game_dir / "Localization" / "french-part0.pak").is_file())

    def test_blocks_removal_and_depot_clear_during_active_steam_download(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            troot = Path(td)
            game_dir = self._setup_fake_game(troot)
            dl_dir = troot / "CustomSteam" / "steamapps" / "downloading" / "1771300"
            dl_dir.mkdir(parents=True)
            (dl_dir / "chunk.tmp").write_bytes(b"downloading")

            with patch.object(steam_voice_packs, "_is_game_process_running", return_value=False):
                res = journal_store.remove_voice_pack("fr", game_dir=game_dir, confirm=True, check_game_running=True)
                self.assertFalse(res["ok"])
                self.assertEqual(res["reason"], "steam_download_active")

            content_root = troot / "CustomSteam" / "steamapps" / "content" / "app_1771300"
            depot_fr = content_root / "depot_1771307" / "Localization"
            depot_fr.mkdir(parents=True)
            (depot_fr / "french-part0.pak").write_bytes(b"partial")

            res_depot = journal_store.clear_steam_depot_cache(
                "fr", game_dir=game_dir, content_root=content_root, confirm=True
            )
            self.assertFalse(res_depot["ok"])
            self.assertEqual(res_depot["reason"], "steam_download_active")
            self.assertTrue((depot_fr / "french-part0.pak").is_file())


if __name__ == "__main__":
    unittest.main()
