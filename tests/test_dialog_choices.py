"""Regression tests for dialogue choice capture, translation, grouping, and III. Выбор диалога tab."""
from __future__ import annotations

import os
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "desktop"))

from profile_db import JournalDatabase  # noqa: E402
from journal_store import JournalStore  # noqa: E402


def _make_loc_pak(loc_dir: Path, lang_xml: str, rows: list[tuple[str, str]]) -> None:
    loc_dir.mkdir(parents=True, exist_ok=True)
    xml_body = ["<Table>"]
    for k, v in rows:
        xml_body.append(f"<Row><Cell>{k}</Cell><Cell>{v}</Cell></Row>")
    xml_body.append("</Table>")
    with zipfile.ZipFile(loc_dir / f"{lang_xml}_xml.pak", "w") as zf:
        zf.writestr("text_ui_dialog.xml", "\n".join(xml_body))


def test_choice_numbering_linking_grouping_and_translations(tmp_path: Path):
    loc = tmp_path / "Localization"
    _make_loc_pak(loc, "Russian", [("dlg_key_1", "Где здесь кузница?"), ("dlg_key_2", "Мне пора идти.")])
    _make_loc_pak(loc, "Czech", [("dlg_key_1", "Kde je tady kovárna?"), ("dlg_key_2", "Už musím jít.")])
    _make_loc_pak(loc, "English", [("dlg_key_1", "Where is the smithy?"), ("dlg_key_2", "I must go now.")])

    store = JournalStore(
        history_path=tmp_path / "h.jsonl",
        vocab_path=tmp_path / "v.json",
        game_dir=tmp_path,
    )
    tkey, sel_tr, opts = store.resolve_choice_options(
        ["Где здесь кузница?", "Мне пора идти."],
        selected_idx=0,
        loc_dir=loc,
        game_lang_xml="Russian",
    )
    assert tkey == "dlg_key_1"
    assert sel_tr["Czech"] == ["Kde je tady kovárna?"]
    assert sel_tr["English"] == ["Where is the smithy?"]
    assert len(opts) == 2 and opts[0]["selected"] is True and opts[1]["selected"] is False

    db = JournalDatabase(tmp_path / "journal.db")
    ch = db.append_event({
        "event_uid": "ch_1",
        "world_datetime": "23.11.2026 16:30:00",
        "interaction_type": "player_choice",
        "source_kind": "player_choice",
        "role": "protagonist",
        "speaker_ru": "Генри (Выбор)",
        "text_key": tkey,
        "translations": sel_tr,
        "choice_options": opts,
    })
    assert ch["choice_node_id"] == "В1"

    db.append_event({
        "event_uid": "ev_npc_1",
        "world_datetime": "23.11.2026 16:30:02",
        "interaction_type": "dialogue_speech",
        "source_kind": "conversation",
        "role": "npc",
        "speaker_ru": "NPC (Кузнец)",
        "scene_group": "kutnohorsko/smithy",
        "translations": {"Russian": ["Прямо по улице."], "Czech": ["Rovně po ulici."]},
    })
    assert db.link_pending_choice_to_event("ev_npc_1") == 1

    groups = db.get_conversation_groups()
    assert len(groups) == 1
    evs = groups[0]["events"]
    assert [e["event_uid"] for e in evs] == ["ch_1", "ev_npc_1"]
    assert evs[0]["choice_node_id"] == "В1"


