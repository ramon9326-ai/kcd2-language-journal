"""Conversations tab, grouping overrides, and conversation detail mixin for MainWindow."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from conversation_grouping import (
    build_conversation_groups,
    character_id,
    collapse_consecutive_choices,
    conversation_character,
    localized_character_names,
)
from install_diagnostics import scaleform_installed
from journal_store import (
    ALL_16_LANGS,
    HISTORY_PATH,
    VOCAB_PATH,
    VOICE_DEPOT_IDS,
    VOICE_LANG_FOLDERS,
    clear_app_audio_cache,
    copy_text_to_windows_clipboard,
    get_active_game_voice_lang,
    get_voice_pack_status,
    remove_voice_pack,
)
from profile_db import (
    JournalDatabase,
    get_default_data_dir,
    load_capture_settings,
    locate_kcd2_game_dir,
    save_capture_settings,
)
from steam_launch import (
    configure_steam_launch,
    get_wrapper_path,
    is_steam_launch_configured,
    is_steam_running,
    list_steam_profiles,
    unconfigure_steam_launch,
)

try:
    from widgets import DARK_QSS, KcdModalDialog
    from process_ipc import _independent_process_env, _spawn_detached_supervisor
except ImportError:
    from desktop.widgets import DARK_QSS, KcdModalDialog
    from desktop.process_ipc import _independent_process_env, _spawn_detached_supervisor


class ConversationsTabMixin:
    def _set_conv_section(self, sec_code: str) -> None:
        self._active_conv_section = sec_code
        for sc, btn in self.conv_section_btns.items():
            btn.setChecked(sc == sec_code)
        self._refresh_conversations()

    def _ambient_npc_group_key(self, ev: dict) -> str:
        """Session-scoped key for background NPCs so ambiguous handles never merge across sessions."""
        sid = str(ev.get("session_id") or "")
        sess_tag = sid.replace("sess_", "")[:6] if sid else "без_сессии"
        addr = str(ev.get("speaker_address_ephemeral") or "").strip()
        spk = self._short_speaker(ev.get("speaker_ru", ""))
        if spk and not spk.startswith(("Мир /", "World /", "Неизвестный", "Unknown")):
            return f"{spk} (сессия {sess_tag})" if addr else spk
        tag = addr[-4:].upper() if len(addr) >= 4 else "????"
        comb = f"{ev.get('voice_path') or ''} {ev.get('text_key') or ''}".lower()
        is_f = any(ft in comb for ft in ("_zena", "zena_", "_baba", "_devka", "_divka", "_kucharka", "_selka", "_mlynarka", "_holka", "_pani"))
        town_lbl = self._tr("townswoman") if is_f else self._tr("townsman")
        return f"{town_lbl} #{tag} (сессия {sess_tag})"

    @staticmethod
    def _group_section(g: dict) -> str:
        gk = g.get("group_kind")
        if gk == "quick_interaction":
            return "quick"
        if gk == "ambient_scene":
            return "ambient"
        evs_g = g.get("events") or []
        if evs_g and all(
            e.get("role") == "protagonist"
            and e.get("source_kind") != "player_choice"
            and e.get("interaction_type") != "player_choice"
            for e in evs_g
        ):
            return "hero_self"
        return "hero" if g.get("has_hero") else "npc"

    def _refresh_conversations(self, *, preserve_selection: bool = False) -> None:
        prev_conv_item = self.conv_list.currentItem()
        prev_conv_row_idx = self.conv_list.currentRow()
        prev_conv_evs = prev_conv_item.data(0, Qt.ItemDataRole.UserRole) if prev_conv_item else None
        if not prev_conv_evs and prev_conv_item is not None and prev_conv_item.childCount() > 0:
            prev_conv_evs = prev_conv_item.child(0).data(0, Qt.ItemDataRole.UserRole)
        prev_conv_seq = prev_conv_evs[0].get("sequence_in_profile") if prev_conv_evs else None
        prev_conv_len = len(prev_conv_evs) if prev_conv_evs else 0
        prev_was_top = (prev_conv_row_idx <= 0) or (prev_conv_seq is None)
        prev_conv_scroll = self.conv_list.verticalScrollBar().value()
        prev_conv_top = self.conv_list.visualItemRect(prev_conv_item).top() if prev_conv_item is not None else None
        sec = getattr(self, "_active_conv_section", "hero")
        exp_map = getattr(self, "_expanded_chars_by_sec", None)
        if exp_map is None:
            exp_map = {}
            self._expanded_chars_by_sec = exp_map
        expanded_chars: set[str] = set()
        prev_sec = getattr(self, "_last_rendered_conv_sec", sec)
        for i in range(self.conv_list.topLevelItemCount()):
            top_i = self.conv_list.topLevelItem(i)
            if top_i and top_i.isExpanded():
                ck = top_i.data(0, Qt.ItemDataRole.UserRole + 2)
                if isinstance(ck, str):
                    expanded_chars.add(ck)
        if self.conv_list.topLevelItemCount() > 0:
            exp_map[prev_sec] = expanded_chars
        self._last_rendered_conv_sec = sec
        sec_expanded_chars = exp_map.get(sec, set())

        prev_line_item = self.conv_lines.currentItem()
        prev_line_ev = prev_line_item.data(Qt.ItemDataRole.UserRole) if prev_line_item else None
        prev_line_seq = (prev_line_ev.get("event_uid") or prev_line_ev.get("sequence_in_profile")) if prev_line_ev else None
        prev_line_scroll = self.conv_lines.verticalScrollBar().value()
        prev_line_top = self.conv_lines.visualItemRect(prev_line_item).top() if prev_line_item is not None else None

        self.conv_list.setUpdatesEnabled(False)
        self.conv_list.blockSignals(True)
        self.conv_list.clear()
        self.conv_lines.clear()

        ctx = self.db.get_active_context()
        overrides = self.db.list_group_overrides(ctx["profile_id"], ctx["playthrough_id"])
        groups = self._build_groups_cached(self.events, overrides=overrides)
        self._character_ru_names = localized_character_names(
            ev for group in groups for ev in group["events"]
        )

        self._last_conv_groups = groups
        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
        mode = str((self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all") or "all")
        if not q:
            matching_groups = groups
        else:
            hay_map = self._get_search_hay_map(mode)
            matching_groups = [
                g for g in groups
                if any(
                    (q in hay_map[ev.get("event_uid") or id(ev)]) if (ev.get("event_uid") or id(ev)) in hay_map else self._event_matches_search(ev, q, mode)
                    for ev in g["events"]
                )
            ]

        _group_sec = self._group_section

        sec_counts = {"hero": 0, "hero_self": 0, "quick": 0, "ambient": 0, "npc": 0}
        for g in matching_groups:
            sec_counts[_group_sec(g)] += 1
        if hasattr(self, "conv_section_btns"):
            sec_labels = {
                "hero": self._tr("sec_hero"),
                "hero_self": self._tr("sec_self"),
                "quick": self._tr("sec_quick"),
                "ambient": self._tr("sec_ambient"),
                "npc": self._tr("sec_npc_scene"),
            }
            for sc_key, btn in self.conv_section_btns.items():
                btn.setText(f"{sec_labels[sc_key]} ({sec_counts.get(sc_key, 0)})")

        def _char_key_and_title(g: dict) -> tuple[str, str]:
            if known := conversation_character(g, self._character_ru_names):
                return known
            # Prefer non-hero localized speaker name (e.g. Джимбо over jimbo)
            raw_title = str(g.get("title") or f"Диалог ({g.get('scene_group', 'world')})")
            for ev in g.get("events") or []:
                if ev.get("role") != "protagonist":
                    short = self._short_speaker(ev.get("speaker_ru", ""))
                    if short and not short.casefold().startswith(("мир /", "неизвестный", "npc", "world")):
                        if any("а" <= ch.lower() <= "я" or ch.lower() == "ё" for ch in short):
                            return short.casefold(), short
            stripped = raw_title
            for pfx in ("Диалог с ", "Диалог: ", "Быстрое взаимодействие: ", "Сценка: "):
                if stripped.startswith(pfx):
                    stripped = stripped[len(pfx):].strip()
                    break
            return stripped.casefold(), stripped or raw_title

        sec = getattr(self, "_active_conv_section", "hero")
        fmode = getattr(self, "_conv_follow_mode", "scroll_top_keep")
        char_buckets: dict[str, dict] = {}
        char_order: list[str] = []
        for g in reversed(matching_groups):
            if _group_sec(g) != sec:
                continue
            ckey, cdisp = _char_key_and_title(g)
            if ckey not in char_buckets:
                char_buckets[ckey] = {"title": cdisp, "groups": []}
                char_order.append(ckey)
            elif any("а" <= ch.lower() <= "я" or ch.lower() == "ё" for ch in cdisp):
                char_buckets[ckey]["title"] = cdisp
            char_buckets[ckey]["groups"].append(g)

        restore_conv_row = 0
        self._conv_char_versions: dict[str, list[dict]] = {}
        self._conv_flat_to_char: dict[int, str] = {}
        prim_code = self.lane_widgets[0]["combo"].currentData() if hasattr(self, "lane_widgets") and self.lane_widgets else "ru"
        for ckey in char_order:
            bucket = char_buckets[ckey]
            c_groups = bucket["groups"]
            total_lines = sum(len(g["events"]) for g in c_groups)
            disp_bucket_title = self._localize_group_title(bucket["title"])
            top_item = QTreeWidgetItem([self._tr("tree_char_hdr", title=disp_bucket_title, convs=len(c_groups), lines=total_lines)])
            top_item.setData(0, Qt.ItemDataRole.UserRole + 2, ckey)
            top_item.setForeground(0, QBrush(QColor("#ffe699")))
            self.conv_list.addTopLevelItem(top_item)
            n_vers = len(c_groups)
            ver_entries: list[dict] = []
            for v_pos, g in enumerate(c_groups):
                ver_num = n_vers - v_pos
                dt_txt = g.get("started_at") or self._tr("no_date")
                ch_in_g = [
                    e for e in g["events"]
                    if e.get("interaction_type") == "player_choice" or e.get("source_kind") == "player_choice"
                ]
                label_txt = self._tr("tree_ver_hdr", ver=ver_num, dt=dt_txt, lines=len(g["events"]))
                ch_item = QTreeWidgetItem([label_txt])
                ch_item.setForeground(0, QBrush(QColor("#ffffff")))
                ch_item.setData(0, Qt.ItemDataRole.UserRole, g["events"])
                ch_item.setData(0, Qt.ItemDataRole.UserRole + 1, g.get("conversation_group_id", ""))
                ch_item.setData(0, Qt.ItemDataRole.UserRole + 4, "conv_hdr")
                top_item.addChild(ch_item)
                flat_idx = self.conv_list.register_leaf(ch_item)
                if ch_in_g:
                    ch_parts = []
                    for ce in ch_in_g[:2]:
                        ctag = ce.get("choice_node_id") or "В?"
                        rep_ce = int(ce.get("_repeat_count") or 1)
                        rep_ce_sfx = f" ×{rep_ce}" if rep_ce > 1 else ""
                        ctxt = self._get_event_text(ce, prim_code) or self._get_event_text(ce, "ru") or self._get_event_text(ce, "en") or ""
                        if len(ctxt) > 46:
                            ctxt = ctxt[:45] + "…"
                        ch_parts.append(f"[{ctag}{rep_ce_sfx}] {ctxt}")
                    sum_item = QTreeWidgetItem([f"◉ {' | '.join(ch_parts)}"])
                    sum_item.setForeground(0, QBrush(QColor("#ffcf6e")))
                    sum_item.setData(0, Qt.ItemDataRole.UserRole + 4, "choice_summary")
                    ch_item.addChild(sum_item)
                    for ce in ch_in_g:
                        ctag = ce.get("choice_node_id") or "В?"
                        rep_ce = int(ce.get("_repeat_count") or 1)
                        rep_ce_sfx = f" ×{rep_ce}" if rep_ce > 1 else ""
                        ctxt = self._get_event_text(ce, prim_code) or self._get_event_text(ce, "ru") or self._get_event_text(ce, "en") or ""
                        sub_it = QTreeWidgetItem([f"[{ctag}{rep_ce_sfx}] {ctxt}"])
                        sub_it.setForeground(0, QBrush(QColor("#ffcf6e")))
                        sub_it.setData(0, Qt.ItemDataRole.UserRole + 4, "choice_slice")
                        sub_it.setData(0, Qt.ItemDataRole.UserRole + 5, (flat_idx, str(ce.get("event_uid") or "")))
                        sum_item.addChild(sub_it)
                    sum_item.setExpanded(False)
                    ch_item.setExpanded(True)
                self._conv_flat_to_char[flat_idx] = ckey
                ver_entries.append({
                    "ver": ver_num,
                    "flat_idx": flat_idx,
                    "dt": dt_txt,
                    "count": len(g["events"]),
                })
                if (preserve_selection or fmode != "follow_new") and prev_conv_seq is not None and g["events"][0].get("sequence_in_profile") == prev_conv_seq:
                    restore_conv_row = flat_idx
            self._conv_char_versions[ckey] = ver_entries
            top_item.setExpanded(ckey in sec_expanded_chars)
        self.conv_list.blockSignals(False)
        self.conv_list.setUpdatesEnabled(True)

        if self.conv_list.count() > 0:
            force_follow = bool(getattr(self, "_force_conv_follow_once", False))
            self._force_conv_follow_once = False
            if fmode == "follow_new" and not (preserve_selection and prev_line_seq is not None):
                if force_follow or prev_conv_seq is None or (prev_was_top and prev_conv_scroll == 0 and restore_conv_row > 0):
                    # New conversation appeared at top of current section while user was at the very top
                    self._pending_conv_line_restore = ("__FOLLOW_NEW__", 0, None)
                    self.conv_list.setCurrentRow(0)
                    self.conv_list.scrollToItem(self.conv_list.item(0), QTreeWidget.ScrollHint.PositionAtTop)
                else:
                    # Keep user's selected conversation; auto-follow lines only when new lines arrive in it
                    cur_item = self.conv_list.item(restore_conv_row)
                    cur_evs = cur_item.data(0, Qt.ItemDataRole.UserRole) if cur_item else None
                    cur_len = len(cur_evs) if cur_evs else 0
                    if cur_len > prev_conv_len:
                        self._pending_conv_line_restore = ("__FOLLOW_NEW__", 0, None)
                    else:
                        self._pending_conv_line_restore = (prev_line_seq, prev_line_scroll, prev_line_top, False)
                    self.conv_list.setCurrentRow(restore_conv_row)
                    self.conv_list.verticalScrollBar().setValue(prev_conv_scroll)
            else:
                self._pending_conv_line_restore = (prev_line_seq, prev_line_scroll, prev_line_top, preserve_selection and prev_line_seq is not None)
                self.conv_list.setCurrentRow(restore_conv_row)
                if fmode == "lock_current" and prev_conv_top is not None:
                    cur_citem = self.conv_list.item(restore_conv_row)
                    new_ctop = self.conv_list.visualItemRect(cur_citem).top() if cur_citem else prev_conv_top
                    sb_c = self.conv_list.verticalScrollBar()
                    sb_c.setValue(max(0, prev_conv_scroll + (new_ctop - prev_conv_top)))
                elif fmode == "scroll_top_keep":
                    self.conv_list.verticalScrollBar().setValue(0)
                else:
                    self.conv_list.verticalScrollBar().setValue(prev_conv_scroll)
            if self.conv_lines.count() == 0:
                self._on_conv_selected(self.conv_list.currentRow())
        else:
            self.conv_lines.clear()

    def _show_conv_editor_popup(self) -> None:
        old = getattr(self, "_conv_editor_dlg", None)
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        dlg = QDialog(self)
        dlg.setWindowTitle(self._tr("dlg_editor_title"))
        dlg.setWindowFlags(Qt.WindowType.Tool | Qt.WindowStaysOnTopHint)
        dlg.setStyleSheet(DARK_QSS)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)
        b_merge = QPushButton(self._tr("btn_merge"))
        b_merge.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b_merge.clicked.connect(self._merge_conv_with_prev)
        b_split = QPushButton(self._tr("btn_split"))
        b_split.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b_split.clicked.connect(self._split_conv_at_line)
        b_fix = QPushButton(self._tr("btn_speaker"))
        b_fix.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        b_fix.clicked.connect(self._fix_selected_line_speaker)
        b_close = QPushButton(self._tr("btn_close"))
        b_close.clicked.connect(dlg.close)
        lay.addWidget(b_merge)
        lay.addWidget(b_split)
        lay.addWidget(b_fix)
        lay.addWidget(b_close)
        pos = self.btn_conv_editor.mapToGlobal(QPoint(0, self.btn_conv_editor.height() + 4))
        dlg.move(max(10, pos.x() - 120), pos.y())
        self._conv_editor_dlg = dlg
        dlg.show()

    def _merge_conv_with_prev(self) -> None:
        row = self.conv_list.currentRow()
        if row < 0 or row + 1 >= self.conv_list.count():
            return
        cur_gid = str(self.conv_list.item(row).data(0, Qt.ItemDataRole.UserRole + 1) or "")
        prev_gid = str(self.conv_list.item(row + 1).data(0, Qt.ItemDataRole.UserRole + 1) or "")
        if not cur_gid or not prev_gid or cur_gid == prev_gid:
            return
        self.db.add_group_override("merge", prev_gid, {"source_group_id": cur_gid})
        self._refresh_conversations()

    def _split_conv_at_line(self) -> None:
        lrow = self.conv_lines.currentRow()
        if lrow <= 0:
            return
        ev = self.conv_lines.item(lrow).data(Qt.ItemDataRole.UserRole) or {}
        uid = str(ev.get("event_uid") or "")
        if not uid:
            return
        self.db.add_group_override("split", uid, {})
        self._refresh_conversations()

    def _fix_selected_line_speaker(self) -> None:
        ev = self.selected_event
        if not ev or not ev.get("event_uid"):
            return
        cur_spk = self._short_speaker(ev.get("speaker_ru", ""))
        new_spk, ok = QInputDialog.getText(self, "Исправить говорящего", "Имя говорящего (или 'Генри'):", text=cur_spk)
        if not ok or not new_spk.strip():
            return
        nm = new_spk.strip()
        is_hero = nm.casefold() in {"генри", "henry", "jindrich", "индржих"}
        self.db.add_group_override(
            "speaker_fix",
            str(ev["event_uid"]),
            {
                "speaker_ru": "Генри (Герой)" if is_hero else f"{nm} (NPC)",
                "speaker_en": "Henry (Hero)" if is_hero else f"{nm} (NPC)",
                "role": "protagonist" if is_hero else "npc",
                "speaker_id": "hero:henry" if is_hero else f"user:{nm.casefold()}",
            },
        )
        self.events = self.db.get_events()
        self._apply_filter()
        self._refresh_conversations()

    def _on_conv_follow_changed(self) -> None:
        if not hasattr(self, "cmb_conv_follow"):
            return
        self._conv_follow_mode = str(self.cmb_conv_follow.currentData() or "scroll_top_keep")
        save_capture_settings({"conv_follow_mode": self._conv_follow_mode}, self.db.db_path.parent)
        if self._conv_follow_mode == "follow_new":
            self._force_conv_follow_once = True
        self._refresh_conversations()

    def _toggle_conv_sort(self) -> None:
        self._conv_newest_first = not getattr(self, "_conv_newest_first", False)
        self.btn_conv_sort.setText(self._tr("sort_new" if self._conv_newest_first else "sort_old"))
        save_capture_settings({"conv_newest_first": self._conv_newest_first}, self.db.db_path.parent)
        row = self.conv_list.currentRow()
        if row >= 0:
            prev_line_item = self.conv_lines.currentItem()
            prev_line_ev = prev_line_item.data(Qt.ItemDataRole.UserRole) if prev_line_item else None
            prev_line_seq = (prev_line_ev.get("event_uid") or prev_line_ev.get("sequence_in_profile")) if prev_line_ev else None
            self._pending_conv_line_restore = (prev_line_seq, self.conv_lines.verticalScrollBar().value(), None)
            self._on_conv_selected(row)

    def _on_conv_tree_item_clicked(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        if item is None:
            return
        kind = item.data(0, Qt.ItemDataRole.UserRole + 4)
        if kind == "conv_hdr":
            if getattr(self, "_active_choice_slice_uid", None) is not None:
                self._active_choice_slice_uid = None
                self._on_conv_selected(self.conv_list.currentRow())
            return
        if kind == "choice_summary":
            return
        if kind == "choice_slice":
            payload = item.data(0, Qt.ItemDataRole.UserRole + 5)
            if isinstance(payload, tuple) and len(payload) == 2:
                flat_idx, choice_uid = payload
                self._active_choice_slice_uid = choice_uid or None
                self.conv_list.blockSignals(True)
                self.conv_list.setCurrentItem(item)
                self.conv_list.blockSignals(False)
                self._on_conv_selected(flat_idx)
            return
        ckey = item.data(0, Qt.ItemDataRole.UserRole + 2)
        if isinstance(ckey, str):
            self._active_choice_slice_uid = None
            vers = getattr(self, "_conv_char_versions", {}).get(ckey) or []
            if vers:
                self.conv_list.setCurrentRow(vers[0]["flat_idx"])

    def _update_conv_version_bar(self, row: int) -> None:
        if not hasattr(self, "conv_version_bar"):
            return
        while self.conv_version_lay.count():
            it = self.conv_version_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        ckey = getattr(self, "_conv_flat_to_char", {}).get(row)
        vers = getattr(self, "_conv_char_versions", {}).get(ckey or "", []) if ckey else []
        if not vers:
            self.conv_version_bar.setVisible(False)
            return
        lbl = QLabel(self._tr("lbl_dialogs"))
        lbl.setStyleSheet("color: #c8bfa8; font-weight: bold;")
        self.conv_version_lay.addWidget(lbl)
        for v in vers[:20]:
            btn = QPushButton(str(v["ver"]))
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setMinimumWidth(36)
            btn.setMaximumWidth(64)
            btn.setToolTip(self._tr("tip_conv_ver", ver=v["ver"], dt=v["dt"], count=v["count"]))
            is_cur = (v["flat_idx"] == row)
            if is_cur:
                btn.setStyleSheet("QPushButton { background-color: #6b5220; color: #ffe699; border: 1px solid #f5d97e; font-weight: bold; padding: 3px 6px; }")
            else:
                btn.setStyleSheet("QPushButton { padding: 3px 6px; }")
            btn.clicked.connect(lambda _c=False, idx=v["flat_idx"]: self.conv_list.setCurrentRow(idx))
            self.conv_version_lay.addWidget(btn)
        self.conv_version_lay.addStretch(1)
        self.conv_version_bar.setVisible(True)

    def _on_conv_selected(self, row: int) -> None:
        self._update_conv_version_bar(row)
        restore_info = getattr(self, "_pending_conv_line_restore", None)
        self._pending_conv_line_restore = None
        fmode = getattr(self, "_conv_follow_mode", "scroll_top_keep")
        newest_first = getattr(self, "_conv_newest_first", False)
        self.conv_lines.blockSignals(True)
        self.conv_lines.clear()
        for side in self.conv_sides:
            side["text"].clear()
        if row < 0:
            self.conv_lines.blockSignals(False)
            return
        evs = self.conv_list.item(row).data(0, Qt.ItemDataRole.UserRole) or []
        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
        mode = str((self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all") or "all")
        filter_mode = self._is_search_filter_mode()
        indexed = list(enumerate(evs, start=1))
        slice_uid = getattr(self, "_active_choice_slice_uid", None)
        if slice_uid:
            start_pos = next((i for i, (_n, e) in enumerate(indexed) if str(e.get("event_uid") or "") == slice_uid), None)
            if start_pos is not None:
                end_pos = len(indexed)
                for j in range(start_pos + 1, len(indexed)):
                    ej = indexed[j][1]
                    if ej.get("source_kind") == "player_choice" or ej.get("interaction_type") == "player_choice":
                        end_pos = j
                        break
                indexed = indexed[start_pos:end_pos]
        if newest_first:
            indexed.reverse()
        restore_line_row = 0
        first_search_row: int | None = None
        prim_code = self.lane_widgets[0]["combo"].currentData() if hasattr(self, "lane_widgets") and self.lane_widgets else "ru"
        for idx, ev in indexed:
            is_match = bool(q and self._event_matches_search(ev, q, mode))
            if q and filter_mode and not is_match:
                continue
            txt = self._get_event_text(ev, prim_code) or self._get_event_text(ev, "ru") or self._get_event_text(ev, "en") or ""
            dt_part = f" [{ev['world_datetime']}]" if ev.get("world_datetime") else ""
            is_choice = ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice"
            rep = int(ev.get("_repeat_count") or 1)
            rep_sfx = f" [×{rep}]" if rep > 1 else ""
            if is_choice:
                conf = str(ev.get("grouping_confidence") or "")
                lbl = f"{idx}.{dt_part} {self._tr('spk_henry_choice')}{rep_sfx}: {txt}"
                it = QListWidgetItem(lbl)
                it.setBackground(QBrush(QColor("#1a3424")))
                it.setForeground(QBrush(QColor("#e0b86e" if conf == "uncertain" else "#ffd966")))
                _f_ch = it.font()
                _f_ch.setBold(True)
                it.setFont(_f_ch)
                if conf == "uncertain":
                    it.setToolTip(self._tr("tip_choice_uncertain"))
                elif conf == "cancelled":
                    it.setToolTip(self._tr("tip_choice_cancelled"))
            else:
                spk_short = self._format_speaker_for_display(ev)
                spk_part = f" {spk_short}:" if spk_short else ""
                it = QListWidgetItem(f"{idx}.{dt_part}{spk_part} {txt}")
                if ev.get("role") == "protagonist":
                    it.setForeground(QBrush(QColor("#8be89e")))
                elif ev.get("role") == "npc":
                    it.setForeground(QBrush(QColor("#8ccbff")))
            it.setData(Qt.ItemDataRole.UserRole, ev)
            if q and self._event_matches_search(ev, q, mode):
                it.setData(Qt.ItemDataRole.UserRole + 3, True)
                it.setBackground(QBrush(QColor("#3c3114")))
                if first_search_row is None:
                    first_search_row = self.conv_lines.count()
            self.conv_lines.addItem(it)
            if restore_info is not None and restore_info[0] != "__FOLLOW_NEW__":
                ev_key = ev.get("event_uid") or ev.get("sequence_in_profile")
                if restore_info[0] is not None and ev_key == restore_info[0]:
                    restore_line_row = self.conv_lines.count() - 1
        self.conv_lines.blockSignals(False)
        cnt = self.conv_lines.count()
        if cnt > 0:
            if q and not filter_mode and first_search_row is not None:
                self.conv_lines.setCurrentRow(first_search_row)
                self.conv_lines.scrollToItem(self.conv_lines.item(first_search_row), QListWidget.ScrollHint.PositionAtCenter)
            elif restore_info is not None and restore_info[0] == "__FOLLOW_NEW__":
                target_row = 0 if newest_first else (cnt - 1)
                self.conv_lines.setCurrentRow(target_row)
                self.conv_lines.scrollToItem(
                    self.conv_lines.item(target_row),
                    QListWidget.ScrollHint.PositionAtTop if newest_first else QListWidget.ScrollHint.PositionAtBottom,
                )
            else:
                self.conv_lines.setCurrentRow(restore_line_row)
                if restore_info is not None:
                    center_item = bool(restore_info[3]) if len(restore_info) > 3 else False
                    if center_item:
                        self.conv_lines.scrollToItem(
                            self.conv_lines.item(restore_line_row),
                            QListWidget.ScrollHint.PositionAtCenter,
                        )
                    else:
                        prev_scroll = restore_info[1]
                        prev_top = restore_info[2] if len(restore_info) > 2 else None
                        if fmode == "lock_current" and prev_top is not None:
                            cur_litem = self.conv_lines.item(restore_line_row)
                            new_top = self.conv_lines.visualItemRect(cur_litem).top() if cur_litem else prev_top
                            self.conv_lines.verticalScrollBar().setValue(max(0, prev_scroll + (new_top - prev_top)))
                        elif fmode == "scroll_top_keep":
                            self.conv_lines.verticalScrollBar().setValue(0 if newest_first else self.conv_lines.verticalScrollBar().maximum())
                        else:
                            self.conv_lines.verticalScrollBar().setValue(prev_scroll)

    def _on_conv_line_selected(self, row: int) -> None:
        if row < 0:
            for side in self.conv_sides:
                side["text"].clear()
            return
        it = self.conv_lines.item(row)
        ev = it.data(Qt.ItemDataRole.UserRole) if it else None
        if not ev:
            return
        self.selected_event = ev
        self._render_conv_detail()

    def _render_conv_detail(self) -> None:
        ev = self.selected_event
        if not ev:
            return
        vstat = self._get_cached_voice_pack_status()
        self._refresh_all_lang_combos()
        is_choice_no_audio = (ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice") and not ev.get("voice_path")
        for side in self.conv_sides:
            code = side["combo"].currentData()
            txt = self._get_event_text(ev, code) or self._tr("no_translation")
            side["text"].setPlainText(txt)
            can_play = (not is_choice_no_audio) and bool(self.game_dir and code in VOICE_LANG_FOLDERS and vstat.get(code, {}).get("installed"))
            side["play"].setEnabled(can_play)
            side["play"].setText(self._tr("btn_listen") if can_play else (self._tr("choice_no_audio") if is_choice_no_audio else self._tr("no_audio")))
        self._update_vocab_buttons()

    def _open_feed_event_in_conv(self, target_ev: dict) -> None:
        target_seq = int(target_ev.get("sequence_in_profile") or 0)
        target_sec = "hero" if target_ev.get("role") == "protagonist" else None
        for g in getattr(self, "_last_conv_groups", []):
            if any(int(gev.get("sequence_in_profile") or 0) == target_seq for gev in (g.get("all_events") or g.get("events") or [])):
                target_sec = self._group_section(g)
                break
        if target_sec:
            self._set_conv_section(target_sec)
        self.tabs.setCurrentWidget(self.tab_convs)
        def _seq_match(e: dict) -> bool:
            return any(int(ce.get("sequence_in_profile") or 0) == target_seq for ce in (e.get("_collapsed_events") or [e]))
        for crow in range(self.conv_list.count()):
            cevs = self.conv_list.item(crow).data(0, Qt.ItemDataRole.UserRole) or []
            if any(_seq_match(e) for e in cevs):
                self.conv_list.setCurrentRow(crow)
                c_it = self.conv_list.item(crow)
                if c_it is not None:
                    self.conv_list.scrollToItem(c_it, QTreeWidget.ScrollHint.PositionAtCenter)
                for lrow in range(self.conv_lines.count()):
                    lev = self.conv_lines.item(lrow).data(Qt.ItemDataRole.UserRole) or {}
                    if _seq_match(lev):
                        lit = self.conv_lines.item(lrow)
                        self.conv_lines.setCurrentRow(lrow)
                        if lit is not None:
                            self.conv_lines.scrollToItem(lit, QListWidget.ScrollHint.PositionAtCenter)
                        break
                break

    def _open_conv_line_in_feed(self) -> None:
        if not self.selected_event:
            return
        target_seq = int(self.selected_event.get("sequence_in_profile") or 0)
        self.tabs.setCurrentIndex(0)
        for i in range(self.ev_list.count()):
            ev = self.ev_list.item(i).data(Qt.ItemDataRole.UserRole)
            if ev and int(ev.get("sequence_in_profile") or 0) == target_seq:
                self.ev_list.setCurrentRow(i)
                break
