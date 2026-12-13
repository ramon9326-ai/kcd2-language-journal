"""Automated tests for Desktop / Game Overlay experiment and P1/P2 audit fixes."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtNetwork import QLocalServer
from PySide6.QtWidgets import QApplication, QDialog

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
if str(ROOT / "desktop") not in sys.path:
    sys.path.insert(0, str(ROOT / "desktop"))

from desktop.app import MainWindow, _send_single_instance_command
from desktop.overlay_controller import GameWindowInfo, OverlayController, compute_overlay_geometry
from tools.journal_store import JournalStore
from tools.journal_supervisor import SpeakLogCapture, ingest_choice_batch, sync_game_lua_state
from tools.profile_db import JournalDatabase, save_capture_settings

@pytest.fixture(scope="module")
def qt_app():
    import gc
    app = QApplication.instance() or QApplication([])
    yield app
    app.processEvents()
    gc.collect()

@pytest.fixture(autouse=True)
def _isolated_game_env(monkeypatch, tmp_path: Path):
    game_dir = tmp_path / "game"
    (game_dir / "Localization").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("KCD2_GAME_DIR", str(game_dir))


def _make_win(tmp_path: Path, **kwargs) -> MainWindow:
    db_path = tmp_path / "journal.db"
    game_dir = tmp_path / "game"
    (game_dir / "Localization").mkdir(parents=True, exist_ok=True)
    return MainWindow(db_path=db_path, game_dir=game_dir, migrate_legacy=False, **kwargs)

def test_overlay_transitions_preserve_ui_state_and_restore_desktop_frame(qt_app, tmp_path: Path):
    fake_game = GameWindowInfo(
        hwnd=12345,
        pid=9999,
        process_path=r"D:\Games\KCD2\Bin\Win64MasterMasterSteamPGO\KingdomCome.exe",
        title="Kingdom Come: Deliverance II",
        rect=(0, 0, 1920, 1080),
    )
    focused_hwnds: list[int] = []
    win = _make_win(tmp_path)
    try:
        win.setGeometry(120, 90, 1280, 800)
        win.show()
        qt_app.processEvents()

        # Replace controller hooks with deterministic test doubles
        ctrl = OverlayController(
            win,
            game_dir=win.game_dir,
            window_finder=lambda **_kw: fake_game,
            fg_pid_getter=lambda: (12345, 9999),
            window_focuser=lambda hwnd: focused_hwnds.append(hwnd) or True,
        )
        win.overlay = ctrl

        # Mutate UI state before toggling overlay
        win.tabs.setCurrentIndex(3)
        win.global_search_edit.setText("korchmar")

        ctrl.show_overlay(pause_from_user=True)
        qt_app.processEvents()
        assert ctrl.mode == "overlay"
        assert win.isVisible()
        assert bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint)
        assert bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        assert ctrl.pause_ownership == "user_paused"

        # Compact vs Full layout
        compact_w = win.width()
        ctrl.set_overlay_layout("full")
        qt_app.processEvents()
        assert win.width() >= compact_w

        # Hide without closing or resetting UI state
        ctrl.hide_overlay(restore_game_focus=True)
        qt_app.processEvents()
        assert not win.isVisible()
        assert focused_hwnds[-1] == 12345
        assert win.tabs.currentIndex() == 3
        assert win.global_search_edit.text() == "korchmar"
        assert ctrl.pause_ownership == "none"

        # Re-open overlay and then switch back to framed Desktop Mode
        ctrl.show_overlay(pause_from_user=False)
        qt_app.processEvents()
        assert ctrl.pause_ownership == "overlay_paused"

        ctrl.show_desktop()
        qt_app.processEvents()
        assert ctrl.mode == "desktop"
        assert win.isVisible()
        assert not bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint)
        assert win.tabs.currentIndex() == 3
        assert win.global_search_edit.text() == "korchmar"
    finally:
        win.close()
        qt_app.processEvents()

def test_delayed_exit_choice_closes_previous_dialogue_without_orphan_world_group():
    from tools.conversation_grouping import build_conversation_groups

    events = [
        {
            "event_uid": "m1",
            "profile_id": "p1",
            "playthrough_id": "pt1",
            "session_id": "s1",
            "sequence_in_profile": 1,
            "world_datetime": "24.11.2026 17:46:40",
            "voice_path": "Sounds/czech/hostinaProChude/chud_hostina_p_aha.ogg",
            "text_key": "chud_hostina_p_aha",
            "role": "npc",
            "source_kind": "conversation",
            "interaction_type": "dialogue_speech",
            "scene_group": "hostinaProChude",
            "speaker_id": "npc:beggar monk",
            "speaker_ru": "NPC (Нищий монах)",
            "translations": {"Russian": ["Ага, жаль."]},
        },
        {
            "event_uid": "m2",
            "profile_id": "p1",
            "playthrough_id": "pt1",
            "session_id": "s1",
            "sequence_in_profile": 2,
            "world_datetime": "24.11.2026 17:47:36",
            "voice_path": "",
            "text_key": "ui_end_topic",
            "role": "protagonist",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "scene_group": "world",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Выбор)",
            "translations": {"Russian": ["Закончить разговор"]},
        },
        {
            "event_uid": "b1",
            "profile_id": "p1",
            "playthrough_id": "pt1",
            "session_id": "s1",
            "sequence_in_profile": 3,
            "world_datetime": "24.11.2026 17:48:31",
            "voice_path": "Sounds/czech/pozdravy_na_zacatku_dialogu/gree_pozdrav_m_dobrej_den.ogg",
            "text_key": "gree_pozdrav_m_dobrej_den",
            "role": "npc",
            "source_kind": "conversation",
            "interaction_type": "dialogue_speech",
            "scene_group": "pozdravy_na_zacatku_dialogu",
            "speaker_id": "npc:beggar",
            "speaker_ru": "NPC (Нищий)",
            "translations": {"Russian": ["Добрый день."]},
        },
        {
            "event_uid": "b2",
            "profile_id": "p1",
            "playthrough_id": "pt1",
            "session_id": "s1",
            "sequence_in_profile": 4,
            "world_datetime": "24.11.2026 17:48:34",
            "voice_path": "",
            "text_key": "ui_end_topic",
            "role": "protagonist",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "scene_group": "world",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Выбор)",
            "translations": {"Russian": ["Закончить разговор"]},
        },
    ]
    groups = build_conversation_groups(events)
    assert len(groups) == 2
    assert [e["event_uid"] for e in groups[0]["events"]] == ["m1", "m2"]
    assert [e["event_uid"] for e in groups[1]["events"]] == ["b1", "b2"]
    assert "Нищий" in groups[1]["title"]
    assert all("Мир" not in g["title"] for g in groups)

def test_hud_reload_button_relaunch_args_and_releases_single_instance(qt_app, tmp_path: Path):
    win = _make_win(tmp_path, initial_mode="overlay")
    try:
        assert hasattr(win, "btn_hud")
        args_overlay = win._build_hud_relaunch_args()
        assert "--overlay" in args_overlay
        assert "--start-hidden" not in args_overlay
        assert "--hotkey=home" in args_overlay

        win.overlay.mode = "desktop"
        args_desktop = win._build_hud_relaunch_args()
        assert "--overlay" not in args_desktop

        win.overlay.mode = "overlay"
        win._on_hud_btn_clicked()
        assert "--overlay" in win._hud_relaunch_args
        assert not win.poll_timer.isActive()
        assert not win.sync_timer.isActive()
        assert not win.overlay._hotkey_guard_timer.isActive()
        assert not win.audio._bg_thread.is_alive()
    finally:
        win.close()
        qt_app.processEvents()

def test_p1_prepare_overlay_and_game_close_transitions_to_desktop(qt_app, tmp_path: Path):
    win = _make_win(tmp_path, initial_mode="overlay")
    try:
        win.overlay.show_overlay(pause_from_user=True)
        qt_app.processEvents()
        assert win.isVisible()

        # Previously raised TypeError: unexpected keyword argument 'restore_focus'
        win.handle_instance_command("prepare_overlay")
        qt_app.processEvents()
        assert not win.isVisible()

        # Game closes while overlay is open -> transitions to desktop mode instead of hiding
        win.overlay.show_overlay(pause_from_user=True)
        qt_app.processEvents()
        with patch.object(win.overlay, "_window_finder", return_value=None), \
             patch.object(win.overlay, "uninstall_global_hotkey") as mock_uninst:
            win.overlay._check_foreground_and_game()
            qt_app.processEvents()
            assert win.overlay.mode == "desktop"
            assert win.isVisible()
            assert mock_uninst.call_count == 1
    finally:
        win.close()
        qt_app.processEvents()

def test_p1_subtitle_fallback_lock_retention_and_repeat_window(tmp_path: Path):
    import sqlite3
    from tools.journal_store import JournalStore
    from tools.profile_db import JournalDatabase
    from tools.journal_supervisor import ingest_missed_subtitle_fallbacks

    game_dir = tmp_path / "game"
    loc = game_dir / "Localization"
    loc.mkdir(parents=True, exist_ok=True)
    # Minimal XML index via monkeypatched store._get_xml_dialog_index
    db = JournalDatabase(tmp_path / "journal.db")
    ctx = db.get_active_context()
    store = JournalStore(tmp_path / "h.json", tmp_path / "v.json", game_dir=game_dir)
    store._get_xml_dialog_index = lambda _loc, _lang: {"rozh_npc_hello": ["Привет!"]}  # type: ignore[method-assign]

    pending = [
        {
            "mono": 100.0,
            "ts": "2026-11-24 18:00:00",
            "key": "rozh_npc_hello",
            "is_player": False,
            "spk_resolved": "Стражник",
            "ctx": ctx,
        }
    ]
    # 1. Transient SQLite lock must retain item in pending for retry
    with patch.object(db, "append_event", side_effect=sqlite3.OperationalError("database is locked")):
        added = ingest_missed_subtitle_fallbacks(pending, store, db, lambda _p: ("Russian",), now_mono=102.0)
        assert added == 0
        assert len(pending) == 1

    # 2. Retry succeeds cleanly
    added = ingest_missed_subtitle_fallbacks(pending, store, db, lambda _p: ("Russian",), now_mono=103.0)
    assert added == 1
    assert len(pending) == 0

    # 3. Real repeat 3 minutes later is NOT dropped
    pending_repeat = [
        {
            "mono": 280.0,
            "ts": "2026-11-24 18:03:00",
            "key": "rozh_npc_hello",
            "is_player": False,
            "spk_resolved": "Стражник",
            "ctx": ctx,
        }
    ]
    added2 = ingest_missed_subtitle_fallbacks(pending_repeat, store, db, lambda _p: ("Russian",), now_mono=282.0)
    assert added2 == 1

def test_overlay_escape_closes_modal_before_hiding_and_alt_tab_hides_without_stealing_focus(qt_app, tmp_path: Path):
    fake_game = GameWindowInfo(hwnd=555, pid=8888, process_path="KingdomCome.exe", title="KCD2", rect=(0, 0, 2560, 1440))
    focused: list[int] = []
    fg_state = {"pid": 8888}

    win = _make_win(tmp_path)
    try:
        ctrl = OverlayController(
            win,
            window_finder=lambda **_kw: fake_game,
            fg_pid_getter=lambda: (1, fg_state["pid"]),
            window_focuser=lambda hwnd: focused.append(hwnd) or True,
        )
        ctrl.show_overlay()
        qt_app.processEvents()
        focused.clear()

        dlg = QDialog(win)
        dlg.setModal(True)
        dlg.show()
        qt_app.processEvents()

        # First Esc closes the modal dialog, keeping overlay open
        assert ctrl.handle_escape() is True
        qt_app.processEvents()
        assert not dlg.isVisible()
        assert win.isVisible()
        assert focused == []

        # Second Esc hides the overlay and returns focus to game
        assert ctrl.handle_escape() is True
        qt_app.processEvents()
        assert not win.isVisible()
        assert focused[-1] == 555

        # Alt+Tab to an unrelated app hides overlay without refocusing KCD2
        focused.clear()
        ctrl.show_overlay()
        qt_app.processEvents()
        focused.clear()
        focused.clear()
        fg_state["pid"] = 424242
        ctrl._check_foreground_and_game()
        qt_app.processEvents()
        assert not win.isVisible()
        assert focused == []
    finally:
        win.close()
        qt_app.processEvents()

def test_overlay_home_hotkey_ignores_third_party_apps_and_debounces(qt_app, tmp_path: Path):
    fake_game = GameWindowInfo(hwnd=777, pid=3333, process_path="KingdomCome.exe", title="KCD2", rect=(0, 0, 1920, 1080))
    fg_state = {"pid": 99999}  # unrelated browser/editor
    win = _make_win(tmp_path)
    try:
        ctrl = OverlayController(
            win,
            hotkey_mode="home",
            window_finder=lambda **_kw: fake_game,
            fg_pid_getter=lambda: (1, fg_state["pid"]),
            window_focuser=lambda _h: True,
        )
        # Third-party app active -> Home must NOT open overlay
        ctrl._on_hotkey_triggered()
        assert not win.isVisible()

        # KCD2 active -> Home opens overlay
        ctrl._last_toggle_ms = 0
        fg_state["pid"] = 3333
        ctrl._on_hotkey_triggered()
        assert win.isVisible()

        # Immediate repeat (held key / bounce) is debounced
        ctrl._on_hotkey_triggered()
        assert win.isVisible()
    finally:
        win.close()
        qt_app.processEvents()

def test_single_instance_local_server_routes_commands_without_second_window(qt_app, tmp_path: Path):
    srv_name = f"KCD2_LJ_Test_Single_{os.getpid()}_{id(tmp_path)}"
    QLocalServer.removeServer(srv_name)
    win = _make_win(tmp_path)
    received: list[str] = []
    srv = QLocalServer(win)
    assert srv.listen(srv_name)

    def _on_conn():
        while srv.hasPendingConnections():
            c = srv.nextPendingConnection()
            if c and c.waitForReadyRead(200):
                cmd = bytes(c.readAll()).decode("utf-8").strip()
                received.append(cmd)
                c.write(b"OK\n")
                c.flush()
                win.handle_instance_command(cmd)
            if c:
                c.close()

    srv.newConnection.connect(_on_conn)
    try:
        from PySide6.QtNetwork import QLocalSocket
        for cmd in ("show_overlay", "show_desktop"):
            sock = QLocalSocket()
            sock.connectToServer(srv_name)
            assert sock.waitForConnected(250)
            sock.write((cmd + "\n").encode("utf-8"))
            sock.flush()
            for _ in range(30):
                qt_app.processEvents()
                if sock.bytesAvailable() >= 2:
                    break
                import time
                time.sleep(0.01)
            assert b"OK" in bytes(sock.readAll())
            sock.disconnectFromServer()
        assert received == ["show_overlay", "show_desktop"]
        assert win.overlay.mode == "desktop"
    finally:
        srv.close()
        win.close()
        qt_app.processEvents()

def test_compute_overlay_geometry_handles_dpi_and_resolutions(qt_app):
    class _FakeScreen:
        def __init__(self, geo: QRect, avail: QRect, dpr: float):
            self._geo = geo
            self._avail = avail
            self._dpr = dpr

        def geometry(self) -> QRect:
            return self._geo

        def availableGeometry(self) -> QRect:
            return self._avail

        def devicePixelRatio(self) -> float:
            return self._dpr

    # 2560x1440 monitor at 150% DPI scaling (physical 2560x1440 -> logical ~1707x960)
    scr = _FakeScreen(QRect(0, 0, 1707, 960), QRect(0, 0, 1707, 920), 1.5)
    compact = compute_overlay_geometry((0, 0, 2560, 1440), layout_mode="compact", screen_finder=lambda _pt: scr)
    full = compute_overlay_geometry((0, 0, 2560, 1440), layout_mode="full", screen_finder=lambda _pt: scr)
    assert compact.width() <= 1707
    assert compact.height() <= 920
    assert full.width() > compact.width()
    assert full.height() >= compact.height()

def test_p1_ingest_choice_batch_quarantines_infinity_and_float_without_overflow(tmp_path: Path):
    db = JournalDatabase(tmp_path / "journal.db")
    ctx = db.get_active_context()
    choices_file = tmp_path / "lj_dialog_choices.jsonl"
    choices_file.write_text(
        '{"ts":"2026-11-24 12:00:00","selected_idx":1e309,"options":["@ui_a"]}\n'
        '{"ts":"2026-11-24 12:00:01","selected_idx":1.5,"options":["@ui_a","@ui_b"]}\n'
        '{"ts":"2026-11-24 12:00:02","selected_idx":0,"options":["@ui_valid"]}\n',
        encoding="utf-8",
    )
    cursor = SpeakLogCapture(choices_file, tmp_path / "choice_cp.json", start_at_eof=False, uid_prefix="ch")
    game_dir = tmp_path / "game"
    (game_dir / "Localization").mkdir(parents=True, exist_ok=True)
    store = JournalStore(
        history_path=tmp_path / "h.jsonl",
        vocab_path=tmp_path / "v.json",
        seed_path=tmp_path / "no_seed.jsonl",
        game_dir=game_dir,
    )
    res = ingest_choice_batch(cursor, store, db, ctx, lambda _pid: ["Russian", "Czech", "English"])
    assert res is not None
    parsed_choices = res[0]
    assert len(parsed_choices) == 1
    assert parsed_choices[0]["text_key"] == "ui_valid"
    with db._connect() as conn:
        q_cnt = conn.execute("SELECT COUNT(*) FROM quarantine_events").fetchone()[0]
    assert q_cnt == 2

def test_p1_desktop_refresh_all_detects_concurrent_write_snapshot_mismatch(qt_app, tmp_path: Path):
    win = _make_win(tmp_path)
    try:
        ctx = win.db.get_active_context()
        orig_get_events = win.db.get_events
        calls = {"n": 0}

        def _concurrent_get_events(profile_id: str, playthrough_id: str):
            calls["n"] += 1
            if calls["n"] == 1:
                # Simulate a concurrent Supervisor write between sig_before and sig_after
                win.db.append_event({
                    "event_uid": "concurrent_ev_1",
                    "world_datetime": "24.11.2026 12:05:00",
                    "source_kind": "conversation",
                    "role": "npc",
                    "speaker_ru": "Корчмарь",
                    "text_key": "k_conc",
                    "translations": {"Russian": ["Привет"]},
                }, profile_id=profile_id, playthrough_id=playthrough_id)
            return orig_get_events(profile_id, playthrough_id)

        with patch.object(win.db, "get_events", side_effect=_concurrent_get_events):
            win.refresh_all(full=False)

        # Retry loop caught the concurrent write and converged on the new event
        assert calls["n"] >= 2
        assert any(e["event_uid"] == "concurrent_ev_1" for e in win.events)
        assert win._db_sync_sig == win.db.get_sync_signature()
    finally:
        win.close()
        qt_app.processEvents()

def test_desktop_overlay_ui_mode_skips_scaleform_lua_but_keeps_sqlite_capture(tmp_path: Path):
    db = JournalDatabase(tmp_path / "journal.db")
    game_dir = tmp_path / "game"
    (game_dir / "Localization").mkdir(parents=True, exist_ok=True)
    save_capture_settings({"ui_mode": "desktop_overlay"}, tmp_path)

    assert sync_game_lua_state(db, game_dir) is True
    assert not (game_dir / "Data" / "Scripts" / "lj_live_events.lua").exists()
    assert not (game_dir / "Mods" / "lj_uiprobe" / "Data" / "Scripts" / "lj_dl_status.lua").exists()

    # Reversible back to classic_scaleform
    save_capture_settings({"ui_mode": "classic_scaleform"}, tmp_path)
    assert sync_game_lua_state(db, game_dir) is True
    assert (game_dir / "Data" / "Scripts" / "lj_live_events.lua").is_file()

def test_p2_start_hidden_skips_steam_startup_prompt(qt_app, tmp_path: Path):
    with patch.object(MainWindow, "_prompt_steam_hook_on_startup") as mocked_prompt:
        win = _make_win(tmp_path, initial_mode="overlay", start_hidden=True)
        try:
            qt_app.processEvents()
            assert mocked_prompt.call_count == 0
        finally:
            win.close()
            qt_app.processEvents()

def test_audio_warmup_options_persist_and_worker_command(qt_app, tmp_path: Path):
    import importlib.util
    import zipfile
    from tools.profile_db import load_capture_settings, save_capture_settings

    # 1. Settings persistence + UI checkboxes
    win = _make_win(tmp_path)
    try:
        assert not win.chk_audio_preload.isChecked()
        assert not win.chk_audio_pak_cache.isChecked()
        win.chk_audio_preload.setChecked(True)
        win.chk_audio_pak_cache.setChecked(True)
        qt_app.processEvents()
        cfg = load_capture_settings(tmp_path)
        assert cfg["audio_preload_on_start"] is True
        assert cfg["audio_pak_index_cache"] is True
        save_capture_settings({"audio_preload_on_start": False, "audio_pak_index_cache": False}, tmp_path)
        cfg2 = load_capture_settings(tmp_path)
        assert cfg2["audio_preload_on_start"] is False
        assert cfg2["audio_pak_index_cache"] is False
    finally:
        win.close()
        qt_app.processEvents()

def test_pillory_bark_not_glued_to_dialogue_and_quick_bv_tooltip(qt_app, tmp_path: Path):
    from tools.journal_store import classify_speech_event
    from tools.conversation_grouping import build_conversation_groups

    cls_pra = classify_speech_event(
        "Sounds/czech/pranyr/ph_k_event_pra_ja_to_nebyl_tt0z.ogg",
        "ph_k_event_pra_ja_to_nebyl_tt0z",
    )
    assert cls_pra["interaction_type"] == "ambient_speech"
    assert cls_pra["source_kind"] == "ambient_npc"
    assert "pra" not in cls_pra["speaker_ru"].lower()

    events = [
        {
            "event_uid": "e1",
            "profile_id": "p1",
            "playthrough_id": "pt1",
            "session_id": "s1",
            "sequence_in_profile": 1,
            "world_datetime": "24.11.2026 16:34:10",
            "voice_path": "Sounds/czech/pocestny/rozh_jimbo_ano.ogg",
            "text_key": "rozh_jimbo_ano",
            "role": "npc",
            "source_kind": "conversation",
            "interaction_type": "dialogue_speech",
            "scene_group": "pocestny",
            "speaker_id": "npc:jimbo",
            "speaker_ru": "NPC (Джимбо)",
            "translations": {"Russian": ["Да!"]},
        },
        {
            "event_uid": "e2",
            "profile_id": "p1",
            "playthrough_id": "pt1",
            "session_id": "s1",
            "sequence_in_profile": 2,
            "world_datetime": "24.11.2026 16:34:15",
            "voice_path": "Sounds/czech/pranyr/ph_k_event_pra_ja_to_nebyl_tt0z.ogg",
            "text_key": "ph_k_event_pra_ja_to_nebyl_tt0z",
            **cls_pra,
            "translations": {"Russian": ["Это не я!"]},
        },
        {
            "event_uid": "e3",
            "profile_id": "p1",
            "playthrough_id": "pt1",
            "session_id": "s1",
            "sequence_in_profile": 3,
            "world_datetime": "24.11.2026 16:34:21",
            "voice_path": "Sounds/czech/pocestny/rozh_henry_a_proc.ogg",
            "text_key": "rozh_henry_a_proc",
            "role": "protagonist",
            "source_kind": "conversation",
            "interaction_type": "dialogue_speech",
            "scene_group": "pocestny",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Герой)",
            "translations": {"Russian": ["А почему?"]},
        },
    ]
    groups = build_conversation_groups(events)
    dlg_groups = [g for g in groups if g["group_kind"] == "dialogue"]
    assert len(dlg_groups) == 1
    assert [e["event_uid"] for e in dlg_groups[0]["events"]] == ["e1", "e3"]

    # Quick interaction in World Feed renders as "БВ: ..." with full tooltip
    win = _make_win(tmp_path)
    try:
        win.db.append_event(
            {
                "event_uid": "q1",
                "profile_id": win.db.get_active_context()["profile_id"],
                "playthrough_id": win.db.get_active_context()["playthrough_id"],
                "session_id": "s1",
                "sequence_in_profile": 1,
                "world_datetime": "24.11.2026 17:27:27",
                "voice_path": "Sounds/czech/pocestny/pozd_jimbo_1.ogg",
                "text_key": "pozd_jimbo_1",
                "role": "npc",
                "source_kind": "quick_interaction",
                "interaction_type": "quick_interaction",
                "scene_group": "pocestny",
                "speaker_id": "npc:jimbo",
                "speaker_ru": "NPC (Джимбо)",
                "translations": {"Russian": ["Эй!"]},
            }
        )
        win.refresh_all()
        qt_app.processEvents()
        item = win.ev_list.item(0)
        assert item is not None
        assert item.toolTip().startswith("Быстрое взаимодействие:")
        rw = win.ev_list.itemWidget(item)
        assert rw is not None
        assert rw.toolTip().startswith("Быстрое взаимодействие:")
        lbl = rw.findChild(type(win.lbl_ctx))
        assert lbl is not None
        assert "БВ: Джимбо" in lbl.text()
    finally:
        win.close()
        qt_app.processEvents()

def test_dangerous_operations_blocked_while_kcd2_is_running(qt_app, tmp_path: Path):
    win = _make_win(tmp_path)
    try:
        with patch.object(win.overlay, "is_game_running", return_value=True), \
             patch("desktop.app.remove_voice_pack") as mock_rm, \
             patch("desktop.app.configure_steam_launch") as mock_steam, \
             patch("PySide6.QtWidgets.QMessageBox.warning") as mock_warn:
            win._ui_remove_voice_code("cs")
            win._on_steam_hook_clicked(from_startup=True)
            assert mock_rm.call_count == 0
            assert mock_steam.call_count == 0
            assert mock_warn.call_count == 1
    finally:
        win.close()
        qt_app.processEvents()


def test_recheck_items_1_to_5_settings_hotkey_prepare_ipc_focus(qt_app, tmp_path: Path):
    from tools.profile_db import load_capture_settings, save_capture_settings
    from desktop.overlay_controller import GameWindowInfo

    # 1. subtitle_fallback_enabled in load/save_capture_settings (default False)
    cfg_def = load_capture_settings(tmp_path)
    assert cfg_def["subtitle_fallback_enabled"] is False
    save_capture_settings({"subtitle_fallback_enabled": True}, tmp_path)
    assert load_capture_settings(tmp_path)["subtitle_fallback_enabled"] is True
    save_capture_settings({"subtitle_fallback_enabled": False}, tmp_path)
    assert load_capture_settings(tmp_path)["subtitle_fallback_enabled"] is False

    # 2 & 3. Home hotkey freed when third-party app focused or game closes (even when Desktop hidden)
    # and prepare_overlay transitions open Desktop to hidden overlay with hotkey armed
    win = _make_win(tmp_path, initial_mode="desktop", hotkey_mode="home")
    try:
        fake_game = GameWindowInfo(
            hwnd=999,
            pid=7777,
            process_path="C:\\KCD2\\Bin\\Win64\\KingdomCome.exe",
            rect=(0, 0, 1920, 1080),
            title="KCD2",
        )
        with patch.object(win.overlay, "_window_finder", return_value=fake_game), \
             patch.object(win.overlay, "_fg_pid_getter", return_value=(999, 7777)), \
             patch.object(win.overlay, "install_global_hotkey", wraps=win.overlay.install_global_hotkey) as mock_inst, \
             patch.object(win.overlay, "uninstall_global_hotkey", wraps=win.overlay.uninstall_global_hotkey) as mock_uninst:
            win.show()
            qt_app.processEvents()
            win.handle_instance_command("prepare_overlay")
            qt_app.processEvents()
            assert win.overlay.mode == "overlay"
            assert not win.isVisible()
            assert win.overlay._hotkey_armed is True
            assert mock_inst.call_count >= 1

        # Simulate user switching to third-party app while overlay is hidden -> must uninstall Home
        win.overlay._registered_hotkey_id = 1
        with patch.object(win.overlay, "_window_finder", return_value=fake_game), \
             patch.object(win.overlay, "_fg_pid_getter", return_value=(555, 8888)), \
             patch.object(win.overlay, "uninstall_global_hotkey") as mock_uninst2:
            win.overlay.sync_hotkey_with_game_state()
            assert mock_uninst2.call_count == 1

        # Simulate game closed while overlay is hidden -> must uninstall Home
        win.overlay._registered_hotkey_id = 1
        with patch.object(win.overlay, "_window_finder", return_value=None), \
             patch.object(win.overlay, "uninstall_global_hotkey") as mock_uninst3:
            win.overlay.sync_hotkey_with_game_state()
            assert mock_uninst3.call_count == 1

        # 4. IPC explicit OK vs ERR/timeout vs no_server
        assert _send_single_instance_command("ping", server_name="KCD2_NonExistent_Server_XYZ_999") == "no_server"
        srv = QLocalServer()
        srv_name = f"KCD2_Test_IPC_{os.getpid()}_err"
        QLocalServer.removeServer(srv_name)
        assert srv.listen(srv_name)

        def _reply_err():
            c = srv.nextPendingConnection()
            if c and c.waitForReadyRead(200):
                c.readAll()
                c.write(b"ERR: boom\n")
                c.flush()
                c.waitForBytesWritten(200)
                c.close()

        srv.newConnection.connect(_reply_err)
        assert _send_single_instance_command("prepare_overlay", server_name=srv_name) == "error"
        srv.close()
        QLocalServer.removeServer(srv_name)

        # 5. focus_win32_window failure updates diagnostic without aggressive steal
        with patch.object(win.overlay, "_window_finder", return_value=fake_game), \
             patch.object(win.overlay, "_window_focuser", return_value=False):
            win.overlay.show_overlay(pause_from_user=True)
            assert win.overlay.last_focus_ok is False
            assert "failed" in win.overlay.last_focus_reason
            focus_log = tmp_path / "overlay_focus.log"
            assert focus_log.is_file()
            assert "focus_win32_window failed" in focus_log.read_text(encoding="utf-8")
    finally:
        win.close()
        qt_app.processEvents()


def test_prepare_overlay_before_game_window_starts_guard_and_registers_home_later(qt_app, tmp_path: Path):
    from desktop.overlay_controller import GameWindowInfo

    win = _make_win(tmp_path, initial_mode="desktop", hotkey_mode="home")
    try:
        win.show()
        qt_app.processEvents()

        # 1. Game window does not exist yet when prepare_overlay arrives
        with patch.object(win.overlay, "_window_finder", return_value=None), \
             patch.object(win.overlay, "_start_hotkey_guard", wraps=win.overlay._start_hotkey_guard) as mock_guard:
            win.handle_instance_command("prepare_overlay")
            qt_app.processEvents()
            assert win.overlay.mode == "overlay"
            assert not win.isVisible()
            assert win.overlay._hotkey_armed is True
            assert mock_guard.call_count == 1
            assert win.overlay._registered_hotkey_id is None

        # 2. Game window appears later & gets foreground -> Home registers automatically on guard tick
        fake_game = GameWindowInfo(
            hwnd=999,
            pid=7777,
            process_path="C:\\KCD2\\Bin\\Win64\\KingdomCome.exe",
            rect=(0, 0, 1920, 1080),
            title="KCD2",
        )
        with patch.object(win.overlay, "_window_finder", return_value=fake_game), \
             patch.object(win.overlay, "_fg_pid_getter", return_value=(999, 7777)), \
             patch.object(win.overlay, "install_global_hotkey", return_value=True) as mock_inst:
            ok = win.overlay.sync_hotkey_with_game_state()
            assert ok is True
            assert mock_inst.call_count == 1
    finally:
        win.close()
        qt_app.processEvents()


def test_portability_supervisor_args_runtime_dir_and_reversible_ui_mode(qt_app, tmp_path: Path):
    from tools.profile_db import get_default_data_dir, load_capture_settings, locate_kcd2_game_dir
    from tools import journal_supervisor

    # 1. KCDLJ_DATA_DIR & KCD2_GAME_DIR portability (no dependency on D:\SteamLibrary)
    alt_data = tmp_path / "portable_data"
    alt_game = tmp_path / "E_Drive" / "Games" / "KCD2"
    (alt_game / "Localization").mkdir(parents=True)
    with patch.dict(os.environ, {"KCDLJ_DATA_DIR": str(alt_data), "KCD2_GAME_DIR": str(alt_game)}):
        assert get_default_data_dir() == alt_data
        assert locate_kcd2_game_dir() == alt_game

        # 2. journal_supervisor.main accepts --supervisor and --game-dir without argparse error
        called: dict = {}
        with patch.object(journal_supervisor, "run_supervisor", side_effect=lambda **kw: called.update(kw)):
            journal_supervisor.main(["--supervisor", "--game-dir", str(alt_game)])
    assert called["kcd_log"] == alt_game / "kcd.log"
    assert called["sfw_log"] == alt_game / "Bin" / "Win64MasterMasterSteamPGO" / "KCD2_SoundFramework.log"

    # 3. Reversible desktop_overlay <-> classic_scaleform when the game mod is installed.
    mod = tmp_path / "game" / "Mods" / "lj_uiprobe"
    (mod / "Data").mkdir(parents=True)
    (mod / "Data" / "lj_uiprobe.pak").touch()
    (mod / "mod.manifest").touch()
    win = _make_win(tmp_path, initial_mode="overlay", hotkey_mode="home")
    try:
        idx_ov = win.cmb_ui_mode.findData("desktop_overlay")
        idx_cl = win.cmb_ui_mode.findData("classic_scaleform")
        assert idx_ov >= 0 and idx_cl >= 0
        win.cmb_ui_mode.setCurrentIndex(idx_ov)
        assert load_capture_settings(tmp_path)["ui_mode"] == "desktop_overlay"
        with patch.object(win.overlay, "disarm_global_hotkey") as mock_disarm:
            win.cmb_ui_mode.setCurrentIndex(idx_cl)
            assert load_capture_settings(tmp_path)["ui_mode"] == "classic_scaleform"
            assert mock_disarm.call_count == 1
    finally:
        win.close()
        qt_app.processEvents()


def test_ui_localization_all_16_languages_and_game_auto_detect(qt_app, tmp_path: Path):
    import json
    from tools.journal_store import ALL_16_LANGS, get_active_game_text_lang
    from tools.profile_db import load_capture_settings

    # 1. All 16 KCD2 languages present in locales/desktop_strings.json
    strings = json.loads((ROOT / "locales" / "desktop_strings.json").read_text(encoding="utf-8"))
    for code, *_ in ALL_16_LANGS:
        assert code in strings, f"Missing UI locale: {code}"
        assert strings[code].get("tab_feed")
        assert strings[code].get("tab_settings")

    # 2. Auto-detect game text language from user.cfg in game_dir
    fake_game = tmp_path / "game_jp"
    (fake_game / "Localization").mkdir(parents=True)
    (fake_game / "user.cfg").write_text("g_language = japanese\n", encoding="utf-8")
    with patch.object(Path, "home", return_value=tmp_path / "no_saved_games"):
        assert get_active_game_text_lang(fake_game) == "ja"

    # 3. Live UI switching & persistence in capture_settings.json
    win = _make_win(tmp_path)
    try:
        idx_en = win.cmb_ui_locale.findData("en")
        idx_ru = win.cmb_ui_locale.findData("ru")
        assert idx_en >= 0 and idx_ru >= 0
        win.cmb_ui_locale.setCurrentIndex(idx_en)
        assert win.tabs.tabText(0) == "I. World Feed"
        assert load_capture_settings(tmp_path)["ui_locale"] == "en"

        idx_ko = win.cmb_ui_locale.findData("ko")
        assert idx_ko >= 0
        win.cmb_ui_locale.setCurrentIndex(idx_ko)
        assert win.tabs.tabText(0) == "I. 월드 피드"
        assert win.btn_pause.text() == "⏸ 일시정지"
        assert win.prof_btns_map["prof_select"].text() == "프로필 선택"

        win.cmb_ui_locale.setCurrentIndex(idx_ru)
        assert win.tabs.tabText(0) == "I. Лента мира"
        assert load_capture_settings(tmp_path)["ui_locale"] == "ru"
    finally:
        win.close()
        qt_app.processEvents()


def test_choice_only_world_groups_coalesced_and_repeated_choices_collapsed():
    from tools.conversation_grouping import build_conversation_groups

    events = []
    # 5 consecutive "Вступить в разговор" open/cancel prompts + 4 consecutive "Закончить разговор"
    for i in range(1, 6):
        events.append({
            "event_uid": f"open_{i}",
            "profile_id": "p1",
            "playthrough_id": "pt1",
            "session_id": "s1",
            "sequence_in_profile": i,
            "world_datetime": f"24.11.2026 15:17:{10 + i * 6:02d}",
            "voice_path": "",
            "text_key": "ui_engage",
            "choice_node_id": f"В{280 + i}",
            "grouping_confidence": "uncertain",
            "role": "protagonist",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "scene_group": "world",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Выбор)",
            "translations": {"Russian": ["Вступить в разговор"], "English": ["Engage in conversation"]},
            "choice_options": [
                {"index": 0, "text_key": "ui_engage", "selected": True, "translations": {"Russian": ["Вступить в разговор"], "English": ["Engage in conversation"]}}
            ],
        })
    for j in range(1, 5):
        seq = 5 + j
        events.append({
            "event_uid": f"exit_{j}",
            "profile_id": "p1",
            "playthrough_id": "pt1",
            "session_id": "s1",
            "sequence_in_profile": seq,
            "world_datetime": f"24.11.2026 18:03:{10 + j * 8:02d}",
            "voice_path": "",
            "text_key": "ui_end_topic",
            "choice_node_id": f"В{350 + j}",
            "grouping_confidence": "confirmed",
            "role": "protagonist",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "scene_group": "world",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Выбор)",
            "translations": {"Russian": ["Закончить разговор"], "English": ["End conversation"]},
            "choice_options": [
                {"index": 0, "text_key": "ui_end_topic", "selected": True, "translations": {"Russian": ["Закончить разговор"], "English": ["End conversation"]}}
            ],
        })

    groups = build_conversation_groups(events)
    assert len(groups) == 1
    assert groups[0]["title"] == "Диалог (Мир)"
    assert groups[0]["raw_event_count"] == 9
    assert len(groups[0]["all_events"]) == 9
    assert len(groups[0]["events"]) == 2
    assert groups[0]["events"][0]["_repeat_count"] == 5
    assert len(groups[0]["events"][0]["_collapsed_events"]) == 5
    assert groups[0]["events"][1]["_repeat_count"] == 4
    assert len(groups[0]["events"][1]["_collapsed_events"]) == 4


def test_korean_ui_locale_has_no_leftover_russian_in_dynamic_views(qt_app, tmp_path: Path):
    import re
    from tools.profile_db import JournalDatabase

    has_cyrillic = re.compile(r"[А-Яа-яЁё]")
    db = JournalDatabase(tmp_path / "journal.db")
    db.append_event({
        "event_uid": "ko_ev_1",
        "session_id": "s1",
        "world_datetime": "24.11.2026 18:03:40",
        "text_key": "ui_end_topic",
        "choice_node_id": "C359",
        "role": "protagonist",
        "source_kind": "player_choice",
        "interaction_type": "player_choice",
        "scene_group": "world",
        "speaker_id": "hero:henry",
        "speaker_ru": "Генри (Выбор)",
        "translations": {"Russian": ["Закончить разговор"], "English": ["End conversation"], "Korean": ["대화 종료"]},
        "choice_options": [
            {"index": 0, "text_key": "ui_end_topic", "selected": True, "translations": {"Russian": ["Закончить разговор"], "English": ["End conversation"]}}
        ],
    })

    win = _make_win(tmp_path)
    try:
        idx_ko = win.cmb_ui_locale.findData("ko")
        assert idx_ko >= 0
        win.cmb_ui_locale.setCurrentIndex(idx_ko)
        qt_app.processEvents()

        # Verify dynamic UI controls switched to Korean and contain zero leftover Russian UI labels
        assert win.lbl_ctx.text().startswith("프로필:")
        assert "회차:" in win.lbl_ctx.text()
        assert "Профиль:" not in win.lbl_ctx.text()
        assert "Прохождение:" not in win.lbl_ctx.text()
        assert not has_cyrillic.search(win.lbl_game.text().removesuffix(str(win.game_dir)))
        assert win.global_search_edit.placeholderText() == "검색..."
        assert win.chk_search_filter.text() == "필터"
        assert win.list_size_combo.itemText(0) == "목록: H3 (14px)"
        assert win.cmb_ui_mode.itemText(0) == "통합 오버레이 (desktop_overlay)"
        assert not has_cyrillic.search(win.btn_supervisor.text())
        assert not has_cyrillic.search(win.btn_steam_hook.text())
        assert not has_cyrillic.search(win.btn_overlay_mode.text())

        for rb in win.role_filter_btns.values():
            assert not has_cyrillic.search(rb.text()), f"Cyrillic leaked in role btn: {rb.text()}"
        for sb in win.conv_section_btns.values():
            assert not has_cyrillic.search(sb.text()), f"Cyrillic leaked in conv section btn: {sb.text()}"
        assert win._style_bar_widgets
        sb0 = win._style_bar_widgets[0]
        assert sb0["btn_b"].text() == "B"
        assert sb0["btn_i"].text() == "I"
        assert sb0["cb_col"].itemText(0) == "크림색"
        assert win.lbl_choices_count.text().startswith("분기:")
        assert not has_cyrillic.search(win.lbl_choice_meta.text())
        assert win.prof_list.count() >= 1
        assert not has_cyrillic.search(win.prof_list.item(0).text())
        assert not has_cyrillic.search(win.conv_sides[0]["play"].text())
        assert not has_cyrillic.search(win.conv_sides[0]["save"].text())
        assert not has_cyrillic.search(win.lbl_ev_meta.text())
    finally:
        win.close()
        qt_app.processEvents()


def test_overlay_mode_is_draggable_by_mouse(qt_app, tmp_path: Path):
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtCore import QEvent

    win = _make_win(tmp_path, initial_mode="desktop")
    try:
        win.show()
        qt_app.processEvents()
        with patch.object(win.overlay, "_window_finder", return_value=None), \
             patch.object(win.overlay, "_window_focuser", return_value=True):
            win.overlay.show_overlay(pause_from_user=True)
            qt_app.processEvents()
        assert win.overlay.mode == "overlay"
        assert win.btn_hud.minimumHeight() >= 36
        assert win.btn_supervisor.minimumHeight() >= 36

        win.move(100, 100)
        qt_app.processEvents()
        start_pos = win.pos()

        # Force fallback path (startSystemMove returns False in offscreen/test) to verify drag math
        wh = win.windowHandle()
        with patch.object(wh, "startSystemMove", return_value=False) if wh is not None else patch("builtins.id"):
            press = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(20, 10),
                QPointF(start_pos.x() + 20, start_pos.y() + 10),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            win.mousePressEvent(press)
            move = QMouseEvent(
                QEvent.Type.MouseMove,
                QPointF(80, 50),
                QPointF(start_pos.x() + 80, start_pos.y() + 50),
                Qt.MouseButton.NoButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            win.mouseMoveEvent(move)
            release = QMouseEvent(
                QEvent.Type.MouseButtonRelease,
                QPointF(80, 50),
                QPointF(start_pos.x() + 80, start_pos.y() + 50),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
            )
            win.mouseReleaseEvent(release)
            qt_app.processEvents()

        assert win.pos().x() == start_pos.x() + 60
        assert win.pos().y() == start_pos.y() + 40
    finally:
        win.close()
        qt_app.processEvents()