def test_desktop_choices_tab_before_vocab_and_collapsible(tmp_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    import app as desktop_app

    qt_app = QApplication.instance() or QApplication([])
    db = JournalDatabase(tmp_path / "journal.db")
    db.append_event({
        "event_uid": "ch_1",
        "world_datetime": "23.11.2026 16:30:00",
        "interaction_type": "player_choice",
        "source_kind": "player_choice",
        "role": "protagonist",
        "speaker_ru": "Генри (Выбор)",
        "text_key": "dlg_key_1",
        "translations": {"Russian": ["Где кузница?"], "Czech": ["Kde je kovárna?"], "English": ["Where is the smithy?"]},
        "choice_options": [
            {"index": 0, "text_key": "dlg_key_1", "selected": True, "translations": {"Russian": ["Где кузница?"], "Czech": ["Kde je kovárna?"], "English": ["Where is the smithy?"]}},
            {"index": 1, "text_key": "dlg_key_2", "selected": False, "translations": {"Russian": ["Пора идти."], "Czech": ["Musím jít."], "English": ["I must go."]}},
        ],
    })
    db.append_event({
        "event_uid": "ev_npc_1",
        "world_datetime": "23.11.2026 16:30:02",
        "interaction_type": "dialogue_speech",
        "source_kind": "conversation",
        "role": "npc",
        "speaker_ru": "NPC (Кузнец)",
        "translations": {"Russian": ["Вон там."]},
    })
    db.link_pending_choice_to_event("ev_npc_1")

    win = desktop_app.MainWindow(db_path=tmp_path / "journal.db", game_dir=None, migrate_legacy=False)
    try:
        titles = [win.tabs.tabText(i) for i in range(win.tabs.count())]
        assert titles[2] == "III. Выбор диалога"
        assert titles[3] == "IV. Словарь"
        assert hasattr(win, "btn_supervisor")
        assert "Супервизор" in win.btn_supervisor.text()
        assert win.choices_tree.topLevelItemCount() == 1
        top = win.choices_tree.topLevelItem(0)
        assert top.childCount() == 1
        ch_item = top.child(0)
        assert "[В1]" in ch_item.text(0)
        assert ch_item.childCount() == 2
        assert "✓" in ch_item.child(0).text(0)
        assert "○" in ch_item.child(1).text(0)
        # Verify language combo color coding: other-lane selected -> green (#6be07b), unvoiced -> white (#ffffff)
        from PySide6.QtCore import Qt as _Qt
        c0 = win.lane_widgets[0]["combo"]
        cs_idx = c0.findData("cs")
        ru_idx = c0.findData("ru")
        assert c0.itemData(cs_idx, _Qt.ItemDataRole.ForegroundRole).color().name().lower() == "#6be07b"
        assert c0.itemData(ru_idx, _Qt.ItemDataRole.ForegroundRole).color().name().lower() == "#ffffff"
        assert not c0.itemData(ru_idx, _Qt.ItemDataRole.FontRole).bold()
        win.choices_tree.setCurrentItem(ch_item)
        assert win.choice_sides[0]["text"].toPlainText() == "Где кузница?"
        assert win.choice_sides[1]["text"].toPlainText() == "Kde je kovárna?"
        assert win.choice_sides[2]["text"].toPlainText() == "Where is the smithy?"
        # Unselected alternative option does NOT jump away from III. Выбор диалога
        win.tabs.setCurrentWidget(win.tab_choices)
        win._jump_from_choice_to_conv(ch_item.child(1), 0)
        assert win.tabs.currentWidget() is win.tab_choices
        # Double-click in III. Выбор диалога on selected choice jumps to II. Беседы on that choice row
        win._jump_from_choice_to_conv(ch_item, 0)
        assert win.tabs.currentWidget() is win.tab_convs
        assert win.conv_lines.currentItem() is not None
        assert win.conv_lines.currentItem().data(0x0100)["event_uid"] == "ch_1"
        # Double-click on choice row in II. Беседы jumps back to III. Выбор диалога without audio error
        win._on_conv_line_double_clicked(win.conv_lines.currentItem())
        assert win.tabs.currentWidget() is win.tab_choices
        cur_d = win.choices_tree.currentItem().data(0, 0x0100)
        assert isinstance(cur_d, dict) and cur_d["event_uid"] == "ch_1"
    finally:
        win.close()
        qt_app.processEvents()


def test_subtitle_speaker_updates_npc_and_same_addr(tmp_path: Path):
    db = JournalDatabase(tmp_path / "journal.db")
    db.append_event({
        "event_uid": "ev_npc_sub_1",
        "world_datetime": "23.11.2026 16:35:00",
        "interaction_type": "ambient_scene",
        "source_kind": "ambient_npc",
        "role": "npc",
        "speaker_ru": "NPC (npc)",
        "speaker_address_ephemeral": "0x000002817798F8C0",
        "translations": {"Russian": ["Кто бы подумал, что такой потный дюжий мужик не по вкусу местным девицам?"]},
    })
    db.append_event({
        "event_uid": "ev_npc_sub_2",
        "world_datetime": "23.11.2026 16:35:05",
        "interaction_type": "ambient_scene",
        "source_kind": "ambient_npc",
        "role": "npc",
        "speaker_ru": "NPC (npc)",
        "speaker_address_ephemeral": "0x000002817798F8C0",
        "translations": {"Russian": ["Да? Видишь ту деваху?"]},
    })
    updated = db.apply_subtitle_speaker("Стас", "Кто бы подумал, что такой потный дюжий мужик не по вкусу местным девицам?")
    assert updated == 1
    evs = db.get_events()
    assert evs[0]["speaker_ru"] == "NPC (Стас)"
    assert evs[0]["speaker_origin"] == "subtitle_ui"
    assert evs[1]["speaker_ru"] == "NPC (Стас)"
    assert evs[1]["speaker_origin"] == "subtitle_ui_addr"


def test_byte_identical_choice_events_get_distinct_uids_and_replay_is_idempotent(tmp_path: Path, monkeypatch):
    import json
    import pytest
    from journal_supervisor import ingest_choice_batch
    from speaklog_capture import SpeakLogCapture

    loc = tmp_path / "game" / "Localization"
    _make_loc_pak(loc, "Russian", [("dlg_k1", "Где здесь кузница?"), ("dlg_k2", "Мне пора идти.")])
    _make_loc_pak(loc, "Czech", [("dlg_k1", "Kde je tady kovárna?"), ("dlg_k2", "Už musím jít.")])

    choice_log = tmp_path / "lj_dialog_choices.jsonl"
    choice_cp = tmp_path / "choice_checkpoint.json"
    db = JournalDatabase(tmp_path / "journal.db")
    ctx = db.get_active_context()
    store = JournalStore(
        history_path=tmp_path / "h.jsonl",
        vocab_path=tmp_path / "v.json",
        seed_path=tmp_path / "no_seed.jsonl",
        game_dir=tmp_path / "game",
    )

    line = (json.dumps({
        "ts": "2026-11-23 20:00:01.100",
        "selected_idx": 0,
        "options": ["Где здесь кузница?", "Мне пора идти."],
    }, ensure_ascii=False) + "\n").encode("utf-8")

    # Two byte-identical choice events at different offsets in the same file
    choice_log.write_bytes(line * 2)
    cursor = SpeakLogCapture(choice_log, choice_cp, start_at_eof=False, uid_prefix="ch")

    # Simulate interruption after SQLite commit but before checkpoint acknowledge
    orig_ack = cursor.acknowledge

    def fail_ack():
        raise OSError("simulated interruption before ack")

    monkeypatch.setattr(cursor, "acknowledge", fail_ack)
    with pytest.raises(OSError, match="before ack"):
        ingest_choice_batch(cursor, store, db, ctx, lambda _: ("Russian", "Czech"))

    rows_after_first = db.get_events(ctx["profile_id"], ctx["playthrough_id"])
    assert len(rows_after_first) == 2
    assert len({r["event_uid"] for r in rows_after_first}) == 2
    assert all(r["event_uid"].startswith("ch_") for r in rows_after_first)
    assert all(r["grouping_confidence"] == "uncertain" for r in rows_after_first)

    # Replay from un-acknowledged checkpoint even after switching active profile:
    # must stay idempotent (still 2 events) and preserve original profile/session scope.
    other = db.create_profile("Other", select=True)
    cursor_replay = SpeakLogCapture(choice_log, choice_cp, start_at_eof=False, uid_prefix="ch")
    done, rem, used_ctx = ingest_choice_batch(cursor_replay, store, db, other, lambda _: ("Russian", "Czech"))
    assert rem == []
    assert used_ctx["profile_id"] == ctx["profile_id"]
    assert db.get_events(other["profile_id"], other["playthrough_id"]) == []
    rows_after_replay = db.get_events(ctx["profile_id"], ctx["playthrough_id"])
    assert [(r["event_uid"], r["session_id"]) for r in rows_after_replay] == [
        (r["event_uid"], ctx["session_id"]) for r in rows_after_first
    ]

    # Third byte-identical event appended later must also get a distinct UID
    with choice_log.open("ab") as fh:
        fh.write(line)
    done3, rem3, _ = ingest_choice_batch(cursor_replay, store, db, ctx, lambda _: ("Russian", "Czech"))
    assert rem3 == [] and len(done3) == 1
    rows_final = db.get_events(ctx["profile_id"], ctx["playthrough_id"])
    assert len(rows_final) == 3
    assert len({r["event_uid"] for r in rows_final}) == 3


def test_malformed_choice_lines_do_not_crash_supervisor_and_preserve_neighbors(tmp_path: Path):
    import json
    from journal_supervisor import ingest_choice_batch
    from speaklog_capture import SpeakLogCapture

    loc = tmp_path / "game" / "Localization"
    _make_loc_pak(loc, "Russian", [("dlg_ok", "Понял.")])
    choice_log = tmp_path / "lj_dialog_choices.jsonl"
    choice_cp = tmp_path / "choice_checkpoint.json"
    db = JournalDatabase(tmp_path / "journal.db")
    ctx = db.get_active_context()
    store = JournalStore(
        history_path=tmp_path / "h.jsonl",
        vocab_path=tmp_path / "v.json",
        seed_path=tmp_path / "no_seed.jsonl",
        game_dir=tmp_path / "game",
    )

    bad_idx = json.dumps({"ts": "2026-11-23 20:00:01.000", "selected_idx": "not_an_index", "options": ["hello"]})
    out_of_range = json.dumps({"ts": "2026-11-23 20:00:02.000", "selected_idx": 5, "options": ["hello"]})
    bad_json = "{not valid json"
    valid_line = json.dumps({"ts": "2026-11-23 20:00:03.000", "selected_idx": 0, "options": ["Понял."]}, ensure_ascii=False)
    choice_log.write_text("\n".join([bad_idx, out_of_range, bad_json, valid_line]) + "\n", encoding="utf-8")

    cursor = SpeakLogCapture(choice_log, choice_cp, start_at_eof=False, uid_prefix="ch")
    done, rem, _ = ingest_choice_batch(cursor, store, db, ctx, lambda _: ("Russian",))
    assert rem == []
    assert len(done) == 1
    assert done[0]["text_key"] == "dlg_ok"
    assert len(db.get_events(ctx["profile_id"], ctx["playthrough_id"])) == 1
    assert len(db.list_quarantine_events()) == 3
    # Batch was acknowledged; polling again returns None
    assert ingest_choice_batch(cursor, store, db, ctx, lambda _: ("Russian",)) is None


def test_dialogue_greetings_preserved_without_ambient_and_desktop_version_switcher_and_yellow_alt(tmp_path: Path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    import app as desktop_app

    store = JournalStore(
        history_path=tmp_path / "h.jsonl",
        vocab_path=tmp_path / "v.json",
        seed_path=tmp_path / "no_seed.jsonl",
        game_dir=tmp_path / "game",
    )
    lines = [
        "[2026-11-24 05:26:29.125] [INFO   ] :: SpeakLog: Localization/dialog/open_world/pozdravy_na_zacatku_dialogu/greeting_npc_zdravi_jindru_nebo_bohutu__common_muz/amon_gree_pozdrav_m_dobrej_den_3727 key 'gree_pozdrav_m_dobrej_den_3727' volume '100' (speaker 0x1)",
        "[2026-11-24 05:05:17.861] [INFO   ] :: SpeakLog: Localization/dialog/random_events/pocestny/tmck_pozd_henry_no_dobra_tak_p_hYZ6 key 'pozd_henry_no_dobra_tak_p_hYZ6' volume '100' (speaker 0x2)",
    ]
    added = store.ingest_speaklog_lines(lines, record_ambient=False)
    assert len(added) == 2

    qt_app = QApplication.instance() or QApplication([])
    db = JournalDatabase(tmp_path / "journal.db")
    # Two conversations with Jimbo where two different options were selected at different times
    opts = [
        {"index": 0, "text_key": "k_opt_a", "selected": True, "translations": {"Russian": ["Вариант А"]}},
        {"index": 1, "text_key": "k_opt_b", "selected": False, "translations": {"Russian": ["Вариант Б"]}},
    ]
    opts2 = [
        {"index": 0, "text_key": "k_opt_a", "selected": False, "translations": {"Russian": ["Вариант А"]}},
        {"index": 1, "text_key": "k_opt_b", "selected": True, "translations": {"Russian": ["Вариант Б"]}},
    ]
    db.append_event({
        "event_uid": "ch_v1", "world_datetime": "24.11.2026 05:00:00",
        "interaction_type": "player_choice", "source_kind": "player_choice", "role": "protagonist",
        "grouping_confidence": "uncertain", "text_key": "k_opt_a",
        "translations": {"Russian": ["Вариант А"]}, "choice_options": opts,
    })
    db.append_event({
        "event_uid": "ev_v1", "world_datetime": "24.11.2026 05:00:02",
        "source_kind": "conversation", "role": "npc", "speaker_id": "npc:jimbo",
        "speaker_ru": "NPC (Джимбо)", "text_key": "rozh_jimbo_1", "translations": {"Russian": ["Ответ 1"]},
    })
    db.link_pending_choice_to_event("ev_v1")
    # Second choice inside the SAME continuous conversation must stay in #1
    opts_exit = [
        {"index": 0, "text_key": "ui_end_topic", "selected": True, "translations": {"Russian": ["Закончить разговор"]}},
    ]
    db.append_event({
        "event_uid": "ch_v1_exit", "world_datetime": "24.11.2026 05:00:05",
        "interaction_type": "player_choice", "source_kind": "player_choice", "role": "protagonist",
        "grouping_confidence": "uncertain", "text_key": "ui_end_topic",
        "translations": {"Russian": ["Закончить разговор"]}, "choice_options": opts_exit,
    })
    db.append_event({
        "event_uid": "ev_v1_bye", "world_datetime": "24.11.2026 05:00:06",
        "source_kind": "conversation", "role": "npc", "speaker_id": "npc:jimbo",
        "speaker_ru": "NPC (Джимбо)", "text_key": "rozh_jimbo_bye", "translations": {"Russian": ["Бывай"]},
    })
    db.link_pending_choice_to_event("ev_v1_bye")

    # New interaction after exit choice must start conversation #2
    db.append_event({
        "event_uid": "ch_v2", "world_datetime": "24.11.2026 05:10:00",
        "interaction_type": "player_choice", "source_kind": "player_choice", "role": "protagonist",
        "grouping_confidence": "uncertain", "text_key": "k_opt_b",
        "translations": {"Russian": ["Вариант Б"]}, "choice_options": opts2,
    })
    db.append_event({
        "event_uid": "ev_v2", "world_datetime": "24.11.2026 05:10:02",
        "source_kind": "conversation", "role": "npc", "speaker_id": "npc:jimbo",
        "speaker_ru": "NPC (Джимбо)", "text_key": "rozh_jimbo_2", "translations": {"Russian": ["Ответ 2"]},
    })
    db.link_pending_choice_to_event("ev_v2")

    win = desktop_app.MainWindow(db_path=tmp_path / "journal.db", game_dir=None, migrate_legacy=False)
    try:
        # Clean choice label in II. Беседы without noisy "Возможный выбор (подсветка)"
        win.conv_list.setCurrentRow(0)
        line_texts = [win.conv_lines.item(i).text() for i in range(win.conv_lines.count())]
        assert all("Возможный выбор" not in t for t in line_texts)
        assert not win.conv_version_bar.isHidden()
        assert win.conv_version_lay.count() >= 3
        # Two interactions total: #2 (latest) and #1 (with ch_v1 + ch_v1_exit kept together)
        assert len(db.get_conversation_groups()) == 2
        assert len(next(iter(win._conv_char_versions.values()))) == 2

        # III. Выбор диалога: yellow star on previously selected alternative + jump on double-click
        ch_v2_item = win._find_choice_tree_item("ch_v2")
        assert ch_v2_item is not None
        alt_opt_a = ch_v2_item.child(0)
        assert "★" in alt_opt_a.text(0)
        win._jump_from_choice_to_conv(alt_opt_a, 0)
        assert win.choices_tree.currentItem().data(0, 0x0100)["event_uid"] == "ch_v1"

        # Global search: default jump+highlight keeps all items visible and selects match; Filter mode hides others
        win.tabs.setCurrentWidget(win.tab_choices)
        win.global_search_edit.setText("вариант а")
        qt_app.processEvents()
        first_uid = win.choices_tree.currentItem().data(0, 0x0100)["event_uid"]
        assert first_uid in {"ch_v1", "ch_v2"}
        win._search_next_match()
        qt_app.processEvents()
        second_uid = win.choices_tree.currentItem().data(0, 0x0100)["event_uid"]
        assert second_uid in {"ch_v1", "ch_v2"} and second_uid != first_uid
        win.chk_search_filter.setChecked(True)
        qt_app.processEvents()
        assert win._find_choice_tree_item("ch_v1") is not None
        assert win._find_choice_tree_item("ch_v1_exit") is None
        win.chk_search_filter.setChecked(False)
        win.global_search_edit.setText("")
        qt_app.processEvents()
    finally:
        win.close()
        qt_app.processEvents()


def test_bare_subtitle_keys_without_at_prefix_resolve_npc_speaker(tmp_path: Path):
    loc = tmp_path / "game" / "Localization"
    loc.mkdir(parents=True)
    for lang_xml, label in (("Russian", "Торговец"), ("English", "Merchant"), ("Czech", "Obchodník"), ("Polish", "Kupiec")):
        with zipfile.ZipFile(loc / f"{lang_xml}_xml.pak", "w") as zf:
            zf.writestr("text_ui_soul.xml", f"<Table><Row><Cell>soul_ui_name_merchant_man</Cell><Cell>{label}</Cell></Row></Table>")

    store = JournalStore(
        history_path=tmp_path / "h.jsonl",
        vocab_path=tmp_path / "v.json",
        seed_path=tmp_path / "no_seed.jsonl",
        game_dir=tmp_path / "game",
    )
    spk_map = store.resolve_soul_speaker_names("soul_ui_name_merchant_man")
    assert spk_map["ru"] == "Торговец"

    db = JournalDatabase(tmp_path / "journal.db")
    db.append_event({
        "event_uid": "ev_bare_1",
        "world_datetime": "24.11.2026 06:52:16",
        "source_kind": "quick_interaction",
        "role": "npc",
        "speaker_ru": "NPC (npc)",
        "text_key": "zjed_npc_zdrav_hele_nezap_ChcR",
        "translations": {"Russian": ["Эй, ты где-то свою одежду позабыл?"]},
    })
    updated = db.apply_subtitle_speaker(spk_map, "zjed_npc_zdrav_hele_nezap_ChcR")
    assert updated == 1
    ev = db.get_events()[0]
    assert ev["speaker_ru"] == "NPC (Торговец)"
    assert ev["speaker_id"] == "npc:merchant"


def test_continuous_npc_dialogue_across_scene_groups_stays_single_group():
    from tools.conversation_grouping import build_conversation_groups

    base = {
        "session_id": "sess_franz",
        "source_kind": "conversation",
        "interaction_type": "dialogue_speech",
    }
    events = [
        {
            **base,
            "event_uid": "f1",
            "world_datetime": "24.11.2026 07:31:45",
            "role": "npc",
            "speaker_id": "npc:innkeeper franz geldstück",
            "speaker_ru": "Корчмарь Франц Гельдштик",
            "scene_group": "pozdravy_na_zacatku_dialogu",
            "text_key": "pozdr_seq1",
            "translations": {"Russian": ["Чем могу помочь?"]},
        },
        {
            **base,
            "event_uid": "f2",
            "world_datetime": "24.11.2026 07:31:52",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "role": "protagonist",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Выбор)",
            "scene_group": "world",
            "text_key": "ui_hospodsky_seq3_vaZY",
            "translations": {"Russian": ["Что в городе нового?"]},
        },
        {
            **base,
            "event_uid": "f3",
            "world_datetime": "24.11.2026 07:31:52",
            "role": "protagonist",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри",
            "scene_group": "quest_tipsteri_kutnohorsko",
            "text_key": "dialog_seq1",
            "translations": {"Russian": ["Что в городе нового?"]},
        },
        {
            **base,
            "event_uid": "f4",
            "world_datetime": "24.11.2026 07:31:54",
            "role": "npc",
            "speaker_id": "npc:innkeeper franz geldstück",
            "speaker_ru": "Корчмарь Франц Гельдштик",
            "scene_group": "falesnaPosadka",
            "text_key": "fales_seq1",
            "translations": {"Russian": ["Я ищу человека."]},
        },
        {
            **base,
            "event_uid": "f5",
            "world_datetime": "24.11.2026 07:32:06",
            "role": "protagonist",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри",
            "scene_group": "quest_tipsteri_kutnohorsko",
            "text_key": "dialog_seq2",
            "translations": {"Russian": ["Что у тебя за работа?"]},
        },
        {
            **base,
            "event_uid": "f6",
            "world_datetime": "24.11.2026 07:32:38",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "role": "protagonist",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Выбор)",
            "scene_group": "world",
            "text_key": "ui_zadavaci__seq1_TCqW",
            "translations": {"Russian": ["(Прочесть написанное)"]},
        },
        {
            **base,
            "event_uid": "f7",
            "world_datetime": "24.11.2026 07:32:40",
            "role": "npc",
            "speaker_id": "npc:innkeeper franz geldstück",
            "speaker_ru": "Корчмарь Франц Гельдштик",
            "scene_group": "falesnaPosadka",
            "text_key": "fales_seq2",
            "translations": {"Russian": ["Вот бумага."]},
        },
    ]
    groups = build_conversation_groups(events)
    assert len(groups) == 1
    assert len(groups[0]["events"]) == 7


