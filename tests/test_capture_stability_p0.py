import json
from pathlib import Path
import sqlite3
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from journal_store import JournalStore
from journal_supervisor import ingest_voice_batch
from profile_db import JournalDatabase
from speaklog_capture import SpeakLogCapture


def speech(time="01.100", key="repeated", path=None):
    path = path or f"open_world/bark_test/{key}"
    return (
        f"[2026-11-23 20:00:{time}] [INFO] :: SpeakLog: Localization/dialog/{path} "
        f"key '{key}' volume '80' (speaker 0x123)\n"
    ).encode()


def store_at(tmp_path):
    return JournalStore(
        history_path=tmp_path / "history.jsonl", vocab_path=tmp_path / "vocabulary.json",
        seed_path=tmp_path / "no_seed.jsonl", game_dir=tmp_path / "game",
    )


def setup_capture(tmp_path):
    log, cp = tmp_path / "speak.log", tmp_path / "checkpoint.json"
    db = JournalDatabase(tmp_path / "journal.db")
    return log, cp, db, db.get_active_context()


def ingest(cursor, store, db, context):
    return ingest_voice_batch(cursor, store, db, context, True, lambda _: ("Russian",))


def test_real_occurrences_include_two_identical_log_records(tmp_path):
    log, cp, db, context = setup_capture(tmp_path)
    log.write_bytes(speech() * 2 + speech("02.100"))
    store = store_at(tmp_path)
    assert len(ingest(SpeakLogCapture(log, cp), store, db, context)[0]) == 3
    rows = db.get_events()
    assert [row["text_key"] for row in rows] == ["repeated"] * 3
    assert len({row["event_uid"] for row in rows}) == 3


def test_replay_after_commit_before_checkpoint_keeps_uid_and_scope(tmp_path, monkeypatch):
    log, cp, db, context = setup_capture(tmp_path)
    log.write_bytes(speech())
    cursor = SpeakLogCapture(log, cp)

    def fail_ack():
        raise OSError("simulated interruption after commit")

    monkeypatch.setattr(cursor, "acknowledge", fail_ack)
    with pytest.raises(OSError, match="after commit"):
        ingest(cursor, store_at(tmp_path), db, context)
    state = json.loads(cp.read_text(encoding="utf8"))
    assert state["offset"] == 0
    assert state["pending"]["end"] == len(speech())
    first_uid = db.get_events()[0]["event_uid"]
    # Exercise SQLite idempotence even when the optional history is unavailable.
    (tmp_path / "history.jsonl").unlink()
    other = db.create_profile("Other")
    ingest(SpeakLogCapture(log, cp), store_at(tmp_path), db, other)
    assert db.get_events(other["profile_id"], other["playthrough_id"]) == []
    original = db.get_events(context["profile_id"], context["playthrough_id"])
    assert [(e["event_uid"], e["session_id"]) for e in original] == [(first_uid, context["session_id"])]
    assert json.loads(cp.read_text(encoding="utf8"))["offset"] == len(speech())


def test_uncommitted_record_is_not_mirrored_or_acknowledged(tmp_path, monkeypatch):
    log, cp, db, context = setup_capture(tmp_path)
    log.write_bytes(speech() + speech("02.100", "second"))
    previous = db.append_event

    def fail_second(ev, **kwargs):
        if ev["text_key"] == "second":
            raise sqlite3.OperationalError("database is locked")
        return previous(ev, **kwargs)

    monkeypatch.setattr(db, "append_event", fail_second)
    assert len(ingest(SpeakLogCapture(log, cp), store_at(tmp_path), db, context)[0]) == 1
    assert json.loads(cp.read_text(encoding="utf8"))["offset"] == 0
    assert [e["text_key"] for e in store_at(tmp_path).events] == ["repeated"]
    monkeypatch.setattr(db, "append_event", previous)
    other = db.create_profile("Other")
    assert len(ingest(SpeakLogCapture(log, cp), store_at(tmp_path), db, other)[0]) == 1
    assert [e["text_key"] for e in db.get_events(context["profile_id"])] == ["repeated", "second"]
    assert db.get_events(other["profile_id"]) == []


