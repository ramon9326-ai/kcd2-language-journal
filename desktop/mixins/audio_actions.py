"""Audio playback, seek, speed, and A-B loop UI actions mixin for MainWindow."""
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


class AudioActionsMixin:
    def _ui_toggle_pause(self) -> None:
        st = self.audio.last_status.get("state")
        if st == "playing":
            self.audio.submit({"command": "pause"}, tag="control")
            self.audio.last_status["state"] = "paused"
            self.btn_pause.setText(self._tr("btn_resume"))
        elif st == "paused":
            self.audio.submit({"command": "resume"}, tag="control")
            self.audio.last_status["state"] = "playing"
            self.btn_pause.setText(self._tr("btn_pause"))
        elif st in ("ready", "ended") and self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit({"command": "play"}, tag="control")
            self.audio.last_status["state"] = "playing"
            self.btn_pause.setText(self._tr("btn_pause"))
        elif self._last_played_code:
            if getattr(self, "_last_play_from_vocab", False) and self.selected_vocab_card:
                self._play_vocab_code(self._last_played_code)
            elif self.selected_event:
                self._play_code(self._last_played_code)

    def _ui_stop(self) -> None:
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit({"command": "stop"}, tag="control")
        dur = float(self.audio.last_status.get("duration_seconds", 0.0) or 0.0)
        self.audio.last_status["state"] = "ready" if dur > 0.0 else "empty"
        self.audio.last_status["position_seconds"] = 0.0
        self.btn_pause.setText(self._tr("btn_pause"))
        self.slider.setValue(0)
        self.lbl_pos.setText(f"0.0s / {dur:.1f}s")

    def _ui_change_speed(self, txt: str) -> None:
        spd = float(txt.rstrip("x"))
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit({"command": "set_speed", "speed": spd}, tag="control")

    def _ui_mark_a(self) -> None:
        self.ab_start_s = round(float(self.audio.last_status.get("position_seconds", 0.0)), 2)
        self.btn_a.setText(f"A: {self.ab_start_s:.1f}s")
        self._sync_ab()

    def _ui_mark_b(self) -> None:
        self.ab_end_s = round(float(self.audio.last_status.get("position_seconds", 0.0)), 2)
        self.btn_b.setText(f"B: {self.ab_end_s:.1f}s")
        self._sync_ab()

    def _ui_toggle_repeat(self) -> None:
        self.loop_all = not self.loop_all
        self.btn_repeat.setText(self._tr("btn_repeat_on" if self.loop_all else "btn_repeat_off"))
        if self.loop_all and self.ab_loop:
            self.ab_loop = False
            self.btn_ab_loop.setText(self._tr("btn_ab_off"))
            self._sync_ab()
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit({"command": "set_loop", "loop": self.loop_all}, tag="control")

    def _ui_toggle_ab(self) -> None:
        self.ab_loop = not self.ab_loop
        if self.ab_loop:
            if self.loop_all:
                self.loop_all = False
                self.btn_repeat.setText(self._tr("btn_repeat_off"))
                if self.audio.proc is not None and self.audio.proc.poll() is None:
                    self.audio.submit({"command": "set_loop", "loop": False}, tag="control")
            if self.ab_end_s <= self.ab_start_s:
                dur = float(self.audio.last_status.get("duration_seconds", 0.0))
                if dur > 0.2:
                    self.ab_end_s = round(dur, 2)
                    self.btn_b.setText(f"B: {self.ab_end_s:.1f}s")
        self.btn_ab_loop.setText(self._tr("btn_ab_on" if self.ab_loop else "btn_ab_off"))
        self._sync_ab()

    def _ui_ab_dragged(self, a_s: float, b_s: float, is_final: bool) -> None:
        self.ab_start_s = round(a_s, 2)
        self.ab_end_s = round(b_s, 2)
        self.btn_a.setText(f"A: {self.ab_start_s:.1f}s")
        self.btn_b.setText(f"B: {self.ab_end_s:.1f}s")
        now = time.monotonic()
        if is_final or (now - getattr(self, "_last_ab_sync_t", 0.0)) >= 0.08:
            self._last_ab_sync_t = now
            self._sync_ab()

    def _sync_ab(self) -> None:
        dur = float(self.audio.last_status.get("duration_seconds", 0.0))
        self.slider.set_state(dur, self.ab_start_s, self.ab_end_s, self.ab_loop)
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit(
                {"command": "set_ab", "ab_start_s": self.ab_start_s, "ab_end_s": self.ab_end_s, "ab_loop": self.ab_loop},
                tag="control",
            )

    def _ui_seek_ratio(self, ratio: float) -> None:
        self.seeking_drag = False
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit({"command": "seek_ratio", "ratio": ratio}, tag="control")

    def _ui_seek_released(self) -> None:
        self._ui_seek_ratio(self.slider.value() / 1000.0)

    def _on_audio_tick(self) -> None:
        if not self.isVisible():
            return
        if self.audio.proc is None or self.audio.proc.poll() is not None:
            return
        self.audio.submit({"command": "status"}, tag="status", timeout_s=3.0, skip_if_busy=True)

    def _on_audio_result(self, tag: str, st: dict) -> None:
        if tag in ("warmup", "set_pak_index_cache"):
            return
        if not isinstance(st, dict) or "position_seconds" not in st:
            return
        pos = float(st.get("position_seconds", 0.0))
        dur = float(st.get("duration_seconds", 0.0))
        self.lbl_pos.setText(f"{pos:.1f}s / {dur:.1f}s")
        self.btn_pause.setText(self._tr("btn_resume") if st.get("state") == "paused" else self._tr("btn_pause"))
        self.slider.set_state(dur, self.ab_start_s, self.ab_end_s, self.ab_loop)
        if not self.seeking_drag and dur > 0:
            self.slider.setValue(min(1000, int((pos / dur) * 1000)))

    def _on_audio_error(self, tag: str, err: str) -> None:
        if tag in ("status", "warmup", "set_pak_index_cache") or getattr(self, "_shutting_down", False):
            return
        self.lbl_pos.setText("0.0s / 0.0s")
        QMessageBox.warning(self, "Ошибка воспроизведения", err)