def test_random_events_pranyr_dialogue_not_dropped_as_ambient():
    from tools.journal_store import classify_speech_event
    from tools.conversation_grouping import build_conversation_groups

    hero_cls = classify_speech_event(
        "Localization/dialog/random_events/pranyr/tmck_ph_j_henry_nuda_co_EaFn",
        "ph_j_henry_nuda_co_EaFn",
    )
    npc_cls = classify_speech_event(
        "Localization/dialog/random_events/pranyr/npc_ph_j_reply_1234",
        "ph_j_reply_1234",
    )
    assert hero_cls["source_kind"] == "conversation"
    assert npc_cls["source_kind"] == "conversation"

    events = [
        {
            "event_uid": "pr1",
            "session_id": "s_pranyr",
            "world_datetime": "24.11.2026 14:53:02",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "role": "protagonist",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Выбор)",
            "scene_group": "world",
            "text_key": "ui_ph_j_seq1_13R9",
            "translations": {"Russian": ["Вступить в разговор"]},
        },
        {
            "event_uid": "pr2",
            "session_id": "s_pranyr",
            "world_datetime": "24.11.2026 14:53:02",
            "source_kind": hero_cls["source_kind"],
            "interaction_type": hero_cls["interaction_type"],
            "role": "protagonist",
            "speaker_id": "hero:henry",
            "speaker_ru": "Генри (Герой)",
            "scene_group": hero_cls["scene_group"],
            "voice_path": "Localization/dialog/random_events/pranyr/tmck_ph_j_henry_nuda_co_EaFn",
            "text_key": "ph_j_henry_nuda_co_EaFn",
            "translations": {"Russian": ["Скучно, да?"]},
        },
        {
            "event_uid": "pr3",
            "session_id": "s_pranyr",
            "world_datetime": "24.11.2026 14:53:04",
            "source_kind": npc_cls["source_kind"],
            "interaction_type": npc_cls["interaction_type"],
            "role": "npc",
            "speaker_id": "npc:day_labourer",
            "speaker_ru": "Подёнщик",
            "scene_group": npc_cls["scene_group"],
            "voice_path": "Localization/dialog/random_events/pranyr/npc_ph_j_reply_1234",
            "text_key": "ph_j_reply_1234",
            "translations": {"Russian": ["А ты бы сам попробовал!"]},
        },
    ]
    groups = build_conversation_groups(events)
    assert len(groups) == 1
    assert groups[0]["group_kind"] == "dialogue"
    assert len(groups[0]["events"]) == 3