def test_partial_record_commits_only_when_completed(tmp_path):
    log, cp, db, context = setup_capture(tmp_path)
    data = speech()
    log.write_bytes(data + data[:-8])
    ingest(SpeakLogCapture(log, cp), store_at(tmp_path), db, context)
    assert json.loads(cp.read_text(encoding="utf8"))["offset"] == len(data)
    assert ingest(SpeakLogCapture(log, cp), store_at(tmp_path), db, context) is None
    with log.open("ab") as stream:
        stream.write(data[-8:])
    ingest(SpeakLogCapture(log, cp), store_at(tmp_path), db, context)
    assert len(db.get_events()) == 2


def test_rotation_drains_retained_old_log_and_truncation_resets_cursor(tmp_path):
    log, cp, db, context = setup_capture(tmp_path)
    log.write_bytes(speech())
    ingest(SpeakLogCapture(log, cp), store_at(tmp_path), db, context)
    with log.open("ab") as stream:
        stream.write(speech("02.100", "old_tail"))
    log.rename(log.with_suffix(".log.1"))
    log.write_bytes(speech("03.100", "new_head"))
    cursor = SpeakLogCapture(log, cp)
    store = store_at(tmp_path)
    ingest(cursor, store, db, context)
    ingest(cursor, store, db, context)
    # Regrow beyond the previous cursor while keeping the same file identity.
    log.write_bytes(speech("04.100", "truncated") * 2)
    ingest(SpeakLogCapture(log, cp), store_at(tmp_path), db, context)
    assert [e["text_key"] for e in db.get_events()] == [
        "repeated", "old_tail", "new_head", "truncated", "truncated",
    ]


def test_hud_update_enriches_the_only_voice_row(tmp_path):
    log, cp, db, context = setup_capture(tmp_path)
    log.write_bytes(speech(key="key_unknown", path="kutnohorsko/unknown/key_unknown"))
    ingest(SpeakLogCapture(log, cp), store_at(tmp_path), db, context)
    uid = db.get_events()[0]["event_uid"]
    db.apply_subtitle_speaker("NPC P0", "@key_unknown", is_player=False)
    db.apply_subtitle_speaker("NPC P0", "@key_unknown", is_player=False)
    rows = db.get_events()
    assert len(rows) == 1 and rows[0]["event_uid"] == uid
    assert rows[0]["speaker_origin"] == "subtitle_ui"


