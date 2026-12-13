"""Search, supervisor status indicator, and feed list rendering mixin for MainWindow."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QSize, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from conversation_grouping import (
    character_id,
    collapse_consecutive_choices,
)
from journal_store import (
    VOICE_LANG_FOLDERS,
    get_voice_pack_status,
)
from profile_db import (
    get_default_data_dir,
)

try:
    from constants import CODE_TO_XML, ROOT
    from widgets import DARK_QSS
    from process_ipc import _spawn_detached_supervisor
except ImportError:
    from desktop.constants import CODE_TO_XML, ROOT
    from desktop.widgets import DARK_QSS
    from desktop.process_ipc import _spawn_detached_supervisor


class SearchAndFeedMixin:
    def _on_global_search_changed(self, text: str) -> None:
        if hasattr(self, "search_edit") and self.search_edit.text() != text:
            self.search_edit.blockSignals(True)
            self.search_edit.setText(text)
            self.search_edit.blockSignals(False)
        if len(getattr(self, "events", ())) >= 2000 and hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.start()
        else:
            self._apply_global_search()

    def _on_tab_search_changed(self, text: str) -> None:
        if hasattr(self, "global_search_edit") and self.global_search_edit.text() != text:
            self.global_search_edit.blockSignals(True)
            self.global_search_edit.setText(text)
            self.global_search_edit.blockSignals(False)
        if len(getattr(self, "events", ())) >= 2000 and hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.start()
        else:
            self._apply_global_search()

    def _apply_global_search(self) -> None:
        if hasattr(self, "_search_debounce_timer") and self._search_debounce_timer.isActive():
            self._search_debounce_timer.stop()
        self._apply_filter()
        self._refresh_conversations(preserve_selection=True)
        self._refresh_choices_tab()
        self._refresh_vocab()
        self._update_search_matches_badge()

    def _collect_tab_search_matches(self) -> list[tuple[str, object]]:
        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
        if not q or not hasattr(self, "tabs"):
            return []
        cur_tab = self.tabs.currentWidget()
        out: list[tuple[str, object]] = []
        if cur_tab is getattr(self, "tab_feed", None):
            for idx in range(self.ev_list.count()):
                it = self.ev_list.item(idx)
                if it and it.data(Qt.ItemDataRole.UserRole + 3):
                    d = it.data(Qt.ItemDataRole.UserRole)
                    txt = ""
                    if isinstance(d, dict) and "_group_key" in d:
                        txt = str(d.get("_group_key") or "").split(":", 1)[-1]
                        evs = d.get("_events") or []
                        if evs:
                            txt = self._get_event_text(evs[0], "ru") or txt
                    elif isinstance(d, dict):
                        txt = self._get_event_text(d, "ru") or self._get_event_text(d, "en") or ""
                    out.append((f"{len(out) + 1}. {txt[:70]}", idx))
        elif cur_tab is getattr(self, "tab_convs", None):
            for idx in range(self.conv_lines.count()):
                it = self.conv_lines.item(idx)
                if it and it.data(Qt.ItemDataRole.UserRole + 3):
                    out.append((f"{len(out) + 1}. {it.text()[:75]}", idx))
        elif cur_tab is getattr(self, "tab_choices", None):
            for i in range(self.choices_tree.topLevelItemCount()):
                top = self.choices_tree.topLevelItem(i)
                for j in range(top.childCount()):
                    ch = top.child(j)
                    if ch.data(0, Qt.ItemDataRole.UserRole + 3):
                        out.append((f"{len(out) + 1}. {ch.text(0)[:75]}", ch))
                    for k in range(ch.childCount()):
                        opt_it = ch.child(k)
                        if opt_it.data(0, Qt.ItemDataRole.UserRole + 3):
                            out.append((f"{len(out) + 1}. {opt_it.text(0).strip()[:75]}", opt_it))
        return out

    def _on_main_tab_changed(self, _idx: int) -> None:
        self._update_search_matches_badge()
        if hasattr(self, "tabs") and self.tabs.currentWidget() is getattr(self, "tab_feed", None):
            QTimer.singleShot(0, self._recompute_feed_item_heights)

    def _update_search_matches_badge(self) -> None:
        if not hasattr(self, "btn_search_matches"):
            return
        matches = self._collect_tab_search_matches()
        self.btn_search_matches.setText(f"≡ {len(matches)}")
        self.btn_search_matches.setEnabled(bool(matches))
        if not matches:
            old = getattr(self, "_search_matches_dlg", None)
            if old is not None:
                try:
                    old.close()
                except Exception:
                    pass

    def _show_search_matches_popup(self) -> None:
        matches = self._collect_tab_search_matches()
        if not matches:
            return
        old = getattr(self, "_search_matches_dlg", None)
        if old is not None:
            try:
                old.close()
            except Exception:
                pass
        dlg = QDialog(self)
        dlg.setWindowTitle(self._tr("search_matches_title", count=len(matches)))
        dlg.setWindowFlags(Qt.WindowType.Tool | Qt.WindowType.WindowStaysOnTopHint)
        dlg.setStyleSheet(DARK_QSS)
        dlg.resize(460, min(420, max(190, 95 + len(matches) * 44)))
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(8, 8, 8, 8)
        lw = QListWidget()
        lw.setMinimumHeight(min(300, max(110, len(matches) * 42)))
        for label, payload in matches:
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, payload)
            lw.addItem(it)
        cur_tab = self.tabs.currentWidget()

        def _jump_to(item: QListWidgetItem | None) -> None:
            if item is None:
                return
            target = item.data(Qt.ItemDataRole.UserRole)
            if cur_tab is getattr(self, "tab_feed", None) and isinstance(target, int):
                self.ev_list.setCurrentRow(target)
                self.ev_list.scrollToItem(self.ev_list.item(target), QListWidget.ScrollHint.PositionAtCenter)
            elif cur_tab is getattr(self, "tab_convs", None) and isinstance(target, int):
                self.conv_lines.setCurrentRow(target)
                self.conv_lines.scrollToItem(self.conv_lines.item(target), QListWidget.ScrollHint.PositionAtCenter)
            elif cur_tab is getattr(self, "tab_choices", None) and isinstance(target, QTreeWidgetItem):
                if target.parent():
                    target.parent().setExpanded(True)
                self.choices_tree.setCurrentItem(target)
                self.choices_tree.scrollToItem(target, QTreeWidget.ScrollHint.PositionAtCenter)

        lw.itemClicked.connect(_jump_to)
        lw.currentItemChanged.connect(lambda cur, _prev: _jump_to(cur))
        lay.addWidget(lw)
        btn_close = QPushButton(self._tr("btn_close"))
        btn_close.clicked.connect(dlg.close)
        lay.addWidget(btn_close)
        pos = self.btn_search_matches.mapToGlobal(QPoint(0, self.btn_search_matches.height() + 4))
        dlg.move(max(10, pos.x() - 360), pos.y())
        self._search_matches_dlg = dlg
        dlg.show()

    def _is_search_filter_mode(self) -> bool:
        return bool(hasattr(self, "chk_search_filter") and self.chk_search_filter.isChecked())

    def _search_next_match(self) -> None:
        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
        if not q or not hasattr(self, "tabs"):
            return
        cur_tab = self.tabs.currentWidget()
        if cur_tab is getattr(self, "tab_feed", None):
            start = max(0, self.ev_list.currentRow() + 1)
            cnt = self.ev_list.count()
            for off in range(cnt):
                idx = (start + off) % cnt
                it = self.ev_list.item(idx)
                if it and it.data(Qt.ItemDataRole.UserRole + 3):
                    self.ev_list.setCurrentRow(idx)
                    self.ev_list.scrollToItem(it, QListWidget.ScrollHint.PositionAtCenter)
                    return
        elif cur_tab is getattr(self, "tab_convs", None):
            start = max(0, self.conv_lines.currentRow() + 1)
            cnt = self.conv_lines.count()
            for off in range(cnt):
                idx = (start + off) % cnt
                it = self.conv_lines.item(idx)
                if it and it.data(Qt.ItemDataRole.UserRole + 3):
                    self.conv_lines.setCurrentRow(idx)
                    self.conv_lines.scrollToItem(it, QListWidget.ScrollHint.PositionAtCenter)
                    return
        elif cur_tab is getattr(self, "tab_choices", None):
            items: list[QTreeWidgetItem] = []
            for i in range(self.choices_tree.topLevelItemCount()):
                top = self.choices_tree.topLevelItem(i)
                for j in range(top.childCount()):
                    ch = top.child(j)
                    items.append(ch)
                    for k in range(ch.childCount()):
                        items.append(ch.child(k))
            if not items:
                return
            cur_it = self.choices_tree.currentItem()
            start = (items.index(cur_it) + 1) if cur_it in items else 0
            for off in range(len(items)):
                it = items[(start + off) % len(items)]
                if it.data(0, Qt.ItemDataRole.UserRole + 3):
                    if it.parent():
                        it.parent().setExpanded(True)
                    self.choices_tree.setCurrentItem(it)
                    self.choices_tree.scrollToItem(it, QTreeWidget.ScrollHint.PositionAtCenter)
                    return

    @staticmethod
    def _build_search_hay(ev: dict, mode: str) -> str:
        if mode == "speaker":
            return " ".join(
                str(ev.get(k, "")) for k in ("speaker_ru", "speaker_en", "speaker_cs", "speaker_pl")
            ).lower()
        if mode == "datetime":
            return f"{ev.get('world_datetime', '')} {ev.get('game_time', '')}".lower()
        return " ".join([
            str(ev.get("speaker_ru", "")),
            str(ev.get("speaker_en", "")),
            str(ev.get("speaker_cs", "")),
            str(ev.get("speaker_pl", "")),
            str(ev.get("world_datetime", "")),
            str(ev.get("game_time", "")),
            str(ev.get("text_key", "")),
            *(v[0] if isinstance(v, list) and v else str(v) for v in (ev.get("translations") or {}).values()),
        ]).lower()

    def _get_search_hay_map(self, mode: str) -> dict[object, str]:
        sync_sig = getattr(self, "_db_sync_sig", None)
        n = len(self.events)
        key = (sync_sig, mode, n)
        cache = getattr(self, "_search_index_cache", None)
        if cache is None:
            cache = {}
            self._search_index_cache = cache
        if key in cache:
            return cache[key]
        hay_map = {(ev.get("event_uid") or id(ev)): self._build_search_hay(ev, mode) for ev in self.events}
        if len(cache) >= 3:
            cache.clear()
        cache[key] = hay_map
        return hay_map

    @staticmethod
    def _event_matches_search(ev: dict, q: str, mode: str) -> bool:
        if not q:
            return True
        return q in SearchAndFeedMixin._build_search_hay(ev, mode)

    @staticmethod
    def _effective_role(ev: dict) -> str:
        vp = str(ev.get("voice_path") or "").lower()
        tk = str(ev.get("text_key") or "").lower()
        is_rozh = (
            "_rozh_" in vp
            or "_rozh_" in tk
            or tk.startswith(("rozh_", "jimb_", "pozd_jimbo_", "ph_j_"))
            or "/pranyr/" in vp
        )
        role = str(ev.get("role") or "npc").lower()
        if (
            not is_rozh
            and role != "protagonist"
            and ev.get("source_kind") != "quick_interaction"
            and ("random_events" in vp or "hlasatel" in vp or "/crowd/" in vp or "/chatter/" in vp)
        ):
            return "ambient"
        if role in ("protagonist", "npc", "ambient"):
            return role
        return "npc"

    @staticmethod
    def _is_pid_alive_fast(pid: int) -> bool:
        if pid <= 0:
            return False
        if os.name == "nt":
            try:
                import ctypes
                k32 = ctypes.windll.kernel32
                h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
                if not h:
                    return False
                try:
                    code = ctypes.c_ulong(0)
                    if k32.GetExitCodeProcess(h, ctypes.byref(code)):
                        return code.value == 259  # STILL_ACTIVE
                    return False
                finally:
                    k32.CloseHandle(h)
            except Exception:
                return False
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    def _runtime_dir(self) -> Path:
        return self.db.db_path.parent if getattr(self, "db", None) is not None else get_default_data_dir()

    def _is_supervisor_running(self) -> bool:
        rdir = self._runtime_dir()
        pid_file = rdir / "supervisor.pid"
        if not pid_file.is_file():
            return False
        try:
            from journal_supervisor import _is_supervisor_pid_alive, _read_supervisor_meta
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            meta = _read_supervisor_meta(pid_file)
            return _is_supervisor_pid_alive(pid, expected_data_dir=rdir, meta=meta)
        except Exception:
            return False

    def _refresh_lang_combo_styles(self, combos: list[QComboBox]) -> None:
        vstat = self._get_cached_voice_pack_status()
        for cmb in combos:
            other_sel = {c.currentData() for c in combos if c is not cmb}
            for i in range(cmb.count()):
                code = cmb.itemData(i)
                f = QFont(cmb.font())
                if code in other_sel:
                    f.setBold(False)
                    cmb.setItemData(i, QBrush(QColor("#6be07b")), Qt.ItemDataRole.ForegroundRole)
                elif vstat.get(code, {}).get("installed"):
                    f.setBold(True)
                    cmb.setItemData(i, QBrush(QColor("#ffcf6e")), Qt.ItemDataRole.ForegroundRole)
                else:
                    f.setBold(False)
                    cmb.setItemData(i, QBrush(QColor("#ffffff")), Qt.ItemDataRole.ForegroundRole)
                cmb.setItemData(i, f, Qt.ItemDataRole.FontRole)

    def _refresh_all_lang_combos(self) -> None:
        if hasattr(self, "lane_widgets"):
            self._refresh_lang_combo_styles([ln["combo"] for ln in self.lane_widgets if "combo" in ln])
        if hasattr(self, "conv_sides"):
            self._refresh_lang_combo_styles([s["combo"] for s in self.conv_sides if "combo" in s])
        if hasattr(self, "choice_sides"):
            self._refresh_lang_combo_styles([s["combo"] for s in self.choice_sides if "combo" in s])
        if hasattr(self, "vocab_sides"):
            self._refresh_lang_combo_styles([s["combo"] for s in self.vocab_sides if "combo" in s])

    def _get_cached_voice_pack_status(self, force: bool = False) -> dict:
        if not self.game_dir:
            return {}
        now = time.monotonic()
        cached_dir = getattr(self, "_vstat_cache_dir", None)
        cached_ts = getattr(self, "_vstat_cache_ts", 0.0)
        cached_val = getattr(self, "_vstat_cache_val", None)
        if not force and cached_val is not None and cached_dir == str(self.game_dir) and (now - cached_ts) < 30.0:
            return cached_val
        val = get_voice_pack_status(self.game_dir)
        self._vstat_cache_dir = str(self.game_dir)
        self._vstat_cache_ts = now
        self._vstat_cache_val = val
        return val

    def _supervisor_status(self) -> str:
        """Return 'ok', 'stalled', or 'stopped' using PID check + supervisor.heartbeat age."""
        if not self._is_supervisor_running():
            return "stopped"
        hb_path = self._runtime_dir() / "supervisor.heartbeat"
        if hb_path.is_file():
            try:
                ts = float(hb_path.read_text(encoding="utf-8").strip())
                if time.time() - ts > 8.0:
                    return "stalled"
            except Exception:
                pass
        return "ok"

    def _refresh_supervisor_ui(self) -> None:
        if not hasattr(self, "btn_supervisor"):
            return
        st = self._supervisor_status()
        if st == "ok":
            self.btn_supervisor.setText(self._tr("sup_ok"))
            self.btn_supervisor.setToolTip("Супервизор активен (heartbeat в норме). Нажмите для перезапуска.")
            self.btn_supervisor.setStyleSheet(
                "QPushButton { background-color: #1f4d28; color: #b8f2b8; border: 2px solid #5cb85c; padding: 2px 10px; font-weight: bold; }"
                "QPushButton:hover { background-color: #296635; border-color: #82e682; }"
            )
        elif st == "stalled":
            self.btn_supervisor.setText(self._tr("sup_stalled"))
            self.btn_supervisor.setToolTip("Супервизор не отвечает (>8с без heartbeat). Нажмите для перезапуска.")
            self.btn_supervisor.setStyleSheet(
                "QPushButton { background-color: #5c4814; color: #ffe699; border: 2px solid #e0a82e; padding: 2px 10px; font-weight: bold; }"
                "QPushButton:hover { background-color: #785e1a; border-color: #ffcf6e; }"
            )
        else:
            self.btn_supervisor.setText(self._tr("sup_stopped"))
            self.btn_supervisor.setToolTip("Супервизор остановлен. Нажмите, чтобы запустить выгрузку диалогов.")
            self.btn_supervisor.setStyleSheet(
                "QPushButton { background-color: #5c1f1f; color: #ffd2d2; border: 2px solid #d9534f; padding: 2px 10px; font-weight: bold; }"
                "QPushButton:hover { background-color: #782828; border-color: #ff6b6b; }"
            )

    def _on_supervisor_btn_clicked(self) -> None:
        if hasattr(self, "btn_supervisor"):
            self.btn_supervisor.setText(self._tr("sup_restarting"))
            self.btn_supervisor.setStyleSheet(
                "QPushButton { background-color: #5c4814; color: #ffe699; border: 2px solid #e0a82e; padding: 2px 10px; font-weight: bold; }"
            )
        rdir = self._runtime_dir()
        pid_file = rdir / "supervisor.pid"
        if pid_file.is_file() and os.name == "nt":
            try:
                from journal_supervisor import _is_supervisor_pid_alive, _read_supervisor_meta
                pid = int(pid_file.read_text(encoding="utf-8").strip())
                meta = _read_supervisor_meta(pid_file)
                if pid > 0 and _is_supervisor_pid_alive(pid, expected_data_dir=rdir, meta=meta):
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(pid)],
                        capture_output=True, timeout=2,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                pid_file.unlink(missing_ok=True)
                pid_file.with_name("supervisor.meta.json").unlink(missing_ok=True)
            except Exception:
                pass
        self._ensure_supervisor_running(fast_restart=True)
        QTimer.singleShot(1400, self, self._refresh_supervisor_ui)
        QTimer.singleShot(2600, self, self._refresh_supervisor_ui)

    def _build_hud_relaunch_args(self) -> list[str]:
        if getattr(sys, "frozen", False):
            args = [sys.executable]
        else:
            args = [sys.executable, "-X", "utf8", str(Path(__file__).resolve())]
        if hasattr(self, "overlay") and self.overlay.mode == "overlay":
            args.append("--overlay")
        hk = getattr(getattr(self, "overlay", None), "hotkey_mode", "home")
        if hk:
            args.append(f"--hotkey={hk}")
        return args

    def _on_hud_btn_clicked(self) -> None:
        self._hud_relaunch_args = self._build_hud_relaunch_args()
        self.close()

    def _ensure_supervisor_running(self, *, fast_restart: bool = False) -> None:
        """Auto-start journal_supervisor.py in the background if not already running (skipped under pytest)."""
        if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        now = time.monotonic()
        if not fast_restart and (now - getattr(self, "_last_sup_spawn_mono", 0.0)) < 6.0:
            return
        if self._is_supervisor_running():
            return
        self._last_sup_spawn_mono = now
        _spawn_detached_supervisor(
            self._runtime_dir(),
            self.game_dir,
            fast_restart=fast_restart,
        )

    @staticmethod
    def _build_hare_back_icon() -> QIcon:
        """Load static KCD2 pointing-left hare icon from desktop/assets/hare_back.png."""
        asset_path = ROOT / "desktop" / "assets" / "hare_back.png"
        if asset_path.is_file():
            pm = QPixmap(str(asset_path))
            if not pm.isNull():
                return QIcon(pm.scaled(22, 22, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        pm = QPixmap(22, 22)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setPen(QPen(QColor("#f5d97e"), 1.8))
        p.drawLine(3, 11, 17, 11)
        p.drawLine(3, 11, 8, 6)
        p.drawLine(3, 11, 8, 16)
        p.end()
        return QIcon(pm)

    def _set_role_filter(self, role_code: str) -> None:
        self._active_role_filter = role_code
        self._feed_group_key = None
        for rc, btn in self.role_filter_btns.items():
            btn.setChecked(rc == role_code)
        self._apply_filter()

    def _on_feed_back_clicked(self) -> None:
        self._feed_group_key = None
        self._apply_filter()

    def _on_feed_item_clicked(self, item: QListWidgetItem) -> None:
        data = item.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, dict) and "_group_key" in data:
            self._feed_group_key = str(data["_group_key"])
            self._apply_filter()

    def _partner_for_hero_event(self, ev: dict) -> str:
        seq = int(ev.get("sequence_in_profile") or 0)
        for g in getattr(self, "_last_conv_groups", []):
            for gev in (g.get("all_events") or g.get("events") or []):
                if int(gev.get("sequence_in_profile") or 0) == seq:
                    npcs = [
                        p for p in g.get("participants", [])
                        if p and not p.startswith("Генри") and not p.startswith("Мир /")
                    ]
                    if npcs:
                        return self._short_speaker(npcs[0])
                    sc = str(g.get("scene_group") or "")
                    return self._localize_scene_name(sc)
        sc_ev = str(ev.get("scene_group") or "")
        return self._localize_scene_name(sc_ev)

    def _make_feed_row_widget(self, html_text: str, show_conv_btn: bool, ev: dict | None = None) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(6)
        lbl = QLabel(html_text)
        lbl.setWordWrap(True)
        lbl.setTextFormat(Qt.TextFormat.RichText)
        lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        sz = int(self.list_size_combo.currentData() or 14) if hasattr(self, "list_size_combo") else 14
        lbl.setStyleSheet(f"font-size: {sz}px; color: #f8eed8; background: transparent;")
        lay.addWidget(lbl, 1)
        if show_conv_btn and ev is not None:
            btn = QPushButton(self._tr("btn_to_conv"))
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setFixedHeight(24)
            btn.setStyleSheet("font-size: 11px; padding: 2px 8px; color: #f5d97e; border: 1px solid #7a6438; border-radius: 3px;")
            btn.clicked.connect(lambda _=False, target_ev=ev: self._open_feed_event_in_conv(target_ev))
            lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignTop)
        return w

    def _format_speaker_for_display(self, ev: dict) -> str:
        spk = getattr(self, "_character_ru_names", {}).get(character_id(ev))
        if not spk:
            spk = self._short_speaker(ev.get("speaker_ru", ""))
        if spk == "Генри":
            return self._tr("spk_henry")
        if spk.startswith("Мир / NPC #"):
            comb = f"{ev.get('voice_path') or ''} {ev.get('text_key') or ''}".lower()
            is_f = any(ft in comb for ft in ("_zena", "zena_", "_baba", "_devka", "_divka", "_kucharka", "_selka", "_mlynarka", "_holka", "_pani", "hospodska", "/sphe_", "/jand_"))
            town_lbl = self._tr("townswoman") if is_f else self._tr("resident")
            spk = spk.replace("Мир / NPC #", f"{town_lbl} #")
        return spk

    def _apply_filter(self) -> None:
        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else self.search_edit.text()).strip().lower()
        mode = self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all"
        counts = {"all": 0, "npc": 0, "protagonist": 0, "ambient": 0}
        self.filtered_events = []
        role_f = getattr(self, "_active_role_filter", "all")
        filter_mode = self._is_search_filter_mode()
        counts_key = (getattr(self, "_db_sync_sig", None), len(self.events))
        cached_counts = getattr(self, "_role_counts_cache", None)
        if not filter_mode and role_f == "all" and isinstance(cached_counts, tuple) and cached_counts[0] == counts_key:
            counts = cached_counts[1]
            self.filtered_events = list(self.events)
        else:
            counts = {"all": 0, "npc": 0, "protagonist": 0, "ambient": 0}
            self.filtered_events = []
            hay_map = self._get_search_hay_map(str(mode or "all")) if (filter_mode and q) else None
            for ev in self.events:
                eff_role = self._effective_role(ev)
                counts["all"] += 1
                counts[eff_role] = counts.get(eff_role, 0) + 1
                if role_f != "all" and eff_role != role_f:
                    continue
                if hay_map is not None:
                    ekey = ev.get("event_uid") or id(ev)
                    hay = hay_map.get(ekey)
                    if hay is not None:
                        if q not in hay:
                            continue
                    elif not self._event_matches_search(ev, q, str(mode or "all")):
                        continue
                self.filtered_events.append(ev)
            self._role_counts_cache = (counts_key, dict(counts))

        if hasattr(self, "role_filter_btns"):
            labels = {
                "all": self._tr("role_all"),
                "npc": self._tr("role_npc"),
                "protagonist": self._tr("role_hero"),
                "ambient": self._tr("role_ambient"),
            }
            for rc, btn in self.role_filter_btns.items():
                btn.setText(f"{labels[rc]} ({counts.get(rc, 0)})")

        prev_item = self.ev_list.currentItem()
        prev_ev = prev_item.data(Qt.ItemDataRole.UserRole) if prev_item else None
        prev_key = (
            (prev_ev.get("event_uid") or prev_ev.get("sequence_in_profile"))
            if isinstance(prev_ev, dict) and "_group_key" not in prev_ev
            else (prev_ev.get("_group_key") if isinstance(prev_ev, dict) else None)
        )
        prev_scroll = self.ev_list.verticalScrollBar().value()

        if hasattr(self, "btn_feed_back"):
            self.btn_feed_back.setVisible(self._feed_group_key is not None)

        ev_render_sig = (
            getattr(self, "_db_sync_sig", None),
            role_f,
            self._feed_group_key,
            len(self.filtered_events),
            self.list_size_combo.currentIndex() if hasattr(self, "list_size_combo") else 0,
            self.lane_widgets[0]["combo"].currentData() if hasattr(self, "lane_widgets") and self.lane_widgets else "ru",
            getattr(self, "_ui_loc", "ru"),
        )
        can_reuse_ev_list = (
            not filter_mode
            and self.ev_list.count() > 0
            and ev_render_sig == getattr(self, "_ev_list_render_sig", None)
        )

        restore_row = max(0, self.ev_list.currentRow())
        if can_reuse_ev_list:
            self.ev_list.setUpdatesEnabled(False)
            self.ev_list.blockSignals(True)
            try:
                for r_i in range(self.ev_list.count()):
                    it = self.ev_list.item(r_i)
                    if it is not None:
                        it.setData(Qt.ItemDataRole.UserRole + 3, False)
                        it.setBackground(QBrush())
            finally:
                self.ev_list.blockSignals(False)
                self.ev_list.setUpdatesEnabled(True)
        else:
            self.ev_list.setUpdatesEnabled(False)
            self.ev_list.blockSignals(True)
            self.ev_list.clear()
            restore_row = 0
            try:

                if self._feed_group_key is None:
                    import html as _html
                    grouped: dict[str, list[dict]] = {}
                    group_meta: dict[str, str] = {}
                    if role_f == "all":
                        if not q and getattr(self, "_last_conv_groups", None) is not None:
                            conv_groups = self._last_conv_groups
                        else:
                            ctx = self.db.get_active_context()
                            overrides = self.db.list_group_overrides(ctx["profile_id"], ctx["playthrough_id"])
                            conv_groups = self._build_groups_cached(self.filtered_events, overrides=overrides)
                        uid_to_group: dict[int, dict] = {}
                        for cg in conv_groups:
                            for cev in (cg.get("all_events") or cg.get("events") or []):
                                uid_to_group[int(cev.get("sequence_in_profile") or 0)] = cg
                        for ev in reversed(self.filtered_events):
                            seq_k = int(ev.get("sequence_in_profile") or 0)
                            cg = uid_to_group.get(seq_k)
                            if cg:
                                gkey = f"grp:{cg['conversation_group_id']}"
                                group_meta[gkey] = str(cg.get("title") or "Диалог (Мир)")
                            else:
                                eff = self._effective_role(ev)
                                if eff == "ambient":
                                    gkey = f"amb:{self._ambient_npc_group_key(ev)}"
                                    group_meta[gkey] = self._tr("grp_amb_prefix", name=self._ambient_npc_group_key(ev))
                                elif eff == "protagonist":
                                    partner = self._partner_for_hero_event(ev)
                                    gkey = f"hero:{partner}"
                                    group_meta[gkey] = self._tr("hero_with_npc", npc=partner)
                                else:
                                    spk = self._format_speaker_for_display(ev) or "NPC"
                                    gkey = f"npc:{spk}"
                                    group_meta[gkey] = spk
                            grouped.setdefault(gkey, []).append(ev)
                    else:
                        for ev in reversed(self.filtered_events):
                            if role_f == "npc":
                                gkey = self._format_speaker_for_display(ev) or "NPC"
                            elif role_f == "ambient":
                                gkey = self._ambient_npc_group_key(ev)
                            else:
                                gkey = self._partner_for_hero_event(ev)
                            grouped.setdefault(gkey, []).append(ev)

                    for row_idx, (gkey, gevs) in enumerate(grouped.items()):
                        disp_title = group_meta.get(gkey, gkey)
                        short_title = self._localize_group_title(disp_title, short_bv=True)
                        tooltip_title = self._localize_group_title(disp_title, short_bv=False)
                        col_gevs = collapse_consecutive_choices(gevs)
                        esc_key = _html.escape(short_title)
                        lines_txt = _html.escape(self._tr("lines_count", count=len(col_gevs)))
                        if role_f == "npc":
                            html_txt = f"<span style='color:#6eb5ff; font-weight:bold;'>{esc_key}</span> <span style='color:#b8aa90;'>{lines_txt}</span>"
                        elif role_f == "ambient":
                            html_txt = f"<span style='color:#d8cbb4; font-weight:bold;'>{esc_key}</span> <span style='color:#b8aa90;'>{lines_txt}</span>"
                        elif role_f == "all":
                            col = "#f5d97e" if gkey.startswith("grp:") else ("#d8cbb4" if gkey.startswith("amb:") else "#6eb5ff")
                            html_txt = f"<span style='color:{col}; font-weight:bold;'>{esc_key}</span> <span style='color:#b8aa90;'>{lines_txt}</span>"
                        else:
                            hero_npc_lbl = _html.escape(self._tr("hero_with_npc", npc=short_title))
                            html_txt = f"<span style='color:#6be07b; font-weight:bold;'>{hero_npc_lbl}</span> <span style='color:#b8aa90;'>{lines_txt}</span>"
                        item = QListWidgetItem()
                        item.setData(Qt.ItemDataRole.UserRole, {"_group_key": gkey, "_events": col_gevs})
                        if tooltip_title != short_title:
                            item.setToolTip(tooltip_title)
                        rw = self._make_feed_row_widget(html_txt, False)
                        if tooltip_title != short_title:
                            rw.setToolTip(tooltip_title)
                        ghint = rw.sizeHint()
                        gvw = self.ev_list.viewport().width()
                        g_avail_w = max(240, gvw - 8) if gvw > 40 else max(360, self.width() - 320)
                        if rw.layout() is not None and rw.layout().hasHeightForWidth():
                            ghint = QSize(g_avail_w, max(ghint.height(), rw.layout().heightForWidth(g_avail_w)))
                        item.setSizeHint(ghint)
                        self.ev_list.addItem(item)
                        self.ev_list.setItemWidget(item, rw)
                        if prev_key is not None and gkey == prev_key:
                            restore_row = row_idx
                else:
                    import html as _html
                    display_evs = []
                    uid_to_gid: dict[int, str] = {}
                    if role_f == "all" and str(self._feed_group_key).startswith("grp:"):
                        ctx = self.db.get_active_context()
                        overrides = self.db.list_group_overrides(ctx["profile_id"], ctx["playthrough_id"])
                        for cg in self._build_groups_cached(self.filtered_events, overrides=overrides):
                            for cev in (cg.get("all_events") or cg.get("events") or []):
                                uid_to_gid[int(cev.get("sequence_in_profile") or 0)] = f"grp:{cg['conversation_group_id']}"
                    for ev in reversed(self.filtered_events):
                        if self._feed_group_key is not None:
                            if role_f == "npc":
                                ev_gkey = self._format_speaker_for_display(ev) or "NPC"
                            elif role_f == "ambient":
                                ev_gkey = self._ambient_npc_group_key(ev)
                            elif role_f == "all":
                                seq_k = int(ev.get("sequence_in_profile") or 0)
                                if seq_k in uid_to_gid:
                                    ev_gkey = uid_to_gid[seq_k]
                                else:
                                    eff = self._effective_role(ev)
                                    if eff == "ambient":
                                        ev_gkey = f"amb:{self._ambient_npc_group_key(ev)}"
                                    elif eff == "protagonist":
                                        ev_gkey = f"hero:{self._partner_for_hero_event(ev)}"
                                    else:
                                        ev_gkey = f"npc:{self._format_speaker_for_display(ev) or 'NPC'}"
                            else:
                                ev_gkey = self._partner_for_hero_event(ev)
                            if ev_gkey != self._feed_group_key:
                                continue
                        display_evs.append(ev)
                    display_evs = collapse_consecutive_choices(display_evs)

                    prim_code = self.lane_widgets[0]["combo"].currentData() if hasattr(self, "lane_widgets") and self.lane_widgets else "ru"
                    for row_idx, ev in enumerate(display_evs):
                        preview = self._get_event_text(ev, prim_code) or self._get_event_text(ev, "ru") or self._get_event_text(ev, "en") or ""
                        spk = self._localize_speaker(ev)
                        rep = int(ev.get("_repeat_count") or 1)
                        rep_sfx = f" ×{rep}" if rep > 1 else ""
                        vp = str(ev.get("voice_path") or "").lower()
                        tk = str(ev.get("text_key") or "").lower()
                        is_rozh = "_rozh_" in vp or "_rozh_" in tk or tk.startswith("rozh_")
                        in_conv = ev.get("source_kind") == "conversation" or ev.get("role") == "protagonist" or is_rozh
                        spk_col = "#6be07b" if ev.get("role") == "protagonist" else ("#6eb5ff" if ev.get("role") == "npc" else "#d8cbb4")
                        html_txt = (
                            f"<span style='color:#b8aa90;'>#{ev['sequence_in_profile']}{rep_sfx} [{_html.escape(str(ev.get('world_datetime', '')))}]</span> "
                            f"<span style='color:{spk_col}; font-weight:bold;'>{_html.escape(spk)}</span><br/>"
                            f"{_html.escape(preview)}"
                        )
                        item = QListWidgetItem()
                        item.setData(Qt.ItemDataRole.UserRole, ev)
                        rw = self._make_feed_row_widget(html_txt, in_conv, ev=ev)
                        hint = rw.sizeHint()
                        vw = self.ev_list.viewport().width()
                        avail_w = max(240, vw - 8) if vw > 40 else max(360, self.width() - 320)
                        if rw.layout() is not None and rw.layout().hasHeightForWidth():
                            hint = QSize(avail_w, max(hint.height(), rw.layout().heightForWidth(avail_w)))
                        item.setSizeHint(hint)
                        self.ev_list.addItem(item)
                        self.ev_list.setItemWidget(item, rw)
                        ev_key = ev.get("event_uid") or ev.get("sequence_in_profile")
                        if prev_key is not None and ev_key == prev_key:
                            restore_row = row_idx
            finally:
                self.ev_list.blockSignals(False)
                self.ev_list.setUpdatesEnabled(True)
            self._ev_list_render_sig = None if filter_mode else ev_render_sig

        first_match_row: int | None = None
        if q:
            m_str = str(mode or "all")
            hl_hay_map = self._get_search_hay_map(m_str)
            self.ev_list.setUpdatesEnabled(False)
            try:
                for r_i in range(self.ev_list.count()):
                    it = self.ev_list.item(r_i)
                    d = it.data(Qt.ItemDataRole.UserRole) if it else None
                    matched = False
                    if isinstance(d, dict) and "_group_key" in d:
                        matched = any(
                            (q in hl_hay_map[e.get("event_uid") or id(e)]) if (e.get("event_uid") or id(e)) in hl_hay_map else self._event_matches_search(e, q, m_str)
                            for e in (d.get("_events") or [])
                        )
                    elif isinstance(d, dict):
                        ekey = d.get("event_uid") or id(d)
                        matched = (q in hl_hay_map[ekey]) if ekey in hl_hay_map else self._event_matches_search(d, q, m_str)
                    if matched:
                        it.setData(Qt.ItemDataRole.UserRole + 3, True)
                        it.setBackground(QBrush(QColor("#3c3114")))
                        if first_match_row is None:
                            first_match_row = r_i
            finally:
                self.ev_list.setUpdatesEnabled(True)

        if self.ev_list.count() > 0:
            if q and first_match_row is not None and not filter_mode:
                self.ev_list.setCurrentRow(first_match_row)
                self.ev_list.scrollToItem(self.ev_list.item(first_match_row), QListWidget.ScrollHint.PositionAtCenter)
            else:
                self.ev_list.setCurrentRow(restore_row)
                self.ev_list.verticalScrollBar().setValue(prev_scroll)
        else:
            self.selected_event = None
            self.lbl_ev_meta.setText(self._tr("no_events"))
            for lw in self.lane_widgets:
                lw["text"].clear()
                lw["play"].setEnabled(False)

    def _recompute_feed_item_heights(self) -> None:
        if not hasattr(self, "ev_list"):
            return
        vw = self.ev_list.viewport().width()
        if vw <= 40:
            return
        avail_w = max(240, vw - 8)
        for i in range(self.ev_list.count()):
            it = self.ev_list.item(i)
            rw = self.ev_list.itemWidget(it) if it is not None else None
            if it is None or rw is None:
                continue
            hint = rw.sizeHint()
            if rw.layout() is not None and rw.layout().hasHeightForWidth():
                hint = QSize(avail_w, max(hint.height(), rw.layout().heightForWidth(avail_w)))
            it.setSizeHint(hint)
        self.ev_list.doItemsLayout()

    def _on_event_selected(self, row: int) -> None:
        if row < 0:
            if not hasattr(self, "tabs") or self.tabs.currentWidget() is self.tab_feed:
                self.selected_event = None
            return
        item = self.ev_list.item(row)
        data = item.data(Qt.ItemDataRole.UserRole) if item else None
        ev = (data.get("_events") or [None])[0] if isinstance(data, dict) and "_group_key" in data else data
        if not hasattr(self, "tabs") or self.tabs.currentWidget() is self.tab_feed or self.selected_event is None:
            self.selected_event = ev
            self._render_selected_event()

    @staticmethod
    def _short_speaker(spk: str) -> str:
        s = (spk or "").strip()
        if not s:
            return ""
        s = s.replace("Собеседник (NPC)", "NPC").replace("Собеседник (", "NPC (").replace(") (NPC)", ")").replace(" (NPC)", "")
        if s == "Генри (Герой)":
            return "Генри"
        return s

    def _get_event_text(self, ev: dict, code: str) -> str:
        xml_name = CODE_TO_XML.get(code, "Russian")
        tr = ev.get("translations") or {}
        raw_v = tr.get(xml_name) or []
        txt = raw_v[0] if isinstance(raw_v, list) and raw_v else str(raw_v or "")
        if txt:
            return txt
        key = str(ev.get("text_key") or "").strip()
        if not key or not self.game_dir:
            return ""
        if xml_name not in self._xml_cache:
            mapping: dict[str, str] = {}
            pak_p = self.game_dir / "Localization" / f"{xml_name}_xml.pak"
            if pak_p.is_file():
                try:
                    import zipfile
                    from xml.etree import ElementTree as ET
                    with zipfile.ZipFile(pak_p) as zf, zf.open("text_ui_dialog.xml") as src:
                        for _, row in ET.iterparse(src, events=("end",)):
                            if row.tag == "Row":
                                cells = row.findall("Cell")
                                if len(cells) >= 2:
                                    k = "".join(cells[0].itertext())
                                    if k:
                                        mapping[k] = "".join(cells[-1].itertext())
                                row.clear()
                except Exception:
                    pass
            self._xml_cache[xml_name] = mapping
        found = self._xml_cache[xml_name].get(key, "")
        if found:
            ev.setdefault("translations", {})[xml_name] = [found]
        return found

    def _is_in_vocab(self, ev: dict | None, code: str) -> bool:
        if not ev:
            return False
        uid = str(ev.get("event_uid") or "")
        seq = str(ev.get("sequence_in_profile") or "")
        return (uid, code) in self._vocab_keys or (f"seq:{seq}", code) in self._vocab_keys

    @staticmethod
    def _style_vocab_button(btn: QPushButton, saved: bool, save_label: str, saved_label: str) -> None:
        if saved:
            btn.setText(saved_label)
            btn.setStyleSheet(
                "QPushButton { color: #ffd56b; background: #3a2d15; border: 1px solid #d4a64a; padding: 4px 10px; font-weight: bold; }"
                "QPushButton:hover { background: #47371a; border-color: #ffd56b; }"
            )
        else:
            btn.setText(save_label)
            btn.setStyleSheet(
                "QPushButton { color: #ffffff; background: #262018; border: 1px solid #6b583d; padding: 4px 10px; }"
                "QPushButton:hover { border-color: #ffffff; background: #332b20; }"
            )

    def _update_vocab_buttons(self) -> None:
        ev = self.selected_event
        save_lbl = self._tr("btn_save_vocab")
        saved_lbl = self._tr("btn_in_vocab")
        for lw in self.lane_widgets:
            code = lw["combo"].currentData()
            self._style_vocab_button(lw["save"], self._is_in_vocab(ev, code), save_lbl, saved_lbl)
        for side in self.conv_sides:
            code = side["combo"].currentData()
            self._style_vocab_button(side["save"], self._is_in_vocab(ev, code), save_lbl, saved_lbl)

    def _render_selected_event(self) -> None:
        ev = self.selected_event
        if not ev:
            return
        self.lbl_ev_meta.setText(
            self._tr(
                "ev_meta",
                seq=ev["sequence_in_profile"],
                dt=ev["world_datetime"],
                spk=self._localize_speaker(ev),
                key=ev["text_key"],
            )
        )
        vstat = self._get_cached_voice_pack_status()
        self._refresh_all_lang_combos()
        is_choice_no_audio = (ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice") and not ev.get("voice_path")
        for lw in self.lane_widgets:
            code = lw["combo"].currentData()
            txt = self._get_event_text(ev, code) or self._tr("no_translation")
            lw["text"].setPlainText(txt)
            can_play = (not is_choice_no_audio) and bool(self.game_dir and code in VOICE_LANG_FOLDERS and vstat.get(code, {}).get("installed"))
            lw["play"].setEnabled(can_play)
            lw["play"].setText(self._tr("btn_listen") if can_play else (self._tr("choice_no_audio") if is_choice_no_audio else self._tr("no_audio")))
        self._update_vocab_buttons()
