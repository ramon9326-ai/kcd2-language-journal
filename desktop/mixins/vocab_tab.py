"""Lane playback, vocabulary saving, and Vocabulary tab mixin for MainWindow."""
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
    QTextEdit,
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


class VocabTabMixin:
    def _play_lane(self, lane_idx: int) -> None:
        self._play_code(self.lane_widgets[lane_idx]["combo"].currentData())

    def _resolve_active_tab_event(self) -> dict | None:
        """Always resolve the exact selected event from the currently active tab."""
        cur_tab = self.tabs.currentWidget() if hasattr(self, "tabs") else None
        if cur_tab is getattr(self, "tab_convs", None):
            it = self.conv_lines.currentItem()
            ev = it.data(Qt.ItemDataRole.UserRole) if it else None
            if isinstance(ev, dict) and "sequence_in_profile" in ev:
                self.selected_event = ev
                return ev
        elif cur_tab is getattr(self, "tab_feed", None):
            it = self.ev_list.currentItem()
            data = it.data(Qt.ItemDataRole.UserRole) if it else None
            if isinstance(data, dict) and "_group_key" not in data and "sequence_in_profile" in data:
                self.selected_event = data
                return data
        return self.selected_event

    def _play_code(self, code: str) -> None:
        ev = self._resolve_active_tab_event()
        if not ev or not self.game_dir:
            return
        vlang = VOICE_LANG_FOLDERS.get(code)
        if not vlang:
            return
        self._last_played_code = code
        self._last_play_from_vocab = False
        ctx = self.db.get_active_context()
        self.lbl_pos.setText(self._tr("loading_voice"))
        self.btn_pause.setText(self._tr("btn_pause"))
        self.audio.submit(
            [
                {
                    "command": "load",
                    "sequence": int(ev["sequence_in_profile"]),
                    "event_uid": str(ev.get("event_uid") or ""),
                    "context_key": f"{ctx['profile_id']}:{ctx['playthrough_id']}",
                    "language": vlang,
                    "records": str(self.records_jsonl),
                },
                {"command": "play"},
            ],
            tag="play_clip",
            replace_tag=True,
        )

    def _save_lane_to_vocab(self, lane_idx: int) -> None:
        lw = self.lane_widgets[lane_idx]
        self._save_code_to_vocab(lw["combo"].currentData(), lw["text"])

    def _save_code_to_vocab(self, code: str, text_widget: QTextEdit) -> None:
        if not self.selected_event:
            return
        cur = text_widget.textCursor()
        sel = cur.selectedText().strip() or text_widget.toPlainText().strip()
        user_tr, ok = QInputDialog.getText(self, "В словарь", f"Перевод / заметка для «{sel[:40]}»:")
        if not ok:
            return
        self.db.save_vocabulary_card(
            event_uid=self.selected_event["event_uid"],
            sequence_in_profile=self.selected_event["sequence_in_profile"],
            text_key=self.selected_event["text_key"],
            selected_text=sel,
            source_lang=code,
            user_translation=user_tr,
            ab_start_s=self.ab_start_s,
            ab_end_s=self.ab_end_s,
            translations=self.selected_event.get("translations") or {},
        )
        self._refresh_vocab()

    def _refresh_vocab(self) -> None:
        prev_item = self.vocab_list.currentItem()
        prev_card = prev_item.data(Qt.ItemDataRole.UserRole) if prev_item else None
        prev_vocab_id = (prev_card or {}).get("vocab_id") if isinstance(prev_card, dict) else None
        prev_scroll = self.vocab_list.verticalScrollBar().value()
        self.vocab_list.blockSignals(True)
        self.vocab_list.clear()
        self._vocab_keys.clear()
        for side in self.vocab_sides:
            side["text"].clear()
        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
        mode = str((self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all") or "all")
        ev_by_uid = {str(e.get("event_uid") or ""): e for e in self.events if e.get("event_uid")}
        restore_row = 0
        for card in self.db.get_vocabulary():
            if q:
                linked_ev = ev_by_uid.get(str(card.get("event_uid") or ""), {})
                if mode == "speaker":
                    hay = " ".join(
                        str(linked_ev.get(k, "")) for k in ("speaker_ru", "speaker_en", "speaker_cs", "speaker_pl")
                    ).lower()
                elif mode == "datetime":
                    hay = f"{card.get('created_at', '')} {card.get('updated_at', '')} {linked_ev.get('world_datetime', '')}".lower()
                else:
                    hay = " ".join([
                        str(card.get("selected_text", "")),
                        str(card.get("user_translation", "")),
                        str(card.get("note", "")),
                        str(card.get("text_key", "")),
                        *(v[0] if isinstance(v, list) and v else str(v) for v in (card.get("translations") or {}).values()),
                    ]).lower()
                if q not in hay:
                    continue
            lang_c = str(card.get("source_lang") or "")
            if card.get("event_uid"):
                self._vocab_keys.add((str(card["event_uid"]), lang_c))
            if card.get("sequence_in_profile") is not None:
                self._vocab_keys.add((f"seq:{card['sequence_in_profile']}", lang_c))
            it = QListWidgetItem(
                f"[{card['source_lang']}] {card['selected_text']} → {card['user_translation']} ({card['status']}, A={card['ab_start_s']:.1f}s B={card['ab_end_s']:.1f}s)"
            )
            it.setData(Qt.ItemDataRole.UserRole, card)
            row_idx = self.vocab_list.count()
            self.vocab_list.addItem(it)
            if prev_vocab_id and card.get("vocab_id") == prev_vocab_id:
                restore_row = row_idx
        self.vocab_list.blockSignals(False)
        if self.vocab_list.count() > 0:
            self.vocab_list.setCurrentRow(restore_row)
            self.vocab_list.verticalScrollBar().setValue(prev_scroll)
        self._update_vocab_buttons()

    def _on_vocab_selected(self, row: int) -> None:
        if row < 0:
            self.selected_vocab_card = None
            for side in self.vocab_sides:
                side["text"].clear()
            return
        it = self.vocab_list.item(row)
        self.selected_vocab_card = it.data(Qt.ItemDataRole.UserRole) if it else None
        self._render_vocab_detail()

    def _render_vocab_detail(self) -> None:
        card = self.selected_vocab_card
        if not card:
            return
        vstat = self._get_cached_voice_pack_status()
        self._refresh_all_lang_combos()
        for side in self.vocab_sides:
            code = side["combo"].currentData()
            txt = self._get_event_text(card, code) or self._tr("no_translation")
            side["text"].setPlainText(txt)
            can_play = bool(self.game_dir and int(card.get("sequence_in_profile") or 0) > 0 and code in VOICE_LANG_FOLDERS and vstat.get(code, {}).get("installed"))
            side["play"].setEnabled(can_play)
            side["play"].setText(self._tr("btn_listen") if can_play else self._tr("no_audio"))

    def _play_vocab_code(self, code: str) -> None:
        card = self.selected_vocab_card
        if not card or not self.game_dir:
            return
        vlang = VOICE_LANG_FOLDERS.get(code)
        seq = int(card.get("sequence_in_profile") or 0)
        if not vlang or seq <= 0:
            return
        self._last_played_code = code
        self._last_play_from_vocab = True
        ctx = self.db.get_active_context()
        cmd_obj = {
            "command": "load",
            "sequence": seq,
            "context_key": f"{ctx['profile_id']}:{ctx['playthrough_id']}",
            "language": vlang,
            "records": str(self.records_jsonl),
        }
        if card.get("event_uid"):
            cmd_obj["event_uid"] = str(card["event_uid"])
        self.lbl_pos.setText(self._tr("loading_voice"))
        self.btn_pause.setText(self._tr("btn_pause"))
        self.audio.submit([cmd_obj, {"command": "play"}], tag="play_clip", replace_tag=True)