def test_subtitle_fallback_captures_speaklog_missed_npc_reply(tmp_path: Path):
    from tools.journal_supervisor import ingest_missed_subtitle_fallbacks

    loc = tmp_path / "game" / "Localization"
    loc.mkdir(parents=True)
    for lang_xml, txt in (
        ("Russian", "К черту спину, я ее уже не чувствую."),
        ("Czech", "Čert vem záda, už je ani necítím."),
        ("English", "Fuck my back, I can hardly feel it anymore."),
    ):
        with zipfile.ZipFile(loc / f"{lang_xml}_xml.pak", "w") as zf:
            zf.writestr("text_ui_dialog.xml", f"<Table><Row><Cell>ph_j_event_pra_jo_svedi_m_U9dB</Cell><Cell>{txt}</Cell></Row></Table>")

    db = JournalDatabase(tmp_path / "journal.db")
    ctx = db.get_active_context()
    store = JournalStore(
        history_path=tmp_path / "h.jsonl",
        vocab_path=tmp_path / "v.json",
        seed_path=tmp_path / "no_seed.jsonl",
        game_dir=tmp_path / "game",
    )
    pending = [{
        "mono": 10.0,
        "ts": "2026-11-24 15:05:12",
        "key": "ph_j_event_pra_jo_svedi_m_U9dB",
        "is_player": False,
        "spk_resolved": {"ru": "Подёнщик", "en": "Day labourer", "cs": "Nádeník", "pl": "Wyrobnik"},
        "ctx": ctx,
    }]
    # Grace window not elapsed yet -> nothing written
    assert ingest_missed_subtitle_fallbacks(pending, store, db, lambda _p: ("Russian", "Czech", "English"), now_mono=10.5) == 0
    assert len(pending) == 1

    # After grace window -> persisted with translations and speaker name
    assert ingest_missed_subtitle_fallbacks(pending, store, db, lambda _p: ("Russian", "Czech", "English"), now_mono=12.0) == 1
    assert len(pending) == 0
    evs = db.get_events(ctx["profile_id"], ctx["playthrough_id"])
    assert len(evs) == 1
    assert evs[0]["speaker_ru"] == "NPC (Подёнщик)"
    assert evs[0]["translations"]["Russian"] == ["К черту спину, я ее уже не чувствую."]
    assert evs[0]["scene_group"] == "pranyr"


