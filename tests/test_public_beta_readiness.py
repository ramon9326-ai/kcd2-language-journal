"""Reproducing TDD tests for P1 & P2 public-beta readiness requirements."""
from __future__ import annotations

import os
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
if str(ROOT / "desktop") not in sys.path:
    sys.path.insert(0, str(ROOT / "desktop"))


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()


def _write_vdf(vdf_path: Path, launch_options: str | None) -> None:
    vdf_path.parent.mkdir(parents=True, exist_ok=True)
    if launch_options is not None:
        esc = launch_options.replace("\\", "\\\\").replace('"', '\\"')
        lo_line = f'\t\t\t\t\t\t"LaunchOptions"\t\t"{esc}"\n'
    else:
        lo_line = ""
    vdf_path.write_text(
        '"UserLocalConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
        '\t\t\t\t"apps"\n\t\t\t\t{\n\t\t\t\t\t"1771300"\n\t\t\t\t\t{\n'
        '\t\t\t\t\t\t"LastPlayed"\t\t"1795378226"\n'
        f"{lo_line}"
        '\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n',
        encoding="utf-8",
    )


def test_p1_1_steam_wrapper_frozen_exe_cyrillic_and_nonblocking_game_launch(tmp_path: Path):
    import steam_launch

    meipass_dir = tmp_path / "_MEI12345"
    meipass_dir.mkdir(parents=True)
    perm_dir = tmp_path / "Тест Игры" / "KCD2 Journal"
    perm_dir.mkdir(parents=True)
    fake_exe = perm_dir / "KCD2LanguageJournalDesktop.exe"
    fake_exe.write_bytes(b"MZ")
    data_dir = tmp_path / "Данные Пользователя"

    # Pretend tmp_path is not considered temp by patching _is_in_temp_root so permanent vs _MEIPASS is isolated
    with patch.object(steam_launch, "_is_in_system_temp", return_value=False):
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "_MEIPASS", str(meipass_dir), create=True), \
             patch.object(sys, "executable", str(fake_exe)):
            wrapper = steam_launch.build_wrapper_script(meipass_dir, data_dir=data_dir)

        txt = wrapper.read_text(encoding="utf-8")
        assert "chcp 65001" in txt.lower()
        assert str(fake_exe) in txt
        assert "--steam-launch" in txt
        assert "_MEI12345" not in txt
        assert "Start_KCD2_Language_Journal_Hidden.vbs" not in txt

        # Wrapper pointing to _MEIPASS must be rejected
        bad_exe = meipass_dir / "KCD2LanguageJournalDesktop.exe"
        bad_exe.write_bytes(b"MZ")
        fake_steam = tmp_path / "Steam"
        _write_vdf(fake_steam / "userdata" / "1001" / "config" / "localconfig.vdf", None)
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "_MEIPASS", str(meipass_dir), create=True), \
             patch.object(sys, "executable", str(bad_exe)):
            res_tmp = steam_launch.configure_steam_launch(meipass_dir, steam_path=fake_steam, data_dir=data_dir, restart_steam=False)
            assert not res_tmp["ok"]
            assert res_tmp["reason"] == "temporary_launch_target"

        # Missing target must fail configuration and invalidate is_steam_launch_configured
        fake_exe.unlink()
        with patch.object(sys, "frozen", True, create=True), \
             patch.object(sys, "_MEIPASS", str(meipass_dir), create=True), \
             patch.object(sys, "executable", str(fake_exe)):
            res_missing = steam_launch.configure_steam_launch(meipass_dir, steam_path=fake_steam, data_dir=data_dir, restart_steam=False)
            assert not res_missing["ok"]
            assert res_missing["reason"] == "launch_target_missing"

        # If an existing wrapper points to a missing EXE, is_steam_launch_configured must be False
        _write_vdf(
            fake_steam / "userdata" / "1001" / "config" / "localconfig.vdf",
            f'"{wrapper}" %command%',
        )
        assert steam_launch.is_steam_launch_configured(steam_path=fake_steam, data_dir=data_dir) is False

    # Executing wrapper with missing journal target or failing target must still run game command and return 0
    proc = subprocess.run(
        ["cmd.exe", "/c", "call", str(wrapper), "cmd", "/c", "echo GAME_OK"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0
    assert "GAME_OK" in proc.stdout

    # Failing command target (VBS exiting 1) must not block %*
    fail_vbs = perm_dir / "fail_journal.vbs"
    fail_vbs.write_text("WScript.Quit 1\n", encoding="utf-8")
    with patch.object(steam_launch, "_is_in_system_temp", return_value=False):
        w_vbs = steam_launch.build_wrapper_script(perm_dir, data_dir=data_dir, launch_target=fail_vbs)
    proc2 = subprocess.run(
        ["cmd.exe", "/c", "call", str(w_vbs), "cmd", "/c", "echo GAME_STILL_OK"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc2.returncode == 0
    assert "GAME_STILL_OK" in proc2.stdout


def _write_scaleform_fixture(game: Path) -> None:
    mod = game / "Mods" / "lj_uiprobe"
    (mod / "Data").mkdir(parents=True)
    (mod / "Data" / "lj_uiprobe.pak").touch()
    (mod / "mod.manifest").touch()


def test_p1_1_steam_launch_flag_respects_classic_scaleform_mode(tmp_path: Path):
    import desktop.app as desktop_app
    from tools.profile_db import load_capture_settings, save_capture_settings

    data_dir = tmp_path / "data"
    save_capture_settings({"ui_mode": "classic_scaleform"}, data_dir)

    game = tmp_path / "KCD2"
    _write_scaleform_fixture(game)
    spawned: list[tuple] = []
    with patch.dict(os.environ, {"KCDLJ_DATA_DIR": str(data_dir)}), \
         patch.object(sys, "argv", ["KCD2LanguageJournalDesktop.exe", "--steam-launch"]), \
         patch.object(desktop_app, "locate_kcd2_game_dir", return_value=game), \
         patch.object(desktop_app, "_send_single_instance_command", return_value="no_server"), \
         patch.object(desktop_app, "_spawn_detached_supervisor", side_effect=lambda *a, **kw: bool(spawned.append((a, kw)) or True)):
        rc = desktop_app.main()
        assert rc == 0 or rc is None

    assert load_capture_settings(data_dir)["ui_mode"] == "classic_scaleform"
    assert len(spawned) == 1


def test_p1_2_steam_launch_options_preservation_conflicts_profiles_and_no_kill(tmp_path: Path):
    import steam_launch

    data_dir = tmp_path / "data"
    fake_steam = tmp_path / "Steam"
    vdf1 = fake_steam / "userdata" / "111" / "config" / "localconfig.vdf"
    vdf2 = fake_steam / "userdata" / "222" / "config" / "localconfig.vdf"
    target = tmp_path / "PermApp" / "KCD2LanguageJournalDesktop.exe"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"MZ")

    with patch.object(steam_launch, "_is_in_system_temp", return_value=False):
        # 1. Third-party launcher with %command% must NOT lose %command% and must report conflict
        third_party = r'"C:\Tools\SpecialK.exe" %command% -devmode'
        _write_vdf(vdf1, third_party)
        res_conf = steam_launch.configure_steam_launch(
            tmp_path,
            steam_path=fake_steam,
            data_dir=data_dir,
            restart_steam=False,
            launch_target=target,
        )
        assert not res_conf["ok"]
        assert res_conf["reason"] == "third_party_command_conflict"
        assert res_conf.get("conflicts")
        assert steam_launch.get_steam_launch_options(vdf1) == third_party

        # 2. Multiple Steam profiles require explicit selection (never silently edit all)
        _write_vdf(vdf1, "-devmode -noborder")
        _write_vdf(vdf2, "-windowed")
        res_multi = steam_launch.configure_steam_launch(
            tmp_path,
            steam_path=fake_steam,
            data_dir=data_dir,
            restart_steam=False,
            launch_target=target,
        )
        assert not res_multi["ok"]
        assert res_multi["reason"] == "multiple_profiles_require_selection"
        assert steam_launch.get_steam_launch_options(vdf1) == "-devmode -noborder"
        assert steam_launch.get_steam_launch_options(vdf2) == "-windowed"

        # 3. Selecting profile 111 edits ONLY 111, stores state, reconnect updates, disconnect restores exact original
        res_sel = steam_launch.configure_steam_launch(
            tmp_path,
            steam_path=fake_steam,
            data_dir=data_dir,
            restart_steam=False,
            profile_ids=["111"],
            launch_target=target,
        )
        assert res_sel["ok"]
        assert steam_launch.get_steam_launch_options(vdf2) == "-windowed"
        cur1 = steam_launch.get_steam_launch_options(vdf1) or ""
        assert "%command%" in cur1
        assert "-devmode -noborder" in cur1

        # Reconnect / update target
        target2 = tmp_path / "PermAppV2" / "KCD2LanguageJournalDesktop.exe"
        target2.parent.mkdir(parents=True)
        target2.write_bytes(b"MZ")
        res_upd = steam_launch.configure_steam_launch(
            tmp_path,
            steam_path=fake_steam,
            data_dir=data_dir,
            restart_steam=False,
            profile_ids=["111"],
            launch_target=target2,
        )
        assert res_upd["ok"]
        assert str(target2) in (steam_launch.get_wrapper_path(data_dir).read_text(encoding="utf-8"))

        # Disconnect restores exact original
        res_un = steam_launch.unconfigure_steam_launch(
            steam_path=fake_steam,
            data_dir=data_dir,
            restart_steam=False,
        )
        assert res_un["ok"]
        assert steam_launch.get_steam_launch_options(vdf1) == "-devmode -noborder"

        # 4. Post-integration user edits must be preserved on disconnect
        steam_launch.configure_steam_launch(
            tmp_path,
            steam_path=fake_steam,
            data_dir=data_dir,
            restart_steam=False,
            profile_ids=["111"],
            launch_target=target2,
        )
        cur_after = steam_launch.get_steam_launch_options(vdf1) or ""
        _write_vdf(vdf1, cur_after + " +r_vsync 0")
        steam_launch.unconfigure_steam_launch(
            steam_path=fake_steam,
            data_dir=data_dir,
            restart_steam=False,
        )
        assert steam_launch.get_steam_launch_options(vdf1) == "-devmode -noborder +r_vsync 0"

    # 5. _shutdown_steam never runs taskkill /F unless allow_force_kill=True
    with patch.object(steam_launch, "is_steam_running", return_value=True), \
         patch.object(steam_launch.subprocess, "Popen"), \
         patch.object(steam_launch.subprocess, "run") as mock_run:
        ok_shut = steam_launch._shutdown_steam(fake_steam / "steam.exe", allow_force_kill=False, timeout_s=0.05)
        assert ok_shut is False
        assert mock_run.call_count == 0


def test_p1_3_clean_first_run_empty_data_dir_and_no_seed_in_build(qt_app, tmp_path: Path):
    from desktop.app import MainWindow
    from tools.journal_store import JournalStore
    from tools.profile_db import JournalDatabase, seed_synthetic_demo

    data_dir = tmp_path / "fresh_user_data"
    data_dir.mkdir(parents=True)

    with patch.dict(os.environ, {"KCDLJ_DATA_DIR": str(data_dir)}):
        # 1. JournalStore starts 100% empty
        store = JournalStore(
            history_path=data_dir / "journal_history.jsonl",
            vocab_path=data_dir / "vocabulary.json",
            game_dir=tmp_path / "no_game",
        )
        assert len(store.events) == 0
        assert len(store.vocabulary) == 0

        # 2. JournalDatabase + migrate_legacy_storage starts 100% empty
        db = JournalDatabase(data_dir / "journal.db")
        db.migrate_legacy_storage(data_dir / "journal_history.jsonl", data_dir / "vocabulary.json")
        assert len(db.get_events()) == 0
        assert len(db.get_vocabulary()) == 0

        # 3. MainWindow with migrate_legacy=True on empty KCDLJ_DATA_DIR stays 100% empty
        win = MainWindow(db_path=data_dir / "journal.db", game_dir=None, migrate_legacy=True)
        try:
            assert win.ev_list.count() == 0
            assert win.vocab_list.count() == 0
            assert len(win.db.get_events()) == 0
            assert len(win.db.get_vocabulary()) == 0
        finally:
            win.close()
            qt_app.processEvents()

        # 4. Ingesting 1 SpeakLog line yields 1 event and 0 vocab cards
        added = store.ingest_speaklog_lines(
            ["[2026-11-25 00:00:01.000] [INFO   ] :: SpeakLog: Localization/dialog/q/k_1 key 'k_1' volume '100' (speaker 0x1234)"]
        )
        assert len(added) == 1
        assert len(store.vocabulary) == 0

        # 5. Explicit opt-in synthetic demo works without research keys
        demo_res = seed_synthetic_demo(db)
        assert demo_res["events"] >= 1
        assert all("suchy_cert" not in str(e.get("text_key") or "") for e in db.get_events())

    build_ps1 = (ROOT / "desktop" / "build_desktop_exe.ps1").read_text(encoding="utf-8")
    assert "capture_first_enriched.jsonl" not in build_ps1


def test_p1_4_dependencies_diagnostics_and_safe_deploy_remove(tmp_path: Path, monkeypatch):
    import tools.install_diagnostics as diag

    game_dir = tmp_path / "KCD2"
    bin_dir = game_dir / "Bin" / "Win64MasterMasterSteamPGO"
    loc_dir = game_dir / "Localization"
    bin_dir.mkdir(parents=True)
    loc_dir.mkdir(parents=True)
    monkeypatch.setenv("KCD2_GAME_DIR", str(game_dir))

    # Missing KingdomCome.exe and *_xml.pak -> invalid
    v0 = diag.validate_kcd2_game_dir(game_dir)
    assert v0["valid"] is False

    (bin_dir / "KingdomCome.exe").write_bytes(b"MZ")
    with zipfile.ZipFile(loc_dir / "English_xml.pak", "w") as zf:
        zf.writestr("text_ui_dialog.xml", "<Table/>")
    v1 = diag.validate_kcd2_game_dir(game_dir)
    assert v1["valid"] is True

    # Third-party deps missing initially
    chk0 = diag.check_dependencies(game_dir, bundle_dir=ROOT)
    assert chk0["dinput8_dll"]["status"] == "missing"
    assert chk0["sound_framework_asi"]["status"] == "missing"

    # Pre-existing third-party dinput8.dll and KCD2_SoundFramework.asi must NEVER be overwritten or deleted
    third_party_dinput = b"THIRD_PARTY_ASI_LOADER"
    third_party_sfw = b"THIRD_PARTY_SFW"
    (bin_dir / "dinput8.dll").write_bytes(third_party_dinput)
    (bin_dir / "KCD2_SoundFramework.asi").write_bytes(third_party_sfw)
    (bin_dir / "KCD2_SoundFramework.ini").write_text("[Debug]\nSpeakLog=\n", encoding="utf-8")

    dep = diag.deploy_own_game_components(game_dir, ROOT, install_scaleform=False)
    assert dep["ok"] is True
    assert (bin_dir / "lj_sfw_flush.asi").is_file()
    assert (bin_dir / "KCD2_JournalBridge.asi").is_file()
    assert (bin_dir / "dinput8.dll").read_bytes() == third_party_dinput
    assert (bin_dir / "KCD2_SoundFramework.asi").read_bytes() == third_party_sfw

    chk1 = diag.check_dependencies(game_dir, bundle_dir=ROOT)
    assert chk1["dinput8_dll"]["status"] == "present_third_party"
    assert chk1["sound_framework_ini"]["status"] == "speaklog_disabled"
    assert chk1["sfw_flush_asi"]["status"] == "up_to_date"
    assert chk1["journal_bridge_asi"]["status"] == "up_to_date"

    ini_fix = diag.ensure_soundframework_speaklog(game_dir)
    assert ini_fix["ok"] is True
    assert "SpeakLog=*" in (bin_dir / "KCD2_SoundFramework.ini").read_text(encoding="utf-8")

    # Removing deployed components deletes ONLY our files, leaving third-party files untouched
    rem = diag.remove_deployed_components(dep["installed_files"], game_dir)
    assert rem["ok"] is True
    assert not (bin_dir / "lj_sfw_flush.asi").exists()
    assert not (bin_dir / "KCD2_JournalBridge.asi").exists()
    assert (bin_dir / "dinput8.dll").read_bytes() == third_party_dinput
    assert (bin_dir / "KCD2_SoundFramework.asi").read_bytes() == third_party_sfw
    assert (bin_dir / "KingdomCome.exe").is_file()


def test_release_rejects_missing_scaleform_and_preserves_foreign_components(tmp_path, monkeypatch):
    import tools.install_diagnostics as diag

    monkeypatch.setattr(diag, "_game_running", lambda: False)
    game = tmp_path / "game"
    bin_dir = game / "Bin" / "Win64MasterMasterSteamPGO"
    bin_dir.mkdir(parents=True)
    (bin_dir / "KingdomCome.exe").touch()
    (game / "Localization").mkdir()
    (game / "Localization" / "English_xml.pak").touch()
    monkeypatch.setenv("KCD2_GAME_DIR", str(game))
    source = tmp_path / "bundle"
    (source / "game_components").mkdir(parents=True)
    for name in ("lj_sfw_flush.asi", "KCD2_JournalBridge.asi"):
        (source / "game_components" / name).write_bytes(name.encode())

    missing = diag.deploy_own_game_components(game, source, install_scaleform=True)
    assert not missing["ok"] and missing["reason"] == "scaleform_components_missing"
    assert not list(bin_dir.glob("*.asi"))

    monkeypatch.setattr(diag, "_game_running", lambda: True)
    assert diag.deploy_own_game_components(game, source)["reason"] == "game_running"
    assert not list(bin_dir.glob("*.asi"))
    monkeypatch.setattr(diag, "_game_running", lambda: False)

    original_replace = diag.os.replace
    bridge = bin_dir / "KCD2_JournalBridge.asi"

    def fail_on_bridge(src, dst):
        if dst == bridge:
            raise PermissionError("fixture: locked bridge")
        original_replace(src, dst)

    with monkeypatch.context() as patch_fs:
        patch_fs.setattr(diag.os, "replace", fail_on_bridge)
        failed = diag.deploy_own_game_components(game, source)
    assert not failed["ok"] and failed["reason"] == "deploy_failed"
    assert not failed["rollback_errors"]
    assert not list(bin_dir.glob("*.asi"))

    result = diag.deploy_own_game_components(game, source)
    assert result["ok"]
    entries = result["installed_files"]
    bridge.write_bytes(b"replacement")
    update = diag.deploy_own_game_components(game, source, previous_entries=entries)
    assert not update["ok"] and update["reason"] == "component_modified_or_unowned"
    assert bridge.read_bytes() == b"replacement"

    foreign_file = tmp_path / entries[0]["rel"]
    foreign_file.parent.mkdir(parents=True)
    foreign_file.write_bytes(b"foreign")
    invalid_entry = {**entries[0], "path": str(foreign_file)}
    wrong_root = diag.remove_deployed_components([invalid_entry], game)
    assert not wrong_root["ok"] and foreign_file.read_bytes() == b"foreign"

    removed = diag.remove_deployed_components(entries, game)
    assert removed["ok"]
    assert removed["preserved"] == [{"path": str(bridge), "reason": "sha256_mismatch"}]
    assert bridge.read_bytes() == b"replacement"
    assert not (bin_dir / "lj_sfw_flush.asi").exists()


def test_desktop_deploy_records_ownership_and_removes_components(tmp_path, monkeypatch):
    import json
    import tools.install_diagnostics as diag

    monkeypatch.setattr(diag, "_game_running", lambda: False)
    game = tmp_path / "game"
    binary = game / "Bin" / "Win64MasterMasterSteamPGO"
    binary.mkdir(parents=True)
    (binary / "KingdomCome.exe").touch()
    (game / "Localization").mkdir()
    (game / "Localization" / "English_xml.pak").touch()
    monkeypatch.setenv("KCD2_GAME_DIR", str(game))
    install = tmp_path / "installed"
    components = install / "game_components"
    components.mkdir(parents=True)
    for name in ("lj_sfw_flush.asi", "KCD2_JournalBridge.asi"):
        (components / name).write_bytes(name.encode())
    manifest = install / "install_manifest.json"
    manifest.write_text(json.dumps({
        "app": "KCD2 Language Journal Desktop", "install_dir": str(install),
        "game_dir": str(game), "game_files": [], "files": [{"path": "keep"}],
    }), encoding="utf-8")
    result = diag.deploy_own_game_components(game, install, manifest_path=manifest)
    assert result["ok"]
    saved = json.loads(manifest.read_text(encoding="utf-8"))
    assert len(saved["game_files"]) == 2 and saved["files"] == [{"path": "keep"}]
    assert diag.deploy_own_game_components(game, install, manifest_path=manifest)["ok"]
    removed = diag.remove_deployed_components(saved["game_files"], game)
    assert removed["ok"] and len(removed["removed"]) == 2


def test_desktop_deploy_rolls_back_when_manifest_replace_fails(tmp_path, monkeypatch):
    import json
    import tools.install_diagnostics as diag

    monkeypatch.setattr(diag, "_game_running", lambda: False)
    game = tmp_path / "game"
    binary = game / "Bin" / "Win64MasterMasterSteamPGO"
    binary.mkdir(parents=True)
    (binary / "KingdomCome.exe").touch()
    (game / "Localization").mkdir()
    (game / "Localization" / "English_xml.pak").touch()
    monkeypatch.setenv("KCD2_GAME_DIR", str(game))
    install = tmp_path / "installed"
    components = install / "game_components"
    components.mkdir(parents=True)
    for name in ("lj_sfw_flush.asi", "KCD2_JournalBridge.asi"):
        (components / name).write_bytes(name.encode())
    manifest = install / "install_manifest.json"
    original = json.dumps({
        "app": "KCD2 Language Journal Desktop", "install_dir": str(install),
        "game_dir": str(game), "game_files": [],
    })
    manifest.write_text(original, encoding="utf-8")
    replace = diag.os.replace

    def fail_manifest_replace(source, destination):
        if Path(destination) == manifest:
            raise PermissionError("manifest locked")
        replace(source, destination)

    monkeypatch.setattr(diag.os, "replace", fail_manifest_replace)
    result = diag.deploy_own_game_components(game, install, manifest_path=manifest)
    assert not result["ok"]
    assert result["reason"] == "deploy_failed"
    assert not result["rollback_errors"]
    assert manifest.read_text(encoding="utf-8") == original
    assert not list(binary.glob("*.asi"))


def test_release_restoration_requires_read_back_and_keeps_failed_profile(tmp_path, monkeypatch):
    import steam_launch

    steam = tmp_path / "steam"
    vdf = steam / "userdata" / "101" / "config" / "localconfig.vdf"
    _write_vdf(vdf, "-noborder")
    data = tmp_path / "data"
    target = tmp_path / "desktop.exe"
    target.touch()
    assert steam_launch.configure_steam_launch(
        tmp_path, steam_path=steam, data_dir=data, launch_target=target, allow_temp_target=True,
    )["ok"]
    original_write = steam_launch._set_launch_options_in_vdf
    monkeypatch.setattr(steam_launch, "_set_launch_options_in_vdf", lambda *_: False)
    result = steam_launch.unconfigure_steam_launch(steam, data)
    assert not result["ok"] and "read-back" in result["failures"][0]["error"]
    assert steam_launch._load_state(data)["profiles"]["101"]["original_launch_options"] == "-noborder"
    monkeypatch.setattr(steam_launch, "_set_launch_options_in_vdf", original_write)
    assert steam_launch.unconfigure_steam_launch(steam, data)["ok"]
    assert steam_launch.get_steam_launch_options(vdf) == "-noborder"


def test_release_falls_back_to_overlay_if_scaleform_is_missing(qt_app, tmp_path, monkeypatch):
    from desktop.app import MainWindow
    from profile_db import load_capture_settings, save_capture_settings

    game = tmp_path / "game"
    (game / "Localization").mkdir(parents=True)
    monkeypatch.setenv("KCD2_GAME_DIR", str(game))
    data = tmp_path / "data"
    save_capture_settings({"ui_mode": "classic_scaleform"}, data)
    win = MainWindow(db_path=data / "journal.db", game_dir=game, migrate_legacy=False)
    try:
        assert win.cmb_ui_mode.currentData() == "desktop_overlay"
        assert win.cmb_ui_mode.findData("classic_scaleform") == -1
        assert load_capture_settings(data)["ui_mode"] == "desktop_overlay"
    finally:
        win.close()
        qt_app.processEvents()


def test_audio_warmup_and_cache_use_the_async_queue(qt_app, tmp_path, monkeypatch):
    from desktop.app import MainWindow

    game = tmp_path / "game"
    (game / "Localization").mkdir(parents=True)
    monkeypatch.setenv("KCD2_GAME_DIR", str(game))
    win = MainWindow(db_path=tmp_path / "data" / "journal.db", game_dir=game)
    try:
        with patch.object(win.audio, "submit") as submit:
            win._sync_audio_pak_cache_setting()
            win._trigger_audio_warmup()
        assert [call.args[0]["command"] for call in submit.call_args_list] == ["set_pak_index_cache", "warmup"]
        assert [call.kwargs["tag"] for call in submit.call_args_list] == ["set_pak_index_cache", "warmup"]
    finally:
        win.close()
        qt_app.processEvents()


def test_p2_5_steam_library_discovery_and_supervisor_pid_isolation(tmp_path: Path):
    from tools import journal_supervisor, profile_db

    # 1. locate_kcd2_game_dir discovers non-standard Steam library via find_steam_path()
    steam_root = tmp_path / "CustomSteam"
    lib_dir = tmp_path / "NVMeGames" / "SteamLib"
    kcd_dir = lib_dir / "steamapps" / "common" / "KingdomComeDeliverance2"
    (kcd_dir / "Localization").mkdir(parents=True)
    (steam_root / "steamapps").mkdir(parents=True)
    vdf_lib = str(lib_dir).replace("\\", "\\\\")
    (steam_root / "steamapps" / "libraryfolders.vdf").write_text(
        f'"libraryfolders"\n{{\n\t"1"\n\t{{\n\t\t"path"\t\t"{vdf_lib}"\n\t}}\n}}\n',
        encoding="utf-8",
    )
    import steam_launch
    with patch.object(steam_launch, "find_steam_path", return_value=steam_root), \
         patch.dict(os.environ, {"KCDLJ_STRICT_TEST_ISOLATION": "0", "KCD2_GAME_DIR": "", "KCDLJ_DATA_DIR": str(tmp_path / "empty_cfg")}):
        found = profile_db.locate_kcd2_game_dir()
        assert found == kcd_dir

    # 2. cleanup_stale_helpers must NOT kill unrelated/recycled PID or another KCDLJ_DATA_DIR supervisor
    data_a = tmp_path / "data_a"
    data_a.mkdir()
    pid_file = data_a / "supervisor.pid"
    meta_file = data_a / "supervisor.meta.json"
    pid_file.write_text("999999", encoding="utf-8")
    meta_file.write_text('{"pid": 999999, "data_dir": "X:/other", "create_time_100ns": 1}', encoding="utf-8")

    with patch.object(journal_supervisor, "_get_process_identity", return_value={"pid": 999999, "exe": "C:/Windows/notepad.exe", "create_time_100ns": 999}), \
         patch.object(journal_supervisor.subprocess, "run") as mock_run:
        ok = journal_supervisor.cleanup_stale_helpers(pid_file)
        assert ok is True
        # No taskkill was ever invoked for recycled notepad.exe PID
        for call in mock_run.call_args_list:
            assert "taskkill" not in str(call)


def test_p2_6_ui_mode_reversibility_and_lua_guard(qt_app, tmp_path: Path, monkeypatch):
    import importlib.util
    from desktop.app import MainWindow

    game_dir = tmp_path / "KCD2"
    (game_dir / "Localization").mkdir(parents=True)
    monkeypatch.setenv("KCD2_GAME_DIR", str(game_dir))
    _write_scaleform_fixture(game_dir)
    data_dir = tmp_path / "data"
    win = MainWindow(db_path=data_dir / "journal.db", game_dir=game_dir, migrate_legacy=False)
    try:
        idx_ov = win.cmb_ui_mode.findData("desktop_overlay")
        idx_cl = win.cmb_ui_mode.findData("classic_scaleform")
        win.cmb_ui_mode.setCurrentIndex(idx_cl)
        assert "classic_scaleform" in (game_dir / "Data" / "Scripts" / "lj_ui_mode.lua").read_text(encoding="utf-8")
        assert (game_dir / "Data" / "Scripts" / "lj_live_events.lua").is_file()

        win.cmb_ui_mode.setCurrentIndex(idx_ov)
        assert "desktop_overlay" in (game_dir / "Data" / "Scripts" / "lj_ui_mode.lua").read_text(encoding="utf-8")
    finally:
        win.close()
        qt_app.processEvents()

    # Check built Lua script respects LJ_UI_MODE == "desktop_overlay"
    spec = importlib.util.spec_from_file_location(
        "build_p1_journal",
        ROOT / "experiments" / "08-core-dialogue-slice" / "build_p1_journal.py",
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    lua_src = mod.build_lua_script()
    assert "lj_ui_mode.lua" in lua_src
    assert "desktop_overlay" in lua_src


def test_overlay_hotkey_guard_no_missing_sys_import(qt_app, tmp_path: Path):
    from desktop.app import MainWindow

    data_dir = tmp_path / "data"
    win = MainWindow(db_path=data_dir / "journal.db", game_dir=None, migrate_legacy=False)
    try:
        with patch.dict(os.environ, {"PYTEST_CURRENT_TEST": ""}):
            win.overlay._start_hotkey_guard()
    finally:
        win.overlay._hotkey_guard_timer.stop()
        win.close()
        qt_app.processEvents()


def test_conv_tree_choice_summary_stays_expanded_on_first_click(qt_app):
    from PySide6.QtWidgets import QTreeWidgetItem
    from desktop.app import ConvTreeWidget

    tree = ConvTreeWidget()
    try:
        hdr = QTreeWidgetItem(["#1 · Test"])
        hdr.setData(0, 0x0100 + 4, "conv_hdr")
        summary = QTreeWidgetItem(["[B1] Choice"])
        summary.setData(0, 0x0100 + 4, "choice_summary")
        leaf = QTreeWidgetItem(["[B1] Option"])
        leaf.setData(0, 0x0100 + 4, "choice_slice")
        summary.addChild(leaf)
        hdr.addChild(summary)
        tree.addTopLevelItem(hdr)
        hdr.setExpanded(True)
        summary.setExpanded(False)

        # Simulate first click sequence: currentItemChanged -> _emit_row_changed, then itemClicked -> _on_item_clicked
        tree.setCurrentItem(summary)
        assert summary.isExpanded() is True
        tree._on_item_clicked(summary, 0)
        assert summary.isExpanded() is True

        # Second click when already current toggles it collapsed cleanly
        tree._on_item_clicked(summary, 0)
        assert summary.isExpanded() is False
    finally:
        tree.deleteLater()


def test_ui_choices_categorization_and_top_bar_button_heights(tmp_path: Path, qt_app):
    from PySide6.QtCore import Qt
    from desktop.app import MainWindow
    from tools.profile_db import JournalDatabase

    data_dir = tmp_path / "data"
    db = JournalDatabase(data_dir / "journal.db")
    ctx = db.get_active_context()
    pid, ptid = ctx["profile_id"], ctx["playthrough_id"]

    # 1. Dialogue choice event (with NPC)
    for _ev in [
        {
            "event_uid": "dlg_npc_1",
            "world_datetime": "25.11.2026 10:00:00",
            "role": "npc",
            "speaker_ru": "Ян Птачек",
            "speaker_id": "capon",
            "speaker_origin": "user_override",
            "source_kind": "conversation",
            "interaction_type": "dialogue",
            "text_key": "k_capon_1",
            "translations": {"Russian": ["Привет!"], "English": ["Hello!"]},
        },
        {
            "event_uid": "dlg_ch_1",
            "world_datetime": "25.11.2026 10:00:02",
            "role": "protagonist",
            "speaker_ru": "Генри",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "choice_node_id": "B1",
            "text_key": "k_ch_dlg",
            "translations": {"Russian": ["Поехали!"], "English": ["Let's go!"]},
            "choice_options": [
                {"index": 0, "selected": True, "text_key": "k_ch_dlg", "translations": {"Russian": ["Поехали!"]}},
            ],
        },
        # 2. Standalone / other choice event (no NPC dialogue)
        {
            "event_uid": "quick_ch_1",
            "world_datetime": "25.11.2026 18:05:01",
            "role": "protagonist",
            "speaker_ru": "Генри",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "choice_node_id": "B2",
            "text_key": "ui_feed_horse",
            "translations": {"Russian": ["Покормить лошадь"], "English": ["Feed horse"]},
            "choice_options": [
                {"index": 0, "selected": True, "text_key": "ui_feed_horse", "translations": {"Russian": ["Покормить лошадь"]}},
            ],
        },
    ]:
        db.append_event(_ev, profile_id=pid, playthrough_id=ptid)

    win = MainWindow(db_path=data_dir / "journal.db", game_dir=None, migrate_legacy=False)
    try:
        # Top bar buttons & default window size
        assert win.width() >= 1460
        assert win.btn_supervisor.minimumHeight() >= 32
        assert win.btn_hud.minimumHeight() >= 32
        assert win.btn_steam_hook.minimumHeight() >= 32

        # Choice category buttons
        assert set(win.choice_cat_btns.keys()) == {"all", "dialogue", "quick", "other"}
        top_gids = [
            win.choices_tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
            for i in range(win.choices_tree.topLevelItemCount())
        ]
        assert any(isinstance(g, str) and g.startswith("ch_char_dialogue:") for g in top_gids), f"top_gids={top_gids}"
        assert any(isinstance(g, str) and g.startswith("ch_char_other:") for g in top_gids), f"top_gids={top_gids}"

        # Filter to dialogue category only
        win._set_choice_category("dialogue")
        dlg_tops = [
            win.choices_tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
            for i in range(win.choices_tree.topLevelItemCount())
        ]
        assert dlg_tops and all(isinstance(g, str) and g.startswith("ch_char_dialogue:") for g in dlg_tops)
        assert len(win._iter_choice_event_items()) == 1

        # Filter to other category only
        win._set_choice_category("other")
        other_tops = [
            win.choices_tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
            for i in range(win.choices_tree.topLevelItemCount())
        ]
        assert other_tops and all(isinstance(g, str) and g.startswith("ch_char_other:") for g in other_tops)
        assert len(win._iter_choice_event_items()) == 1
    finally:
        win.overlay._hotkey_guard_timer.stop()
        win.close()
        qt_app.processEvents()



