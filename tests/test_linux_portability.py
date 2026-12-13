"""Linux portability & Steam/Proton integration unit tests."""
from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
if str(ROOT / "desktop") not in sys.path:
    sys.path.insert(0, str(ROOT / "desktop"))


@pytest.mark.skipif(os.name == "nt", reason="Linux-specific portability checks")
def test_linux_xdg_data_dir(tmp_path: Path):
    import app_settings

    xdg = tmp_path / "xdg_data"
    with patch.dict(os.environ, {"KCDLJ_DATA_DIR": "", "XDG_DATA_HOME": str(xdg)}):
        d = app_settings.get_default_data_dir()
    assert d == xdg / "KCD2LanguageJournal"


@pytest.mark.skipif(os.name == "nt", reason="Linux-specific Steam library discovery")
def test_linux_steam_library_discovery(tmp_path: Path):
    import app_settings

    fake_steam = tmp_path / ".local" / "share" / "Steam"
    lib2 = tmp_path / "mnt" / "ssd_games"
    game_dir = lib2 / "steamapps" / "common" / "KingdomComeDeliverance2"
    (game_dir / "Localization").mkdir(parents=True)
    (game_dir / "Localization" / "English_xml.pak").write_bytes(b"PK")

    (fake_steam / "steamapps").mkdir(parents=True)
    (fake_steam / "userdata").mkdir(parents=True)
    (fake_steam / "steamapps" / "libraryfolders.vdf").write_text(
        f'"libraryfolders"\n{{\n\t"0"\n\t{{\n\t\t"path"\t\t"{lib2}"\n\t}}\n}}\n',
        encoding="utf-8",
    )

    with patch.dict(os.environ, {"KCDLJ_STRICT_TEST_ISOLATION": "", "KCD2_GAME_DIR": ""}):
        with patch("app_settings.load_capture_settings", return_value={}):
            with patch("steam_launch.find_steam_path", return_value=fake_steam):
                found = app_settings.locate_kcd2_game_dir()
    assert found == game_dir


@pytest.mark.skipif(os.name == "nt", reason="Linux-specific wrapper script test")
def test_linux_steam_wrapper_sh(tmp_path: Path):
    import steam_launch

    app_dir = tmp_path / "KCD2App"
    app_dir.mkdir(parents=True)
    fake_appimage = app_dir / "KCD2LanguageJournal.AppImage"
    fake_appimage.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    fake_appimage.chmod(0o755)
    data_dir = tmp_path / "data"

    with patch.object(steam_launch, "_is_in_system_temp", return_value=False):
        wrapper = steam_launch.build_wrapper_script(
            ROOT, data_dir=data_dir, launch_target=fake_appimage
        )
        assert wrapper.name == "steam_launch_wrapper.sh"
        assert os.access(wrapper, os.X_OK)
        txt = wrapper.read_text(encoding="utf-8")
        assert 'WINEDLLOVERRIDES="dinput8=n,b' in txt
        assert "--steam-launch" in txt
        assert 'exec "$@"' in txt
        ver = steam_launch.verify_wrapper_script(wrapper)
        assert ver["ok"] is True
        assert ver["target"] == str(fake_appimage.resolve())