def test_npc_callout_goes_to_quick_then_merges_into_npc_dialogue():
    from tools.journal_store import classify_speech_event
    from tools.conversation_grouping import build_conversation_groups

    cls_call = classify_speech_event("Localization/dialog/open_world/pozd_jimbo_1.wem", "pozd_jimbo_padis_za_neves_lc78")
    assert cls_call["source_kind"] == "quick_interaction"

    callout_ev = {
        "event_uid": "jimb_call_1",
        "session_id": "s_jimb",
        "world_datetime": "24.11.2026 15:13:27",
        "source_kind": "quick_interaction",
        "interaction_type": "quick_interaction",
        "role": "npc",
        "speaker_id": "npc:jimbo",
        "speaker_ru": "Джимбо",
        "scene_group": "pocestny",
        "voice_path": "Localization/dialog/random_events/pocestny/amon_pozd_jimbo_mam_pro_tebe_f_nA34",
        "text_key": "pozd_jimbo_padis_za_neves_lc78",
        "translations": {"Russian": ["Будешь за девками бегать? Славный парень."]},
    }
    # Alone -> stays in quick_interaction under Jimbo
    solo_groups = build_conversation_groups([callout_ev])
    assert len(solo_groups) == 1
    assert solo_groups[0]["group_kind"] == "quick_interaction"

    # Followed by dialogue with Jimbo -> merges into Jimbo's dialogue
    dlg_ev = {
        "event_uid": "jimb_dlg_1",
        "session_id": "s_jimb",
        "world_datetime": "24.11.2026 15:13:40",
        "source_kind": "conversation",
        "interaction_type": "dialogue_speech",
        "role": "npc",
        "speaker_id": "npc:jimbo",
        "speaker_ru": "Джимбо",
        "scene_group": "kuttenberg",
        "text_key": "rozh_jimbo_1",
        "translations": {"Russian": ["У меня для тебя дело."]},
    }
    merged_groups = build_conversation_groups([callout_ev, dlg_ev])
    assert len(merged_groups) == 1
    assert merged_groups[0]["group_kind"] == "dialogue"
    assert [e["event_uid"] for e in merged_groups[0]["events"]] == ["jimb_call_1", "jimb_dlg_1"]