def test_desktop_groups_jimbo_aliases_by_id_and_keeps_distinct_scenes(tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from desktop.app import MainWindow

    app = QApplication.instance() or QApplication([])
    db = JournalDatabase(tmp_path / "journal.db")
    for index, (identity, name, scene) in enumerate((
        ("npc:jimbo", "NPC (Джимбо)", "scene-a"),
        ("npc:jimbo", "NPC (jimbo)", "scene-b"),
        ("npc:other", "NPC (Джимбо)", "scene-c"),
    )):
        common = {"source_kind": "conversation", "scene_group": "pocestny",
                  "dialogue_session_id": scene,
                  "world_datetime": f"23.11.2026 21:02:{index:02d}"}
        db.append_event({**common, "event_uid": f"hero-{index}", "role": "protagonist",
                         "speaker_id": "hero:henry", "speaker_ru": "Генри (Герой)",
                         "speaker_origin": "subtitle_ui", "text_key": f"rozh_henry_line_{index}"})
        db.append_event({**common, "event_uid": f"npc-{index}", "role": "npc",
                         "speaker_id": identity, "speaker_ru": name,
                         "speaker_origin": "subtitle_ui" if index != 1 else "key_hint",
                         "text_key": f"rozh_jimbo_line_{index}",
                         "voice_path": f"Localization/dialog/random_events/pocestny/amon_rozh_jimbo_line_{index}"})
    window = MainWindow(db_path=tmp_path / "journal.db", migrate_legacy=False)
    try:
        assert window.conv_list.topLevelItemCount() == 2
        buckets = {
            item.data(0, Qt.ItemDataRole.UserRole + 2): item
            for item in (window.conv_list.topLevelItem(i) for i in range(2))
        }
        assert buckets["npc:jimbo"].text(0).startswith("Джимбо")
        assert buckets["npc:jimbo"].childCount() == 2
        assert buckets["npc:other"].childCount() == 1
        shown = window._format_speaker_for_display({"speaker_id": "npc:jimbo",
                                                     "speaker_ru": "NPC (jimbo)", "role": "npc"})
        assert shown == "Джимбо"
    finally:
        window.close()
        app.processEvents()


def test_sync_game_lua_state_skips_unchanged_and_desktop_incremental_keeps_selection(tmp_path, monkeypatch):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    from desktop.app import MainWindow
    from journal_supervisor import sync_game_lua_state

    game_dir = tmp_path / "game"
    (game_dir / "Localization").mkdir(parents=True)
    from profile_db import save_capture_settings
    save_capture_settings({"ui_mode": "classic_scaleform"}, tmp_path)
    db = JournalDatabase(tmp_path / "journal.db")
    db.append_event({
        "event_uid": "ev-sel-1",
        "world_datetime": "23.11.2026 21:05:00",
        "source_kind": "conversation",
        "scene_group": "pocestny",
        "dialogue_session_id": "s1",
        "role": "npc",
        "speaker_id": "npc:jimbo",
        "speaker_ru": "NPC (Джимбо)",
        "text_key": "k_1",
        "translations": {"Russian": ["Привет"], "Czech": ["Ahoj"], "English": ["Hello"]},
    })
    assert sync_game_lua_state(db, game_dir) is True
    xml_target = game_dir / "Mods" / "lj_uiprobe" / "Data" / "lj_live_events.xml"
    mtime_before = xml_target.stat().st_mtime_ns
    assert sync_game_lua_state(db, game_dir) is True
    assert xml_target.stat().st_mtime_ns == mtime_before

    app = QApplication.instance() or QApplication([])
    win = MainWindow(db_path=tmp_path / "journal.db", game_dir=None, migrate_legacy=False)
    try:
        assert win.ev_list.count() >= 1
        win.ev_list.setCurrentRow(win.ev_list.count() - 1)
        selected_data = win.ev_list.currentItem().data(Qt.ItemDataRole.UserRole)
        selected_key = selected_data.get("event_uid") or selected_data.get("_group_key")
        assert selected_key

        called = {"voices": 0, "lua": 0}
        monkeypatch.setattr(win, "_refresh_voices", lambda: called.__setitem__("voices", called["voices"] + 1))
        monkeypatch.setattr(win, "_sync_game_lua", lambda: called.__setitem__("lua", called["lua"] + 1))

        db.append_event({
            "event_uid": "ev-sel-2",
            "world_datetime": "23.11.2026 21:05:05",
            "source_kind": "conversation",
            "scene_group": "pocestny",
            "dialogue_session_id": "s1",
            "role": "protagonist",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Герой)",
            "text_key": "k_2",
            "translations": {"Russian": ["Здравствуй"], "Czech": ["Nazdar"], "English": ["Hi"]},
        })
        win.refresh_all(full=False)
        assert called == {"voices": 0, "lua": 0}
        cur_data = win.ev_list.currentItem().data(Qt.ItemDataRole.UserRole)
        assert (cur_data.get("event_uid") or cur_data.get("_group_key")) == selected_key
    finally:
        win.close()
        app.processEvents()


