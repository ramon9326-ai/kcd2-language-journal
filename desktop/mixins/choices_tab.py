"""Choices tab, cross-navigation with conversations, and choice detail mixin for MainWindow."""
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
    from constants import CODE_TO_XML
    from widgets import DARK_QSS, KcdModalDialog
    from process_ipc import _independent_process_env, _spawn_detached_supervisor
except ImportError:
    from desktop.constants import CODE_TO_XML
    from desktop.widgets import DARK_QSS, KcdModalDialog
    from desktop.process_ipc import _independent_process_env, _spawn_detached_supervisor


class ChoicesTabMixin:
    def _set_choice_category(self, cat_code: str) -> None:
        self._active_choice_category = cat_code
        for cc, btn in getattr(self, "choice_cat_btns", {}).items():
            btn.setChecked(cc == cat_code)
        self._refresh_choices_tab()

    def _iter_choice_event_items(self, parent: QTreeWidgetItem | None = None) -> list[QTreeWidgetItem]:
        out: list[QTreeWidgetItem] = []
        if not hasattr(self, "choices_tree"):
            return out
        count = parent.childCount() if parent is not None else self.choices_tree.topLevelItemCount()
        for i in range(count):
            it = parent.child(i) if parent is not None else self.choices_tree.topLevelItem(i)
            if it is None:
                continue
            d = it.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(d, dict) and "selected" not in d:
                out.append(it)
            elif it.childCount() > 0:
                out.extend(self._iter_choice_event_items(it))
        return out

    def _refresh_choices_tab(self) -> None:
        if not hasattr(self, "choices_tree"):
            return
        prev_item = self.choices_tree.currentItem()
        prev_data = prev_item.data(0, Qt.ItemDataRole.UserRole) if prev_item else None
        prev_uid = str(prev_data.get("event_uid") or "") if isinstance(prev_data, dict) else ""
        prev_scroll = self.choices_tree.verticalScrollBar().value()
        expanded_gids: set[str] = set()
        def _collect_expanded(node: QTreeWidgetItem | None = None) -> None:
            cnt = node.childCount() if node is not None else self.choices_tree.topLevelItemCount()
            for idx_n in range(cnt):
                it_n = node.child(idx_n) if node is not None else self.choices_tree.topLevelItem(idx_n)
                if it_n is not None and it_n.isExpanded():
                    gid_n = it_n.data(0, Qt.ItemDataRole.UserRole)
                    if isinstance(gid_n, str):
                        expanded_gids.add(gid_n)
                    _collect_expanded(it_n)
        _collect_expanded()

        self.choices_tree.blockSignals(True)
        self.choices_tree.clear()

        groups = getattr(self, "_last_conv_groups", None)
        if groups is None:
            ctx = self.db.get_active_context()
            overrides = self.db.list_group_overrides(ctx["profile_id"], ctx["playthrough_id"])
            groups = build_conversation_groups(self.events, overrides=overrides)
        choice_groups = [
            g for g in groups
            if any(
                e.get("interaction_type") == "player_choice" or e.get("source_kind") == "player_choice"
                for e in g.get("events", [])
            )
        ]
        # Also include standalone player_choice events if any weren't grouped
        grouped_uids = {
            e.get("event_uid")
            for g in choice_groups
            for e in g.get("events", [])
            if e.get("event_uid")
        }
        orphan_choices = [
            e for e in self.events
            if (e.get("interaction_type") == "player_choice" or e.get("source_kind") == "player_choice")
            and e.get("event_uid") not in grouped_uids
        ]
        if orphan_choices:
            choice_groups.append({
                "conversation_group_id": "__orphan_choices__",
                "group_kind": "other",
                "title": "Прочие развилки",
                "started_at": orphan_choices[0].get("world_datetime", ""),
                "events": orphan_choices,
            })

        def _choice_category(g: dict) -> str:
            if g.get("conversation_group_id") == "__orphan_choices__":
                return "other"
            gk = str(g.get("group_kind") or "dialogue")
            if gk == "quick_interaction":
                return "quick"
            if gk == "dialogue":
                if conversation_character(g, getattr(self, "_character_ru_names", {})):
                    return "dialogue"
                for ev_g in g.get("events") or []:
                    if ev_g.get("role") != "protagonist":
                        return "dialogue"
            return "other"

        def _choice_char_key(g: dict) -> tuple[str, str]:
            if known := conversation_character(g, getattr(self, "_character_ru_names", {})):
                return known[0], f"Диалог с {known[1]}"
            raw_title = str(g.get("title") or "Диалог")
            for ev in g.get("events") or []:
                if ev.get("role") != "protagonist":
                    short = self._short_speaker(ev.get("speaker_ru", ""))
                    if short and not short.casefold().startswith(("мир /", "неизвестный", "npc", "world")):
                        if any("а" <= ch.lower() <= "я" or ch.lower() == "ё" for ch in short):
                            return short.casefold(), f"Диалог с {short}"
            stripped = raw_title
            for pfx in ("Диалог с ", "Диалог: ", "Быстрое взаимодействие: "):
                if stripped.startswith(pfx):
                    stripped = stripped[len(pfx):].strip()
                    break
            disp = (
                f"Диалог с {stripped}"
                if stripped and stripped != "Прочие развилки" and not stripped.startswith(("Диалог", "Быстрое"))
                else raw_title
            )
            return stripped.casefold(), disp

        def _opt_identity(opt: dict) -> str:
            tk = str(opt.get("text_key") or "").strip()
            if tk and not tk.startswith("key_ambiguous"):
                return f"k:{tk}"
            tr = opt.get("translations") or {}
            vals = tr.get("Russian") or tr.get("English") or []
            txt = vals[0] if isinstance(vals, list) and vals else str(opt.get("raw_text") or "")
            return f"t:{' '.join(txt.split()).casefold()}" if txt else ""

        total_choices = 0
        cat_counts = {"all": 0, "dialogue": 0, "quick": 0, "other": 0}
        newest_first = getattr(self, "_choices_newest_first", True)
        iter_groups = reversed(choice_groups) if newest_first else choice_groups
        char_buckets: dict[str, dict] = {}
        char_order: list[str] = []
        for grp in iter_groups:
            raw_ch = [
                e for e in grp.get("events", [])
                if e.get("interaction_type") == "player_choice" or e.get("source_kind") == "player_choice"
            ]
            has_confirmed = any(e.get("grouping_confidence") not in ("uncertain", "cancelled") for e in raw_ch)
            ch_evs = [
                e for e in raw_ch
                if not (has_confirmed and e.get("grouping_confidence") in ("uncertain", "cancelled") and not e.get("voice_path"))
            ]
            if not ch_evs:
                continue
            if newest_first:
                ch_evs = list(reversed(ch_evs))
            ch_evs = collapse_consecutive_choices(ch_evs)
            cat_k = _choice_category(grp)
            total_choices += len(ch_evs)
            cat_counts["all"] += len(ch_evs)
            cat_counts[cat_k] = cat_counts.get(cat_k, 0) + len(ch_evs)
            ckey, cdisp = _choice_char_key(grp)
            bkey = f"{cat_k}:{ckey}"
            if bkey not in char_buckets:
                char_buckets[bkey] = {"cat": cat_k, "title": cdisp, "evs": [], "convs": []}
                char_order.append(bkey)
            elif "Диалог с " in cdisp and any("а" <= ch.lower() <= "я" or ch.lower() == "ё" for ch in cdisp):
                char_buckets[bkey]["title"] = cdisp
            char_buckets[bkey]["evs"].extend(ch_evs)
            char_buckets[bkey]["convs"].append({
                "dt": grp.get("started_at") or ch_evs[0].get("world_datetime", ""),
                "evs": ch_evs,
                "first_uid": ch_evs[0].get("event_uid", ""),
            })

        if hasattr(self, "choice_cat_btns"):
            loc = getattr(self, "_ui_loc", "ru")
            cat_btn_i18n = {
                "all": self._tr("role_all"),
                "dialogue": {"ru": "Диалоги с персонажами", "en": "Character Dialogues", "cs": "Rozhovory s postavami", "pl": "Rozmowy z postaciami"}.get(loc, "Character Dialogues"),
                "quick": self._tr("sec_quick"),
                "other": self._tr("other_choices"),
            }
            for cc, btn in self.choice_cat_btns.items():
                btn.setText(f"{cat_btn_i18n[cc]} ({cat_counts.get(cc, 0)})")

        # Index all selected options across all choice events for yellow cross-reference highlights
        selected_history: dict[str, list[dict]] = {}
        self._choice_char_versions: dict[str, list[dict]] = {}
        self._choice_uid_to_char: dict[str, str] = {}
        for bkey in char_order:
            bucket = char_buckets[bkey]
            convs_chron = list(bucket["convs"])
            if newest_first:
                convs_chron.reverse()
            ver_list: list[dict] = []
            for idx_c, cinfo in enumerate(convs_chron, start=1):
                ver_list.append({
                    "ver": idx_c,
                    "first_uid": cinfo["first_uid"],
                    "dt": cinfo["dt"],
                    "count": len(cinfo["evs"]),
                })
                for cev in cinfo["evs"]:
                    uid_c = str(cev.get("event_uid") or "")
                    if uid_c:
                        self._choice_uid_to_char[uid_c] = bkey
                    if cev.get("grouping_confidence") == "cancelled":
                        continue
                    for opt in cev.get("choice_options") or []:
                        if opt.get("selected"):
                            okey = _opt_identity(opt)
                            if okey:
                                selected_history.setdefault(okey, []).append({
                                    "event_uid": uid_c,
                                    "choice_node_id": str(cev.get("choice_node_id") or "В?"),
                                    "world_datetime": cev.get("world_datetime", ""),
                                    "conv_version": idx_c,
                                    "char_title": bucket["title"],
                                })
            self._choice_char_versions[bkey] = list(reversed(ver_list))

        q_choice = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
        q_mode = str((self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all") or "all")

        def _choice_matches(ev: dict, char_title: str) -> bool:
            if not q_choice:
                return True
            if q_mode == "speaker":
                return q_choice in char_title.lower() or self._event_matches_search(ev, q_choice, q_mode)
            if self._event_matches_search(ev, q_choice, q_mode):
                return True
            if q_mode == "all":
                if q_choice in char_title.lower():
                    return True
                for opt in ev.get("choice_options") or []:
                    o_tr = opt.get("translations") or {}
                    parts = [
                        str(opt.get("text_key") or ""),
                        str(opt.get("raw_text") or ""),
                        *(v[0] if isinstance(v, list) and v else str(v) for v in o_tr.values()),
                    ]
                    if q_choice in " ".join(parts).lower():
                        return True
            return False

        filter_mode = self._is_search_filter_mode()
        active_cat = getattr(self, "_active_choice_category", "all")
        first_choice_match: list[QTreeWidgetItem | None] = [None]
        prim_code = self.lane_widgets[0]["combo"].currentData() if hasattr(self, "lane_widgets") and self.lane_widgets else "ru"

        cat_prefix = {
            "dialogue": "💬 ",
            "quick": "⚡ ",
            "other": "🔀 ",
        }

        for bkey in char_order:
            bucket = char_buckets[bkey]
            cat_k = bucket["cat"]
            if active_cat != "all" and cat_k != active_cat:
                continue
            ch_evs = collapse_consecutive_choices(
                [ev for ev in bucket["evs"] if (not filter_mode or _choice_matches(ev, bucket["title"]))]
            )
            if not ch_evs:
                continue
            gid = f"ch_char_{bkey}"
            g_title = self._localize_group_title(bucket["title"])
            if active_cat == "all":
                g_title = f"{cat_prefix.get(cat_k, '')}{g_title}"
            grp_item = QTreeWidgetItem([self._tr("tree_choice_hdr", title=g_title, convs=len(bucket["convs"]), choices=len(ch_evs))])
            grp_item.setData(0, Qt.ItemDataRole.UserRole, gid)
            grp_item.setForeground(0, QBrush(QColor("#ffe699")))
            self.choices_tree.addTopLevelItem(grp_item)

            for ev in ch_evs:
                ch_tag = str(ev.get("choice_node_id") or "В?")
                conf = str(ev.get("grouping_confidence") or "")
                tag_suffix = " ?" if conf == "uncertain" else (" ✕" if conf == "cancelled" else "")
                rep = int(ev.get("_repeat_count") or 1)
                rep_sfx = f" ×{rep}" if rep > 1 else ""
                sel_txt = self._get_event_text(ev, prim_code) or self._get_event_text(ev, "ru") or self._get_event_text(ev, "en") or "<без текста>"
                dt_part = f" [{ev['world_datetime']}]" if ev.get("world_datetime") else ""
                ch_item = QTreeWidgetItem([f"[{ch_tag}{tag_suffix}{rep_sfx}]{dt_part} {sel_txt}"])
                ch_item.setData(0, Qt.ItemDataRole.UserRole, ev)
                ch_item.setForeground(0, QBrush(QColor("#ffcf6e")))
                if q_choice and _choice_matches(ev, bucket["title"]):
                    ch_item.setData(0, Qt.ItemDataRole.UserRole + 3, True)
                    ch_item.setBackground(0, QBrush(QColor("#3c3114")))
                    if first_choice_match[0] is None:
                        first_choice_match[0] = ch_item
                grp_item.addChild(ch_item)

                opts = ev.get("choice_options") or []
                prim_xml = CODE_TO_XML.get(prim_code, "Russian")
                for opt in opts:
                    o_idx = int(opt.get("index", 0)) + 1
                    is_sel = bool(opt.get("selected"))
                    o_tr = opt.get("translations") or {}
                    opt_vals = o_tr.get(prim_xml) or o_tr.get("Russian") or o_tr.get("English") or []
                    o_txt = opt_vals[0] if isinstance(opt_vals, list) and opt_vals else (opt.get("raw_text") or "")
                    okey = _opt_identity(opt)
                    prior_matches = [
                        m for m in selected_history.get(okey, [])
                        if m["event_uid"] != str(ev.get("event_uid") or "")
                    ] if (not is_sel and okey) else []
                    if is_sel:
                        mark = "?" if conf == "uncertain" else ("✕" if conf == "cancelled" else "✓")
                    else:
                        mark = "★" if prior_matches else "○"
                    opt_item = QTreeWidgetItem([f"  {mark} {o_idx}. {o_txt}"])
                    opt_payload = {
                        "event_uid": ev.get("event_uid", ""),
                        "choice_node_id": ch_tag,
                        "world_datetime": ev.get("world_datetime", ""),
                        "text_key": opt.get("text_key") or ev.get("text_key") or "",
                        "translations": o_tr,
                        "selected": is_sel,
                        "previously_selected_matches": prior_matches,
                    }
                    opt_item.setData(0, Qt.ItemDataRole.UserRole, opt_payload)
                    if is_sel:
                        color_hex = "#e0b86e" if conf == "uncertain" else ("#c97a7a" if conf == "cancelled" else "#a6e278")
                        opt_item.setForeground(0, QBrush(QColor(color_hex)))
                        if conf == "uncertain":
                            opt_item.setToolTip(0, self._tr("tip_choice_uncertain"))
                        elif conf == "cancelled":
                            opt_item.setToolTip(0, self._tr("tip_choice_cancelled"))
                    elif prior_matches:
                        opt_item.setForeground(0, QBrush(QColor("#ffcf6e")))
                        opt_item.setToolTip(0, self._tr("tip_choice_prior", count=len(prior_matches)))
                    opt_item.setExpanded(False)
                    ch_item.addChild(opt_item)
                ch_item.setExpanded(True)
            grp_item.setExpanded((gid in expanded_gids) if expanded_gids else True)

        self.lbl_choices_count.setText(self._tr("choices_count", count=total_choices))
        self.choices_tree.blockSignals(False)
        if q_choice and not filter_mode and first_choice_match[0] is not None:
            m_it = first_choice_match[0]
            p_it = m_it.parent()
            while p_it is not None:
                p_it.setExpanded(True)
                p_it = p_it.parent()
            m_it.setExpanded(True)
            self.choices_tree.setCurrentItem(m_it)
            self.choices_tree.scrollToItem(m_it, QTreeWidget.ScrollHint.PositionAtCenter)
        else:
            self._apply_choices_follow_and_scroll(prev_uid, prev_scroll)
        self._update_choice_version_bar(self.choices_tree.currentItem())
        self._render_choice_detail()

    def _toggle_choices_sort(self) -> None:
        self._choices_newest_first = not getattr(self, "_choices_newest_first", True)
        if hasattr(self, "btn_choices_sort"):
            self.btn_choices_sort.setText(self._tr("sort_new" if self._choices_newest_first else "sort_old"))
        save_capture_settings({"choices_newest_first": self._choices_newest_first}, self.db.db_path.parent)
        self._refresh_choices_tab()

    def _on_choices_follow_changed(self) -> None:
        if not hasattr(self, "cmb_choices_follow"):
            return
        self._choices_follow_mode = str(self.cmb_choices_follow.currentData() or "follow_new")
        save_capture_settings({"choices_follow_mode": self._choices_follow_mode}, self.db.db_path.parent)
        if self._choices_follow_mode == "follow_new":
            self._force_choices_follow_once = True
        self._refresh_choices_tab()

    def _find_choice_tree_item(self, event_uid: str) -> QTreeWidgetItem | None:
        if not event_uid or not hasattr(self, "choices_tree"):
            return None
        for ch in self._iter_choice_event_items():
            d = ch.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(d, dict) and (
                d.get("event_uid") == event_uid
                or any(ce.get("event_uid") == event_uid for ce in (d.get("_collapsed_events") or []))
            ):
                return ch
        return None

    def _apply_choices_follow_and_scroll(self, prev_uid: str, prev_scroll: int) -> None:
        if not hasattr(self, "choices_tree") or self.choices_tree.topLevelItemCount() == 0:
            return
        mode = getattr(self, "_choices_follow_mode", "follow_new")
        newest_first = getattr(self, "_choices_newest_first", True)
        all_ch = self._iter_choice_event_items()
        if not all_ch:
            return
        newest_item = all_ch[0] if newest_first else all_ch[-1]
        newest_d = newest_item.data(0, Qt.ItemDataRole.UserRole)
        newest_uid = str(newest_d.get("event_uid") or "") if isinstance(newest_d, dict) else ""
        prev_newest_uid = str(getattr(self, "_last_newest_choice_uid", "") or "")
        self._last_newest_choice_uid = newest_uid
        restored = self._find_choice_tree_item(prev_uid) if prev_uid else None
        force_follow = bool(getattr(self, "_force_choices_follow_once", False))
        self._force_choices_follow_once = False

        self.choices_tree.blockSignals(True)
        if mode == "follow_new":
            if force_follow or not prev_uid or restored is None or (prev_newest_uid and prev_uid == prev_newest_uid and newest_uid != prev_newest_uid):
                self.choices_tree.setCurrentItem(newest_item)
                self.choices_tree.scrollToItem(newest_item)
            else:
                self.choices_tree.setCurrentItem(restored)
                self.choices_tree.verticalScrollBar().setValue(prev_scroll)
        elif mode == "scroll_top_keep":
            if restored is not None:
                self.choices_tree.setCurrentItem(restored)
            self.choices_tree.scrollToItem(newest_item)
        else:  # lock_current
            if restored is not None:
                self.choices_tree.setCurrentItem(restored)
                self.choices_tree.verticalScrollBar().setValue(prev_scroll)
        self.choices_tree.blockSignals(False)

    def _on_feed_item_double_clicked(self, item: QListWidgetItem | None) -> None:
        if item is not None:
            ev = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(ev, dict) and (
                ev.get("interaction_type") == "player_choice" or ev.get("source_kind") == "player_choice"
            ):
                self._jump_from_conv_to_choice(ev)
                return
        for idx in (1, 2, 0):
            if idx < len(self.lane_widgets) and self.lane_widgets[idx]["play"].isEnabled():
                self._play_lane(idx)
                return

    def _on_conv_line_double_clicked(self, item: QListWidgetItem | None) -> None:
        if item is not None:
            ev = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(ev, dict) and (
                ev.get("interaction_type") == "player_choice" or ev.get("source_kind") == "player_choice"
            ):
                self._jump_from_conv_to_choice(ev)
                return
        self._play_code(self.conv_sides[0]["combo"].currentData())

    def _jump_from_conv_to_choice(self, ev: dict) -> None:
        uid = str(ev.get("event_uid") or "")
        if not uid or not hasattr(self, "tab_choices"):
            return
        self.tabs.setCurrentWidget(self.tab_choices)
        target = self._find_choice_tree_item(uid)
        if target is None and getattr(self, "_active_choice_category", "all") != "all":
            self._set_choice_category("all")
            target = self._find_choice_tree_item(uid)
        if target is not None:
            p_it = target.parent()
            while p_it is not None:
                p_it.setExpanded(True)
                p_it = p_it.parent()
            target.setExpanded(True)
            target.setBackground(0, QBrush(QColor("#523a12")))
            self.choices_tree.setCurrentItem(target)
            self.choices_tree.scrollToItem(target, QTreeWidget.ScrollHint.PositionAtCenter)

    def _jump_from_choice_to_conv(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        if item is None:
            return
        data = item.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(data, dict):
            return
        if data.get("selected") is False:
            matches = data.get("previously_selected_matches") or []
            if not matches:
                return
            if len(matches) == 1:
                target_uid = str(matches[0].get("event_uid") or "")
            else:
                labels = [
                    f"Диалог #{m['conv_version']} [{m['choice_node_id']}] · {m['world_datetime']} ({m['char_title']})"
                    for m in matches
                ]
                chosen, ok = QInputDialog.getItem(
                    self,
                    "Перейти к прошлому выбору",
                    "Этот вариант выбирался несколько раз. Выберите диалог:",
                    labels,
                    0,
                    False,
                )
                if not ok or chosen not in labels:
                    return
                target_uid = str(matches[labels.index(chosen)].get("event_uid") or "")
            target_item = self._find_choice_tree_item(target_uid)
            if target_item is not None:
                p_it = target_item.parent()
                while p_it is not None:
                    p_it.setExpanded(True)
                    p_it = p_it.parent()
                target_item.setExpanded(True)
                target_item.setBackground(0, QBrush(QColor("#523a12")))
                self.choices_tree.setCurrentItem(target_item)
                self.choices_tree.scrollToItem(target_item, QTreeWidget.ScrollHint.PositionAtCenter)
            return
        uid = str(data.get("event_uid") or "")
        if not uid:
            return
        def _uid_in_ev(e: dict) -> bool:
            return e.get("event_uid") == uid or any(ce.get("event_uid") == uid for ce in (e.get("_collapsed_events") or []))

        groups = getattr(self, "_last_conv_groups", []) or []
        target_sec = ""
        for g in groups:
            if any(_uid_in_ev(e) for e in (g.get("all_events") or g.get("events") or [])):
                target_sec = self._group_section(g)
                break
        if target_sec:
            self._set_conv_section(target_sec)
        self.tabs.setCurrentWidget(self.tab_convs)
        for crow in range(self.conv_list.count()):
            cevs = self.conv_list.item(crow).data(0, Qt.ItemDataRole.UserRole) or []
            if any(_uid_in_ev(e) for e in cevs):
                self.conv_list.setCurrentRow(crow)
                c_it = self.conv_list.item(crow)
                if c_it is not None:
                    self.conv_list.scrollToItem(c_it, QTreeWidget.ScrollHint.PositionAtCenter)
                for lrow in range(self.conv_lines.count()):
                    lev = self.conv_lines.item(lrow).data(Qt.ItemDataRole.UserRole) or {}
                    if _uid_in_ev(lev):
                        lit = self.conv_lines.item(lrow)
                        lit.setBackground(QBrush(QColor("#523a12")))
                        self.conv_lines.setCurrentRow(lrow)
                        self.conv_lines.scrollToItem(lit, QListWidget.ScrollHint.PositionAtCenter)
                        break
                break

    def _update_choice_version_bar(self, current: QTreeWidgetItem | None) -> None:
        if not hasattr(self, "choice_version_bar"):
            return
        while self.choice_version_lay.count():
            it = self.choice_version_lay.takeAt(0)
            w = it.widget()
            if w is not None:
                w.deleteLater()
        ckey = ""
        cur_uid = ""
        if current is not None:
            d = current.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(d, str) and d.startswith("ch_char_"):
                ckey = d[len("ch_char_"):]
            elif isinstance(d, dict):
                cur_uid = str(d.get("event_uid") or "")
                ckey = getattr(self, "_choice_uid_to_char", {}).get(cur_uid, "")
        vers = getattr(self, "_choice_char_versions", {}).get(ckey, []) if ckey else []
        if not vers:
            self.choice_version_bar.setVisible(False)
            return
        lbl = QLabel(self._tr("lbl_dialogs"))
        lbl.setStyleSheet("color: #c8bfa8; font-weight: bold;")
        self.choice_version_lay.addWidget(lbl)
        for v in vers[:20]:
            btn = QPushButton(str(v["ver"]))
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setMinimumWidth(36)
            btn.setMaximumWidth(64)
            btn.setToolTip(self._tr("tip_choice_ver", ver=v["ver"], dt=v["dt"], count=v["count"]))
            if cur_uid and v["first_uid"] == cur_uid:
                btn.setStyleSheet("QPushButton { background-color: #6b5220; color: #ffe699; border: 1px solid #f5d97e; font-weight: bold; padding: 3px 6px; }")
            else:
                btn.setStyleSheet("QPushButton { padding: 3px 6px; }")

            def _jump_ver(_c=False, target_uid=v["first_uid"]):
                t_item = self._find_choice_tree_item(target_uid)
                if t_item is not None:
                    p_it = t_item.parent()
                    while p_it is not None:
                        p_it.setExpanded(True)
                        p_it = p_it.parent()
                    self.choices_tree.setCurrentItem(t_item)
                    self.choices_tree.scrollToItem(t_item)

            btn.clicked.connect(_jump_ver)
            self.choice_version_lay.addWidget(btn)
        self.choice_version_lay.addStretch(1)
        self.choice_version_bar.setVisible(True)

    def _on_choice_tree_selected(self, current, _previous=None) -> None:
        self._update_choice_version_bar(current)
        self._render_choice_detail()

    def _current_choice_payload(self) -> dict | None:
        if not hasattr(self, "choices_tree"):
            return None
        it = self.choices_tree.currentItem()
        if not it:
            return None
        data = it.data(0, Qt.ItemDataRole.UserRole)
        return data if isinstance(data, dict) else None

    def _render_choice_detail(self) -> None:
        if not hasattr(self, "choice_sides"):
            return
        payload = self._current_choice_payload()
        if not payload:
            self.lbl_choice_meta.setText(self._tr("choice_empty_meta"))
            for side in self.choice_sides:
                side["text"].clear()
            return
        ch_tag = payload.get("choice_node_id") or "В?"
        conf = str(payload.get("grouping_confidence") or "")
        if not payload.get("selected", True):
            sel_mark = self._tr("choice_alt")
        elif conf == "uncertain":
            sel_mark = self._tr("choice_uncertain")
        elif conf == "cancelled":
            sel_mark = self._tr("choice_cancelled")
        else:
            sel_mark = self._tr("choice_selected")
        dt = payload.get("world_datetime") or ""
        tkey = payload.get("text_key") or "—"
        self.lbl_choice_meta.setText(self._tr("choice_meta", tag=ch_tag, status=sel_mark, dt=dt, key=tkey))
        self._refresh_all_lang_combos()
        tr = payload.get("translations") or {}
        for side in self.choice_sides:
            code = side["combo"].currentData()
            xml_name = CODE_TO_XML.get(code, "Russian")
            vals = tr.get(xml_name) or []
            txt = vals[0] if isinstance(vals, list) and vals else str(vals or "")
            side["text"].setPlainText(txt)

    def _add_choice_to_vocab(self, lang_code: str | None) -> None:
        payload = self._current_choice_payload()
        if not payload:
            return
        code = lang_code or "cs"
        xml_name = CODE_TO_XML.get(code, "Czech")
        self._refresh_all_lang_combos()
        tr = payload.get("translations") or {}
        vals = tr.get(xml_name) or []
        target_txt = vals[0] if isinstance(vals, list) and vals else str(vals or "")
        if not target_txt:
            return
        ru_vals = tr.get("Russian") or []
        ru_txt = ru_vals[0] if isinstance(ru_vals, list) and ru_vals else str(ru_vals or "")
        self.db.upsert_vocabulary_from_game(
            0,
            selected_text=target_txt,
            source_lang=code,
            note=ru_txt,
            event_uid=payload.get("event_uid", ""),
        )
        self._refresh_vocab()