def test_herald_menhard_and_beggarmonk_names_and_separation(tmp_path: Path):
    from tools.journal_store import JournalStore, classify_speech_event
    from tools.conversation_grouping import build_conversation_groups

    cls_herald = classify_speech_event(
        "Localization/dialog/random_events/pranyr/amon_hlas_event_pra_slyste_sly_BK8A",
        "hlas_event_pra_slyste_sly_BK8A",
    )
    assert cls_herald["source_kind"] == "ambient_npc"
    assert cls_herald["speaker_ru"] == "Глашатай (NPC)"

    cls_menh = classify_speech_event(
        "Localization/dialog/kutnohorsko/sermiri/tzie_menh_menhart_z_k_disposic_vJTF",
        "menh_menhart_z_k_disposic_vJTF",
    )
    assert cls_menh["speaker_ru"] == "Менхард из Франкфурта (NPC)"
    assert cls_menh["source_kind"] == "ambient_npc"

    cls_soused = classify_speech_event(
        "Localization/dialog/open_world/pozdravy_a_rozlouceni_mezi_npc/pdea_pozd_sousedsky_pozdrav_buh_ysby",
        "pozd_sousedsky_pozdrav_buh_ysby",
    )
    assert cls_soused["speaker_ru"] == "Сосед (NPC)"
    assert cls_soused["source_kind"] == "ambient_npc"

    cls_uct = classify_speech_event("Localization/dialog/open_world/pozd_uctivy_1.wem", "pozd_uctivy_po_pozdrav_bu_NjX9")
    assert cls_uct["speaker_ru"] == "Горожанин (NPC)"
    cls_pzd = classify_speech_event("Localization/dialog/open_world/pozd_pozdrav_1.wem", "pozd_pozdrav_n_buh_s_tebou_X2ht")
    assert cls_pzd["speaker_ru"] == "Прохожий (NPC)"

    # Dog commands (ui_ovladani_*) go to quick_interaction, and Jimbo after >90s gap does NOT join Hired hand
    groups_sep = build_conversation_groups([
        {
            "event_uid": "hh_1", "session_id": "s_city", "world_datetime": "24.11.2026 15:43:40",
            "source_kind": "conversation", "interaction_type": "dialogue_speech", "role": "npc",
            "speaker_id": "npc:hired hand", "speaker_ru": "NPC (Поденщик)", "scene_group": "pranyr",
            "text_key": "ph_j_1", "translations": {"Russian": ["А ты чего хотел?"]},
        },
        {
            "event_uid": "dog_ch", "session_id": "s_city", "world_datetime": "24.11.2026 15:47:08",
            "source_kind": "player_choice", "interaction_type": "player_choice", "role": "protagonist",
            "speaker_id": "hero:henry", "speaker_ru": "Генри (Выбор)", "scene_group": "world",
            "text_key": "ui_ovladani__seq6_44uX", "translations": {"Russian": ["Стоять!"]},
        },
        {
            "event_uid": "dog_ln", "session_id": "s_city", "world_datetime": "24.11.2026 15:47:10",
            "source_kind": "quick_interaction", "interaction_type": "quick_interaction", "role": "npc",
            "speaker_id": "npc:mutt", "speaker_ru": "Барбос (Собака)", "scene_group": "world",
            "text_key": "ovla_vorech__cc0J", "translations": {"Russian": ["<...>"]},
        },
        {
            "event_uid": "jmb_ch", "session_id": "s_city", "world_datetime": "24.11.2026 15:44:06",
            "source_kind": "player_choice", "interaction_type": "player_choice", "role": "protagonist",
            "speaker_id": "hero:henry", "speaker_ru": "Генри (Выбор)", "scene_group": "world",
            "text_key": "ui_rozhovor_prilezitost_vJae", "translations": {"Russian": ["Что там у тебя за оказия?"]},
        },
        {
            "event_uid": "jmb_hero", "session_id": "s_city", "world_datetime": "24.11.2026 15:44:06",
            "source_kind": "conversation", "interaction_type": "dialogue_speech", "role": "protagonist",
            "speaker_id": "hero:henry", "speaker_ru": "Генри (Герой)", "scene_group": "pocestny",
            "linked_event_uid": "jmb_ch",
            "text_key": "rozh_henry_1", "translations": {"Russian": ["Ты там что-то про оказию говорил?"]},
        },
        {
            "event_uid": "jmb_ln", "session_id": "s_city", "world_datetime": "24.11.2026 15:44:08",
            "source_kind": "conversation", "interaction_type": "dialogue_speech", "role": "npc",
            "speaker_id": "npc:jimbo", "speaker_ru": "Джимбо", "scene_group": "pocestny",
            "text_key": "rozh_jimbo_1", "translations": {"Russian": ["Точно!"]},
        },
        # Same NPC (Jimbo) after 180s idle while reading overlay MUST stay in Jimbo's dialogue
        {
            "event_uid": "jmb_ch2", "session_id": "s_city", "world_datetime": "24.11.2026 15:47:08",
            "source_kind": "player_choice", "interaction_type": "player_choice", "role": "protagonist",
            "speaker_id": "hero:henry", "speaker_ru": "Генри (Выбор)", "scene_group": "world",
            "text_key": "ui_rozhovor_poki_1", "translations": {"Russian": ["Пуки?"]},
        },
        {
            "event_uid": "jmb_ln2", "session_id": "s_city", "world_datetime": "24.11.2026 15:47:10",
            "source_kind": "conversation", "interaction_type": "dialogue_speech", "role": "npc",
            "speaker_id": "npc:jimbo", "speaker_ru": "Джимбо", "scene_group": "pocestny",
            "text_key": "rozh_jimbo_2", "translations": {"Russian": ["Вот именно!"]},
        },
    ])
    assert len(groups_sep) == 3

    # soul_ui_name_beggarMonk lives in text_ui_menus.xml
    loc = tmp_path / "game" / "Localization"
    loc.mkdir(parents=True)
    for lang_xml, label in (("Russian", "Нищий монах"), ("English", "Beggar monk"), ("Czech", "Žebravý mnich"), ("Polish", "Żebrzący mnich")):
        with zipfile.ZipFile(loc / f"{lang_xml}_xml.pak", "w") as zf:
            zf.writestr("text_ui_menus.xml", f"<Table><Row><Cell>soul_ui_name_beggarMonk</Cell><Cell>{label}</Cell></Row></Table>")
    store = JournalStore(tmp_path / "h.jsonl", tmp_path / "v.json", tmp_path / "no.jsonl", game_dir=tmp_path / "game")
    spk = store.resolve_soul_speaker_names("soul_ui_name_beggarMonk")
    assert spk["ru"] == "Нищий монах"

    # Menhard must never merge into Hired hand pillory dialogue
    groups = build_conversation_groups([
        {
            "event_uid": "p1",
            "session_id": "s1",
            "world_datetime": "24.11.2026 15:17:45",
            "source_kind": "conversation",
            "interaction_type": "dialogue_speech",
            "role": "npc",
            "speaker_id": "npc:hired hand",
            "speaker_ru": "NPC (Поденщик)",
            "scene_group": "pranyr",
            "text_key": "jind_event_pra_hmm__rvsy",
            "translations": {"Russian": ["Хм-м..."]},
        },
        {
            "event_uid": "m1",
            "session_id": "s1",
            "world_datetime": "24.11.2026 15:19:15",
            "source_kind": "conversation",
            "interaction_type": "dialogue_speech",
            "role": "npc",
            "speaker_id": "npc:menhart",
            "speaker_ru": cls_menh["speaker_ru"],
            "scene_group": "sermiri",
            "text_key": "menh_menhart_z_k_disposic_vJTF",
            "translations": {"Russian": ["Я здесь!"]},
        },
    ])
    assert len(groups) == 2