def test_write_if_changed_concurrent_and_self_heals_external_corruption(tmp_path):
    import threading
    from journal_supervisor import _write_if_changed, sync_game_lua_state

    target = tmp_path / "concurrent.xml"
    errors: list[Exception] = []

    def writer(tid: int) -> None:
        try:
            for step in range(25):
                ok = _write_if_changed(target, f"<events tid='{tid}' step='{step}'/>")
                assert ok is True
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=(i,)) for i in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert errors == []

    from profile_db import save_capture_settings
    save_capture_settings({"ui_mode": "classic_scaleform"}, tmp_path)
    assert target.is_file()

    # P1-B: External corruption must be detected and healed on next sync_game_lua_state
    game_dir = tmp_path / "game"
    (game_dir / "Localization").mkdir(parents=True)
    from profile_db import save_capture_settings
    save_capture_settings({"ui_mode": "classic_scaleform"}, tmp_path)
    db = JournalDatabase(tmp_path / "journal.db")
    db.append_event({
        "event_uid": "ev-heal-1",
        "world_datetime": "23.11.2026 21:10:00",
        "source_kind": "conversation",
        "role": "npc",
        "speaker_ru": "NPC (Джимбо)",
        "text_key": "k_heal",
        "translations": {"Russian": ["Тест"]},
    })
    assert sync_game_lua_state(db, game_dir) is True
    xml_target = game_dir / "Mods" / "lj_uiprobe" / "Data" / "lj_live_events.xml"
    xml_target.write_text("CORRUPTED", encoding="utf-8")
    assert sync_game_lua_state(db, game_dir) is True
    assert "k_heal" in xml_target.read_text(encoding="utf-8")


def test_game_sync_scheduler_retries_after_failure_without_new_event(capsys):
    import time
    from journal_supervisor import GameSyncScheduler

    attempts = {"n": 0}

    def flaky_sync() -> bool:
        attempts["n"] += 1
        if attempts["n"] == 1:
            return False
        if attempts["n"] == 2:
            raise OSError("simulated transient lock")
        return True

    sched = GameSyncScheduler(flaky_sync, initial_backoff=0.02, max_backoff=0.05)
    try:
        sched.schedule()
        deadline = time.monotonic() + 2.0
        while sched.successes < 1 and time.monotonic() < deadline:
            time.sleep(0.02)
        assert sched.successes == 1
        assert sched.failures == 2
        assert attempts["n"] == 3
        out = capsys.readouterr().out
        assert "SUPERVISOR_GAME_SYNC_RETRY" in out
    finally:
        sched.stop()


def test_backup_user_database_with_wal_and_integrity_check(tmp_path):
    from profile_db import backup_user_database

    db_path = tmp_path / "user_journal.db"
    db = JournalDatabase(db_path)
    db.append_event({
        "event_uid": "ev-bkp-1",
        "world_datetime": "23.11.2026 21:20:00",
        "source_kind": "conversation",
        "role": "npc",
        "speaker_ru": "NPC (Джимбо)",
        "text_key": "k_bkp",
        "translations": {"Russian": ["Проверка бэкапа"]},
    })
    backup_path = tmp_path / "backups" / "user_journal_backup.db"
    res = backup_user_database(db_path, backup_path)
    assert res["integrity"] == "ok"
    assert res["events"] == 1
    restored = JournalDatabase(backup_path)
    assert [e["event_uid"] for e in restored.get_events()] == ["ev-bkp-1"]


