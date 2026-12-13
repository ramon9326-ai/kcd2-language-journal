"""Audio playback, seek, speed, and A-B loop UI actions mixin for MainWindow."""
from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QMessageBox,
)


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
            self.btn_pause.setText(self._tr("btn_resume"))
        elif st in ("ready", "ended") and self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit({"command": "play"}, tag="control")
            self.audio.last_status["state"] = "playing"
            self.btn_pause.setText(self._tr("btn_resume"))
        elif self._last_played_code:
            if getattr(self, "_last_play_from_vocab", False) and self.selected_vocab_card:
                self._play_vocab_code(self._last_played_code)
            elif self.selected_event:
                self._play_code(self._last_played_code)

    def _ui_stop(self) -> None:
        self._autoplay_waiting_for_next = False
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit({"command": "stop"}, tag="control")
        dur = float(self.audio.last_status.get("duration_seconds", 0.0) or 0.0)
        self.audio.last_status["state"] = "ready" if dur > 0.0 else "empty"
        self.audio.last_status["position_seconds"] = 0.0
        self.btn_pause.setText(self._tr("btn_resume"))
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
        cur_state = st.get("state")
        prev_state = getattr(self, "_prev_audio_state", None)
        self._prev_audio_state = cur_state
        self.lbl_pos.setText(f"{pos:.1f}s / {dur:.1f}s")
        self.btn_pause.setText(self._tr("btn_pause") if cur_state == "playing" else self._tr("btn_resume"))
        self.slider.set_state(dur, self.ab_start_s, self.ab_end_s, self.ab_loop)
        if not self.seeking_drag and dur > 0:
            self.slider.setValue(min(1000, int((pos / dur) * 1000)))
        if (
            tag == "status"
            and cur_state == "ended"
            and prev_state == "playing"
            and not self.loop_all
            and not self.ab_loop
            and hasattr(self, "chk_conv_autoplay")
            and self.chk_conv_autoplay.isChecked()
            and hasattr(self, "tabs")
            and self.tabs.currentWidget() is getattr(self, "tab_convs", None)
            and not getattr(self, "_last_play_from_vocab", False)
        ):
            self._advance_conv_autoplay()

    def _advance_conv_autoplay(self) -> None:
        if not hasattr(self, "conv_lines") or self.conv_lines.count() <= 0:
            return
        last_seq = int(getattr(self, "_autoplay_last_seq", 0) or 0)
        newest_first = bool(getattr(self, "_conv_newest_first", True))
        # Walk from oldest to newest
        indices = range(self.conv_lines.count() - 1, -1, -1) if newest_first else range(self.conv_lines.count())
        cur_row = self.conv_lines.currentRow()
        if last_seq <= 0 and 0 <= cur_row < self.conv_lines.count():
            cur_it = self.conv_lines.item(cur_row)
            cur_ev = cur_it.data(Qt.ItemDataRole.UserRole) if cur_it else None
            if isinstance(cur_ev, dict):
                last_seq = int(cur_ev.get("sequence_in_profile") or 0)
        for r in indices:
            it = self.conv_lines.item(r)
            ev = it.data(Qt.ItemDataRole.UserRole) if it else None
            if not isinstance(ev, dict):
                continue
            ev_seq = int(ev.get("sequence_in_profile") or 0)
            if ev_seq <= last_seq:
                continue
            is_choice_no_audio = (
                ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice"
            ) and not ev.get("voice_path")
            if not is_choice_no_audio and ev.get("voice_path"):
                self._autoplay_waiting_for_next = False
                self.conv_lines.setCurrentRow(r)
                self.conv_lines.scrollToItem(it)
                code = self._last_played_code or (
                    self.conv_sides[0]["combo"].currentData() if getattr(self, "conv_sides", None) else "cs"
                )
                if code:
                    self._play_code(code)
                return
        self._autoplay_waiting_for_next = True

    def _on_audio_error(self, tag: str, err: str) -> None:
        if tag in ("status", "warmup", "set_pak_index_cache") or getattr(self, "_shutting_down", False):
            return
        self.lbl_pos.setText("0.0s / 0.0s")
        QMessageBox.warning(self, "Ошибка воспроизведения", err)
