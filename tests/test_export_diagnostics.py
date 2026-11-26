"""Tests for sanitized user diagnostic export and preview."""
from __future__ import annotations

import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

import export_diagnostics  # noqa: E402


def test_export_diagnostics_redacts_spaces_cyrillic_escaped_paths_and_steam_secrets(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    install_dir = tmp_path / "install"
    data_dir.mkdir()
    (install_dir / "_internal" / "licenses").mkdir(parents=True)

    (data_dir / "journal.db").write_bytes(b"SQLite format 3\x00SECRET_USER_DATA")
    (data_dir / "crash.log").write_text(
        'File C:\\Users\\Alice Smith\\AppData\\Local\\KCD2LanguageJournal\\crash.log\n'
        'JSON: "C:\\\\Users\\\\Иван Петров\\\\Games\\\\KCD2"\n'
        'Forward: C:/Users/Bob Jones/Desktop/test.txt\n'
        'Steam: D:\\Steam\\userdata\\76561198012345678\\config\\localconfig.vdf\n',
        encoding="utf-8",
    )
    (data_dir / "capture_settings.json").write_text(
        json.dumps({
            "ui_mode": "desktop_overlay",
            "ui_locale": "ru",
            "secret_custom_game_dir": r"C:\Users\Alice Smith\SecretPath",
            "api_token": "SECRET_TOKEN_123",
        }),
        encoding="utf-8",
    )
    (data_dir / "steam_launch_state.json").write_text(
        json.dumps({
            "version": 1,
            "steam_path": r"C:\Users\Alice Smith\Steam",
            "profiles": {
                "76561198012345678": {
                    "original_launch_options": "-devmode --secret-arg=my_secret_token",
                }
            },
        }),
        encoding="utf-8",
    )
    (install_dir / "install_manifest.json").write_text(
        json.dumps({
            "app": "KCD2 Language Journal Desktop",
            "version": "0.9.2-beta",
            "install_dir": r"C:\Users\Alice Smith\AppData\Local\Programs\KCD2",
            "files": [{"path": "a"}],
        }),
        encoding="utf-8",
    )

    preview = export_diagnostics.preview_diagnostics(data_dir, install_dir=install_dir)
    assert "data/crash.log" in preview
    assert "data/capture_settings.json" in preview
    assert "data/steam_launch_state.json" in preview
    assert "install/install_manifest.json" in preview

    out_zip = tmp_path / "diag.zip"
    export_diagnostics.export_diagnostics(data_dir, out_zip, install_dir=install_dir)

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = set(zf.namelist())
        assert all("journal.db" not in n for n in names)
        all_text = "\n".join(zf.read(n).decode("utf-8") for n in names)
        for secret in (
            "Alice Smith",
            "Иван Петров",
            "Bob Jones",
            "76561198012345678",
            "SECRET_TOKEN_123",
            "my_secret_token",
            "SecretPath",
        ):
            assert secret not in all_text, f"Leaked secret: {secret}"

        cs = json.loads(zf.read("data/capture_settings.json").decode("utf-8"))
        assert cs == {"ui_locale": "ru", "ui_mode": "desktop_overlay"}

        sl = json.loads(zf.read("data/steam_launch_state.json").decode("utf-8"))
        assert sl["configured_profile_count"] == 1
        assert sl["has_saved_launch_options"] is True


def test_export_diagnostics_redacts_arbitrary_local_paths_in_supervisor_log(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    (data_dir / "supervisor.log").write_text(
        'game_dir=D:\\SteamLibrary\\steamapps\\common\\KingdomComeDeliverance2\n'
        'spaced=D:\\Private Folder\\SecretName\\KCD2\n'
        'spaced_file=D:\\Private Folder\\Secret File.txt is missing\n'
        'long_ext=D:\\Private Folder\\Secret Archive.longextension12345\n'
        'quoted_no_ext="D:\\Private Folder\\No Extension Dir"\n'
        'kv_no_ext=game_dir=D:\\Private Folder\\Custom Game Folder\n'
        'alt=E:/MyPrivateGames/KCD2/Bin/Win64/KCD2_SoundFramework.log\n'
        'unc=\\\\My NAS\\Private Share\\SecretName\\trace.txt\n'
        'unc_file=\\\\My NAS\\Private Share\\Secret Report File.log\n'
        'two=copy D:\\Dir One\\a.txt E:\\Dir Two\\b.txt\n',
        encoding="utf-8",
    )
    out_zip = tmp_path / "diag_sup.zip"
    export_diagnostics.export_diagnostics(data_dir, out_zip)
    with zipfile.ZipFile(out_zip, "r") as zf:
        sup_txt = zf.read("data/supervisor.log").decode("utf-8")
        for leaked in (
            "SteamLibrary", "MyPrivateGames", "MyNAS", "Private Share",
            "KingdomComeDeliverance2", "Private Folder", "SecretName",
            "Secret File.txt", "File.txt", "Secret Report File.log",
            "longextension12345", "No Extension Dir", "Custom Game Folder",
            "Dir One", "Dir Two",
        ):
            assert leaked not in sup_txt, f"Leaked: {leaked} in {sup_txt}"
        assert "<REDACTED_PATH> is missing" in sup_txt
        assert "<REDACTED_PATH>" in sup_txt