def test_desktop_active_records_jsonl_defers_to_running_supervisor_on_default_db(tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    import desktop.app as desktop_app

    app = QApplication.instance() or QApplication([])
    db_path = tmp_path / "journal.db"
    db = JournalDatabase(db_path)
    db.append_event({"event_uid": "ev-act-1", "world_datetime": "23.11.2026 21:30:00", "text_key": "k_act"})
    win = desktop_app.MainWindow(db_path=db_path, game_dir=None, migrate_legacy=False)
    try:
        sentinel = tmp_path / "active_records.jsonl"
        win.records_jsonl = sentinel
        sentinel.write_text("SUPERVISOR_OWNS_THIS\n", encoding="utf-8")
        monkeypatch.setattr(desktop_app, "get_default_data_dir", lambda: tmp_path)
        monkeypatch.setattr(win, "_is_supervisor_running", lambda: True)
        win._write_active_records_jsonl()
        assert sentinel.read_text(encoding="utf-8") == "SUPERVISOR_OWNS_THIS\n"

        # When Supervisor is not running, Desktop writes atomically without leaving a .tmp file
        monkeypatch.setattr(win, "_is_supervisor_running", lambda: False)
        win._write_active_records_jsonl()
        assert "ev-act-1" in sentinel.read_text(encoding="utf-8")
        assert not sentinel.with_suffix(".tmp").exists()
    finally:
        win.close()
        app.processEvents()


def test_vocabulary_remains_in_active_records_after_clearing_profile_dialogs(tmp_path):
    from PySide6.QtWidgets import QApplication
    import desktop.app as desktop_app

    app = QApplication.instance() or QApplication([])
    db_path = tmp_path / "journal.db"
    db = JournalDatabase(db_path)
    ctx = db.get_active_context()
    db.append_event({
        "event_uid": "ev-vocab-keep-1",
        "world_datetime": "24.11.2026 04:55:00",
        "source_kind": "conversation",
        "role": "npc",
        "speaker_ru": "NPC (Солдат)",
        "text_key": "soldat_peknej_den",
        "voice_path": "Localization/dialog/kutnohorsko/soldat_peknej_den",
        "translations": {"Czech": ["Pěknej den, vojáčku!"], "Russian": ["Здрав будь, солдатик!"]},
    })
    ev = db.get_events(ctx["profile_id"], ctx["playthrough_id"])[0]
    db.save_vocabulary_card(
        event_uid=ev["event_uid"],
        sequence_in_profile=ev["sequence_in_profile"],
        text_key=ev["text_key"],
        selected_text="Pěknej den, vojáčku!",
        source_lang="cs",
        translations=ev["translations"],
    )
    res = db.clear_profile_dialogs(ctx["profile_id"], confirm=True)
    assert res["ok"] is True
    assert db.get_events(ctx["profile_id"], ctx["playthrough_id"]) == []

    win = desktop_app.MainWindow(db_path=db_path, game_dir=None, migrate_legacy=False)
    try:
        rows = [json.loads(ln) for ln in win.records_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(rows) == 1
        assert rows[0]["event_uid"] == "ev-vocab-keep-1"
        assert rows[0]["voice_path"] == "Localization/dialog/kutnohorsko/soldat_peknej_den"
    finally:
        win.close()
        app.processEvents()


def test_rereading_same_file_after_checkpoint_reset_deduplicates_event_uid(tmp_path):
    log, cp, db, context = setup_capture(tmp_path)
    log.write_bytes(speech("01.000", "same_line_key") + speech("02.000", "second_line_key"))
    store = store_at(tmp_path)
    ingest(SpeakLogCapture(log, cp), store, db, context)
    assert len(db.get_events()) == 2

    # Resetting checkpoint and re-reading the identical file must yield identical event_uid -> no duplicates.
    cp.unlink()
    ingest(SpeakLogCapture(log, cp, start_at_eof=False), store, db, context)
    rows = db.get_events()
    assert len(rows) == 2
    assert [r["text_key"] for r in rows] == ["same_line_key", "second_line_key"]


def test_groups_cache_invalidates_on_speaker_rename_split_and_merge(tmp_path):
    from PySide6.QtWidgets import QApplication
    import desktop.app as desktop_app

    app = QApplication.instance() or QApplication([])
    db_path = tmp_path / "journal.db"
    db = JournalDatabase(db_path)
    ctx = db.get_active_context()
    for idx in range(1, 5):
        db.append_event({
            "event_uid": f"ev_cache_{idx}",
            "world_datetime": f"25.11.2026 10:00:0{idx}",
            "source_kind": "conversation",
            "role": "npc",
            "speaker_ru": "Первый НПС",
            "text_key": f"k_cache_{idx}",
            "voice_path": f"Localization/dialog/kutnohorsko/npc1/k_cache_{idx}",
            "translations": {"Russian": [f"Реплика {idx}"], "English": [f"Line {idx}"]},
        })

    win = desktop_app.MainWindow(db_path=db_path, game_dir=None, migrate_legacy=False)
    try:
        win.refresh_all(full=False)
        ov0 = db.list_group_overrides(ctx["profile_id"], ctx["playthrough_id"])
        g0 = win._build_groups_cached(win.events, overrides=ov0)
        assert len(g0) == 1
        gid0 = g0[0]["conversation_group_id"]

        # 1. Change character name in DB (history_generation bumps, count/UIDs stay identical)
        db.apply_subtitle_speaker("Новое Имя НПС", "@k_cache_1", is_player=False)
        win.refresh_all(full=False)
        g1 = win._build_groups_cached(win.events, overrides=ov0)
        assert "Новое Имя НПС" in g1[0]["title"]

        # 2. Rename dialogue via group_override
        db.add_group_override("rename", gid0, {"title": "Переименованная беседа"}, profile_id=ctx["profile_id"], playthrough_id=ctx["playthrough_id"])
        ov2 = db.list_group_overrides(ctx["profile_id"], ctx["playthrough_id"])
        win.refresh_all(full=False)
        g2 = win._build_groups_cached(win.events, overrides=ov2)
        assert g2[0]["title"] == "Переименованная беседа"

        # 3. Split dialogue at ev_cache_3
        db.add_group_override("split", "ev_cache_3", {}, profile_id=ctx["profile_id"], playthrough_id=ctx["playthrough_id"])
        ov3 = db.list_group_overrides(ctx["profile_id"], ctx["playthrough_id"])
        win.refresh_all(full=False)
        g3 = win._build_groups_cached(win.events, overrides=ov3)
        assert len(g3) == 2

        # 4. Merge the two split groups back together
        gid_a = g3[0]["conversation_group_id"]
        gid_b = g3[1]["conversation_group_id"]
        db.add_group_override("merge", gid_a, {"source_group_id": gid_b}, profile_id=ctx["profile_id"], playthrough_id=ctx["playthrough_id"])
        ov4 = db.list_group_overrides(ctx["profile_id"], ctx["playthrough_id"])
        win.refresh_all(full=False)
        g4 = win._build_groups_cached(win.events, overrides=ov4)
        assert len(g4) == 1
    finally:
        win.close()
        app.processEvents()


def test_audio_worker_handles_corrupt_pak_gracefully(tmp_path):
    import os
    import subprocess
    import sys

    game = tmp_path / "game"
    loc = game / "Localization"
    loc.mkdir(parents=True)
    (loc / "english-part0.pak").write_bytes(b"CORRUPT_NOT_A_ZIP")
    rec = tmp_path / "rec.jsonl"
    rec.write_text(json.dumps({"sequence_in_profile": 1, "voice_path": "Localization/dialog/a/b"}) + "\n", encoding="utf-8")

    env = os.environ.copy()
    env.update(KCD2_GAME_DIR=str(game), KCDLJ_DATA_DIR=str(tmp_path / "data"), KCDLJ_STRICT_TEST_ISOLATION="1")
    worker = Path(__file__).resolve().parents[1] / "experiments" / "04-player-controls" / "audio_worker.py"
    proc = subprocess.run(
        [sys.executable, str(worker)],
        input=(
            json.dumps({"command": "load", "sequence": 1, "language": "english", "records": str(rec)}) + "\n"
            + json.dumps({"command": "quit"}) + "\n"
        ),
        text=True,
        capture_output=True,
        env=env,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 2
    assert lines[0]["ok"] is False
    assert lines[1]["state"] == "closed"
