"""Lane playback, vocabulary saving, and Vocabulary tab mixin for MainWindow."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QInputDialog,
    QListWidgetItem,
    QTextEdit,
)

from journal_store import (
    VOICE_LANG_FOLDERS,
)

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
        self._autoplay_last_seq = int(ev.get("sequence_in_profile") or 0)
        self._autoplay_waiting_for_next = False
        ctx = self.db.get_active_context()
        self._ensure_event_in_records_jsonl(ev, ctx)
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

    def _prompt_vocab_save(
        self,
        selected_text: str,
        default_translation: str = "",
        default_category: str = "",
    ) -> tuple[str, str] | None:
        from PySide6.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QVBoxLayout

        dlg = QDialog(self)
        dlg.setWindowTitle("В словарь")
        dlg.setMinimumWidth(440)
        lay = QVBoxLayout(dlg)
        lbl = QLabel(f"Фраза: «{selected_text[:90]}»")
        lbl.setWordWrap(True)
        lay.addWidget(lbl)

        form = QFormLayout()
        tr_edit = QLineEdit(default_translation)
        form.addRow("Перевод / заметка:", tr_edit)

        cat_combo = QComboBox()
        cat_combo.setEditable(True)
        seen_cats: set[str] = set()
        if default_category.strip():
            cat_combo.addItem(default_category.strip())
            seen_cats.add(default_category.strip())
        for cat in self.db.get_vocabulary_categories():
            if cat not in seen_cats:
                cat_combo.addItem(cat)
                seen_cats.add(cat)
        cat_combo.addItem("Общий (без категории)")
        if default_category.strip():
            cat_combo.setCurrentText(default_category.strip())
        elif seen_cats:
            cat_combo.setCurrentIndex(0)
        else:
            cat_combo.setCurrentText("")
        form.addRow("Словарь / категория:", cat_combo)
        lay.addLayout(form)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return None
        chosen_cat = cat_combo.currentText().strip()
        if chosen_cat == "Общий (без категории)":
            chosen_cat = ""
        return tr_edit.text().strip(), chosen_cat

    def _save_code_to_vocab(self, code: str, text_widget: QTextEdit) -> None:
        from PySide6.QtWidgets import QMessageBox

        if not self.selected_event:
            return
        ev_uid = str(self.selected_event.get("event_uid") or "")
        if ev_uid and (ev_uid, str(code)) in getattr(self, "_vocab_keys", set()):
            QMessageBox.information(self, "В словарь", "Эта фраза уже добавлена в словарь.")
            return
        cur = text_widget.textCursor()
        sel = cur.selectedText().strip() or text_widget.toPlainText().strip()
        default_cat = str(
            self.selected_event.get("location")
            or self.selected_event.get("speaker_ru")
            or self.selected_event.get("speaker_en")
            or ""
        ).strip()
        res = self._prompt_vocab_save(sel, default_translation="", default_category=default_cat)
        if res is None:
            return
        user_tr, chosen_cat = res
        self.db.save_vocabulary_card(
            event_uid=ev_uid,
            sequence_in_profile=self.selected_event["sequence_in_profile"],
            text_key=self.selected_event["text_key"],
            selected_text=sel,
            source_lang=code,
            user_translation=user_tr,
            ab_start_s=self.ab_start_s,
            ab_end_s=self.ab_end_s,
            translations=self.selected_event.get("translations") or {},
            category=chosen_cat,
        )
        self._refresh_vocab()
        if hasattr(self, "_update_vocab_buttons"):
            self._update_vocab_buttons()

    def _refresh_vocab(self) -> None:
        prev_item = self.vocab_list.currentItem()
        prev_card = prev_item.data(Qt.ItemDataRole.UserRole) if prev_item else None
        prev_vocab_id = (prev_card or {}).get("vocab_id") if isinstance(prev_card, dict) else None
        prev_scroll = self.vocab_list.verticalScrollBar().value()
        self.vocab_list.blockSignals(True)
        self.vocab_list.clear()
        self._vocab_keys.clear()
        if not hasattr(self, "_vocab_text_keys"):
            self._vocab_text_keys: set[tuple[str, str]] = set()
        self._vocab_text_keys.clear()
        for side in self.vocab_sides:
            side["text"].clear()
        all_cards = self.db.get_vocabulary()
        if hasattr(self, "vocab_category_combo"):
            cur_cat_data = self.vocab_category_combo.currentData() or "__all__"
            cat_counts: dict[str, int] = {}
            none_count = 0
            for c in all_cards:
                cat_val = str(c.get("category") or "").strip()
                if cat_val:
                    cat_counts[cat_val] = cat_counts.get(cat_val, 0) + 1
                else:
                    none_count += 1
            self.vocab_category_combo.blockSignals(True)
            self.vocab_category_combo.clear()
            self.vocab_category_combo.addItem(f"Все словари ({len(all_cards)})", "__all__")
            for cat_name in sorted(cat_counts, key=str.casefold):
                self.vocab_category_combo.addItem(f"{cat_name} ({cat_counts[cat_name]})", cat_name)
            if none_count:
                self.vocab_category_combo.addItem(f"Общий / без категории ({none_count})", "__none__")
            idx_restore = self.vocab_category_combo.findData(cur_cat_data)
            self.vocab_category_combo.setCurrentIndex(idx_restore if idx_restore >= 0 else 0)
            self.vocab_category_combo.blockSignals(False)
            selected_cat = self.vocab_category_combo.currentData() or "__all__"
        else:
            selected_cat = "__all__"

        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
        mode = str((self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all") or "all")
        ev_by_uid = {str(e.get("event_uid") or ""): e for e in self.events if e.get("event_uid")}
        restore_row = 0
        for card in all_cards:
            lang_c = str(card.get("source_lang") or "")
            if card.get("event_uid"):
                self._vocab_keys.add((str(card["event_uid"]), lang_c))
            if card.get("text_key"):
                self._vocab_text_keys.add((str(card["text_key"]), lang_c))
            if card.get("sequence_in_profile") is not None and int(card.get("sequence_in_profile") or 0) > 0:
                self._vocab_keys.add((f"seq:{card['sequence_in_profile']}", lang_c))
            card_cat = str(card.get("category") or "").strip()
            if selected_cat == "__none__" and card_cat:
                continue
            if selected_cat not in ("__all__", "__none__") and card_cat != selected_cat:
                continue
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
                        str(card.get("category", "")),
                        str(card.get("text_key", "")),
                        *(v[0] if isinstance(v, list) and v else str(v) for v in (card.get("translations") or {}).values()),
                    ]).lower()
                if q not in hay:
                    continue
            cat_prefix = f"({card_cat}) " if card_cat else ""
            it = QListWidgetItem(
                f"{cat_prefix}[{card['source_lang']}] {card['selected_text']} → {card['user_translation']} ({card['status']}, A={card['ab_start_s']:.1f}s B={card['ab_end_s']:.1f}s)"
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
        if hasattr(self, "_update_lib_vocab_button"):
            self._update_lib_vocab_button()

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
            can_play = bool(
                self.game_dir
                and (int(card.get("sequence_in_profile") or 0) > 0 or bool(card.get("voice_path")))
                and code in VOICE_LANG_FOLDERS
                and vstat.get(code, {}).get("installed")
            )
            side["play"].setEnabled(can_play)
            side["play"].setText(self._tr("btn_listen") if can_play else self._tr("no_audio"))

    def _play_vocab_code(self, code: str) -> None:
        card = self.selected_vocab_card
        if not card or not self.game_dir:
            return
        vlang = VOICE_LANG_FOLDERS.get(code)
        seq = int(card.get("sequence_in_profile") or 0)
        voice_path = str(card.get("voice_path") or "")
        if not vlang or (seq <= 0 and not voice_path):
            return
        if self.game_dir and self.audio.game_dir != self.game_dir:
            self.audio.restart_with_game_dir(self.game_dir)
        self._last_played_code = code
        self._last_play_from_vocab = True
        if seq > 0:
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
        else:
            ev_uid = str(card.get("event_uid") or card.get("text_key") or "vocab")
            rec_path = Path(self.db.db_path).parent / "vocab_playback.jsonl"
            rec_obj = {
                "event_uid": ev_uid,
                "sequence_in_log": 1,
                "sequence_in_profile": 1,
                "text_key": str(card.get("text_key") or ""),
                "voice_path": voice_path,
                "voice_candidates": {},
            }
            rec_path.write_text(json.dumps(rec_obj, ensure_ascii=False) + "\n", encoding="utf-8")
            cmd_obj = {
                "command": "load",
                "sequence": 1,
                "context_key": f"vocab:{card.get('card_id') or ev_uid}",
                "language": vlang,
                "records": str(rec_path),
                "event_uid": ev_uid,
            }
        self.lbl_pos.setText(self._tr("loading_voice"))
        self.btn_pause.setText(self._tr("btn_pause"))
        self.audio.submit([cmd_obj, {"command": "play"}], tag="play_clip", replace_tag=True)
