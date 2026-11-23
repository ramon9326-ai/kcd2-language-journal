#!/usr/bin/env python3
"""Standalone Interactive In-Game UI Preview & Debug Adapter ('переходник').

Executes the exact compiled DoAction bytecode from Libs/UI/LanguageJournal.gfx
(inside lj_uiprobe_p1_journal.pak) without launching Kingdom Come: Deliverance II.
Renders the live 1920x1080 AS2 MovieClip hierarchy in a PySide6 window, forwards
mouse clicks, wheel scroll, Spacebar, and onEnterFrame ticks, and routes
onJournalAction / fscommand events through log_bridge.dispatch_bridge_line +
audio_worker.py so UI & script changes can be tested immediately.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))
if str(ROOT / "experiments" / "05-game-bridge") not in sys.path:
    sys.path.insert(0, str(ROOT / "experiments" / "05-game-bridge"))

from tests.test_p1_journal_ui import (
    AS2Function,
    AS2MovieClip,
    AS2VM,
    PAK_PATH,
    extract_do_action_and_font_from_gfx,
    parse_html_meta,
)

BUILD_SCRIPT = ROOT / "experiments" / "08-core-dialogue-slice" / "build_p1_journal.py"
WORKER_SCRIPT = ROOT / "experiments" / "04-player-controls" / "audio_worker.py"
DEFAULT_KCD2_LOC = Path(r"D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Localization")

LANG_CODE_TO_WORKER = {
    "cs": "czech",
    "en": "english",
    "fr": "french",
    "de": "german",
    "ja": "japanese",
    "es": "spanish",
}


def _detect_installed_voices_csv() -> str:
    found: list[str] = []
    loc_dir = DEFAULT_KCD2_LOC
    if loc_dir.is_dir():
        mapping = {
            "cs": "Czech_xml.pak",
            "en": "English_xml.pak",
            "fr": "French_xml.pak",
            "de": "German_xml.pak",
            "ja": "Japanese_xml.pak",
            "es": "Spanish_xml.pak",
        }
        for code, fname in mapping.items():
            if (loc_dir / fname).is_file():
                found.append(code)
    return ",".join(found) if found else "cs,en"


def _compute_mc_bounds(mc: AS2MovieClip, ox: float, oy: float, sx: float, sy: float) -> tuple[float, float, float, float] | None:
    ax = ox + float(mc.get("_x", 0)) * sx
    ay = oy + float(mc.get("_y", 0)) * sy
    xscale = sx * float(mc.get("_xscale", 100.0)) / 100.0
    yscale = sy * float(mc.get("_yscale", 100.0)) / 100.0

    min_x, min_y = float("inf"), float("inf")
    max_x, max_y = float("-inf"), float("-inf")
    has_box = False

    for op in mc.draw_ops:
        _, rx, ry, rw, rh, _fill, _line = op
        x0, y0 = ax + rx * xscale, ay + ry * yscale
        x1, y1 = ax + (rx + rw) * xscale, ay + (ry + rh) * yscale
        min_x = min(min_x, x0, x1)
        min_y = min(min_y, y0, y1)
        max_x = max(max_x, x0, x1)
        max_y = max(max_y, y0, y1)
        has_box = True

    tf = mc.get("tField")
    if isinstance(tf, AS2MovieClip):
        tw = float(tf.get("_width", 0)) * xscale
        th = float(tf.get("_height", 0)) * yscale
        if tw > 0 and th > 0:
            min_x = min(min_x, ax)
            min_y = min(min_y, ay)
            max_x = max(max_x, ax + tw)
            max_y = max(max_y, ay + th)
            has_box = True

    for child in mc.children.values():
        if not child.get("_visible", True):
            continue
        cb = _compute_mc_bounds(child, ax, ay, xscale, yscale)
        if cb is not None:
            min_x = min(min_x, cb[0])
            min_y = min(min_y, cb[1])
            max_x = max(max_x, cb[2])
            max_y = max(max_y, cb[3])
            has_box = True

    return (min_x, min_y, max_x, max_y) if has_box else None


def _collect_clickable_nodes(
    mc: AS2MovieClip,
    ox: float = 0.0,
    oy: float = 0.0,
    sx: float = 1.0,
    sy: float = 1.0,
    out: list[tuple[AS2MovieClip, tuple[float, float, float, float]]] | None = None,
) -> list[tuple[AS2MovieClip, tuple[float, float, float, float]]]:
    if out is None:
        out = []
    if not mc.get("_visible", True):
        return out
    ax = ox + float(mc.get("_x", 0)) * sx
    ay = oy + float(mc.get("_y", 0)) * sy
    xscale = sx * float(mc.get("_xscale", 100.0)) / 100.0
    yscale = sy * float(mc.get("_yscale", 100.0)) / 100.0

    if isinstance(mc.get("onRelease"), AS2Function):
        bounds = _compute_mc_bounds(mc, ox, oy, sx, sy)
        if bounds is not None:
            out.append((mc, bounds))

    for child in sorted(mc.children.values(), key=lambda c: int(c.get("_depth", 0))):
        _collect_clickable_nodes(child, ax, ay, xscale, yscale, out)
    return out


class InGameUISession:
    """Headless + interactive session driving LanguageJournal.gfx bytecode + bridge."""

    def __init__(self, pak_path: Path = PAK_PATH, real_audio: bool = False) -> None:
        self.pak_path = Path(pak_path)
        self.real_audio = bool(real_audio)
        self.vm: AS2VM | None = None
        self.worker: subprocess.Popen | None = None
        self.request_id: int = 0
        self.logs: list[str] = []
        self._live_seq_counter = 9000
        self.records_path: Path | None = None
        self._last_worker_poll: float = 0.0
        self.load_gfx()

    def log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        self.logs.append(f"[{ts}] {msg}")
        if len(self.logs) > 400:
            self.logs = self.logs[-300:]

    def load_gfx(self) -> None:
        if not self.pak_path.is_file():
            raise FileNotFoundError(f"PAK not found: {self.pak_path}")
        with ZipFile(self.pak_path) as zf:
            gfx_bytes = zf.read("Libs/UI/LanguageJournal.gfx")
        do_action, _font_cps = extract_do_action_and_font_from_gfx(gfx_bytes)
        self.vm = AS2VM(do_action)
        self.vm.fscommands.clear()
        self.sync_host_state()
        self.log(f"Loaded LanguageJournal.gfx ({len(do_action)} bytes DoAction) from {self.pak_path.name}")

    def sync_host_state(self) -> None:
        if self.vm is None:
            return
        try:
            from profile_db import JournalDatabase, get_default_data_dir, load_capture_settings

            data_dir = get_default_data_dir()
            db_path = data_dir / "journal.db"
            cfg = load_capture_settings(data_dir)
            self.vm.root["g_recordAmbient"] = bool(cfg.get("record_ambient", False))
            if db_path.is_file():
                db = JournalDatabase(db_path)
                ctx = db.get_active_context()
                profs = db.list_profiles()
                packed = "\x1e".join(
                    f"{p['profile_id']}\x1f{p['name']}\x1f{p.get('event_count', 0)}\x1f{p.get('vocab_count', 0)}"
                    for p in profs
                )
                self.vm.call_global("fc_setProfilesPack", packed)
                ev_cnt = len(db.get_events(ctx["profile_id"], ctx["playthrough_id"]))
                self.vm.call_global("fc_setProfileState", ctx["profile_id"], ctx["profile_name"], ev_cnt)
        except Exception as exc:
            self.log(f"Profile sync warning: {exc}")

        try:
            installed_csv = _detect_installed_voices_csv()
            self.vm.call_global("fc_setDownloadProgress", "none", 100.0, "", installed_csv)
        except Exception as exc:
            self.log(f"Voice pack sync warning: {exc}")

        self._sync_profile_events_from_db()

    def _sync_profile_events_from_db(self) -> None:
        if self.vm is None:
            return
        try:
            from profile_db import JournalDatabase, get_default_data_dir

            db_path = get_default_data_dir() / "journal.db"
            if not db_path.is_file():
                return
            db = JournalDatabase(db_path)
            ctx = db.get_active_context()
            db_events = db.get_events(ctx["profile_id"], ctx["playthrough_id"])
            as2_events = []
            for ev in reversed(db_events):
                tr = ev.get("translations") or {}
                def _t(xml_name: str) -> str:
                    v = tr.get(xml_name)
                    if isinstance(v, list):
                        return str(v[0]) if v else ""
                    return str(v or "")

                spk_ru = str(ev.get("speaker_ru") or "NPC")
                spk_en = str(ev.get("speaker_en") or spk_ru)
                as2_events.append({
                    "seq": int(ev.get("sequence_in_profile") or 0),
                    "time": str(ev.get("world_datetime") or ""),
                    "ctx": "Игра: база профиля",
                    "role": str(ev.get("role") or "npc"),
                    "source_kind": str(ev.get("source_kind") or "ambient"),
                    "status": str(ev.get("status") or "key_matched"),
                    "key": str(ev.get("text_key") or ""),
                    "speaker_ru": spk_ru,
                    "speaker_en": spk_en,
                    "speaker_cs": spk_en,
                    "speaker_pl": spk_en,
                    "texts": {
                        "ru": _t("Russian"),
                        "en": _t("English"),
                        "cs": _t("Czech"),
                        "pl": _t("Polish"),
                        "fr": _t("French"),
                        "de": _t("German"),
                        "ja": _t("Japanese"),
                        "es": _t("Spanish"),
                    },
                })
            self.vm.root["g_events"] = as2_events
            self.vm.root["g_selectedIdx"] = 0
            self.vm.root["g_listScroll"] = 0
            self.vm.root["g_convOpen"] = False
            self.vm.call_global("rebuildConvGroups")
            self.vm.call_global("rebuildViewList")
            self.vm.call_global("renderJournal")

            import json
            rec_path = get_default_data_dir() / "preview_records.jsonl"
            rec_lines = [
                json.dumps({
                    "sequence_in_log": ev["sequence_in_profile"],
                    "voice_path": ev.get("voice_path") or "",
                    "text_key": ev.get("text_key") or "",
                    "translations": ev.get("translations") or {},
                    "voice_candidates": {},
                }, ensure_ascii=False)
                for ev in db_events
            ]
            rec_path.write_text("\n".join(rec_lines) + ("\n" if rec_lines else ""), encoding="utf-8")
            self.records_path = rec_path
            self.log(f"Synced {len(as2_events)} events from JournalDatabase ({ctx['profile_name']})")
        except Exception as exc:
            self.log(f"DB event sync warning: {exc}")

    def _ensure_worker(self) -> subprocess.Popen | None:
        if not self.real_audio:
            return None
        if self.worker is not None and self.worker.poll() is None:
            return self.worker
        if not WORKER_SCRIPT.is_file():
            self.log(f"AudioWorker missing: {WORKER_SCRIPT}")
            return None
        self.worker = subprocess.Popen(
            [sys.executable, "-X", "utf8", str(WORKER_SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf8",
        )
        self.log("Started AudioWorker subprocess")
        return self.worker

    def close(self) -> None:
        if self.worker is not None and self.worker.poll() is None:
            try:
                import json

                assert self.worker.stdin is not None
                self.worker.stdin.write(json.dumps({"command": "quit"}) + "\n")
                self.worker.stdin.flush()
                self.worker.wait(timeout=3)
            except Exception:
                self.worker.terminate()
        self.worker = None

    def hit_test(self, x1920: float, y1080: float) -> AS2MovieClip | None:
        if self.vm is None:
            return None
        root_mc = self.vm.root.get("g_rootMC")
        if not isinstance(root_mc, AS2MovieClip):
            return None
        nodes = _collect_clickable_nodes(root_mc)
        for mc, (x0, y0, x1, y1) in reversed(nodes):
            if x0 <= x1920 <= x1 and y0 <= y1080 <= y1:
                return mc
        return None

    def click_at(self, x1920: float, y1080: float) -> AS2MovieClip | None:
        if self.vm is None:
            return None
        mc = self.hit_test(x1920, y1080)
        if mc is None:
            return None
        self.vm.click_button(mc)
        self._process_fscommands()
        return mc

    def wheel(self, delta_steps: int) -> None:
        if self.vm is None or delta_steps == 0:
            return
        mouse_obj = self.vm.root.get("Mouse")
        listeners = getattr(mouse_obj, "listeners", []) if mouse_obj is not None else []
        for lst in listeners:
            if isinstance(lst, dict) and isinstance(lst.get("onMouseWheel"), AS2Function):
                fn: AS2Function = lst["onMouseWheel"]
                local_scope = {p: (delta_steps if i == 0 else None) for i, p in enumerate(fn.params)}
                self.vm._execute(fn.code, [local_scope, self.vm.root], this_obj=lst)
        self._process_fscommands()

    def press_space(self) -> None:
        if self.vm is None:
            return
        self.vm.key_down_32 = True
        self.vm.tick_frame(16)
        self.vm.key_down_32 = False
        self._process_fscommands()

    def tick(self, step_ms: int = 16) -> None:
        if self.vm is None:
            return
        self.vm.tick_frame(step_ms)
        self._process_fscommands()
        if (
            self.real_audio
            and self.worker is not None
            and self.worker.poll() is None
            and self.vm.root.get("g_playState") in ("playing", "paused")
        ):
            self._sync_audio_worker_status(force=False)

    def _sync_audio_worker_status(self, force: bool = False) -> None:
        if self.vm is None or self.worker is None or self.worker.poll() is not None:
            return
        now = time.monotonic()
        if not force and (now - self._last_worker_poll) < 0.10:
            return
        self._last_worker_poll = now
        try:
            import log_bridge

            st = log_bridge.command(self.worker, {"command": "status"})
            dur_ms = int(round(float(st.get("duration_seconds", 0.0)) * 1000))
            pos_ms = int(round(float(st.get("position_seconds", 0.0)) * 1000))
            w_state = str(st.get("state") or "")
            if dur_ms > 0:
                self.vm.root["g_playDurMs"] = dur_ms
            if w_state == "playing":
                self.vm.root["g_playState"] = "playing"
                self.vm.root["g_playPosMs"] = pos_ms
                self.vm.root["g_playLeadInMs"] = 0
            elif w_state == "paused":
                self.vm.root["g_playState"] = "paused"
                self.vm.root["g_playPosMs"] = pos_ms
            elif w_state == "stopped" and self.vm.root.get("g_playState") == "playing":
                self.vm.root["g_playState"] = "ended"
                if dur_ms > 0:
                    self.vm.root["g_playPosMs"] = dur_ms
            if "updatePlayerBar" in self.vm.functions:
                self.vm.call_global("updatePlayerBar")
        except Exception:
            pass

    def inject_test_event(
        self,
        speaker: str = "Степан (NPC)",
        primary: str = "Тестовая живая реплика из отладчика!",
        l1: str = "Testovací živá replika z debuggeru!",
        l2: str = "Test live line from the UI debugger!",
    ) -> int:
        if self.vm is None:
            return 0
        self._live_seq_counter += 1
        seq = self._live_seq_counter
        ts = time.strftime("%d.%m.%Y %H:%M:%S")
        sep = "\x1f"
        meta_pack = sep.join([ts, "Отладчик: live", "npc", "conversation", "key_matched", f"debug_live_{seq}"])
        spk_pack = sep.join([speaker, speaker, speaker, speaker])
        txt_pack = sep.join([primary, l2, l1, l2, l2, l2, l2, l2])
        added = self.vm.call_global("fc_appendLiveEventPack", seq, meta_pack, spk_pack, txt_pack)
        self.log(f"Injected live event seq={seq} added={added}")
        return 1 if added else 0

    def rebuild_gfx_and_reload(self) -> tuple[bool, str]:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", str(BUILD_SCRIPT)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "build failed").strip()
            self.log(f"Rebuild FAILED: {err}")
            return False, err
        self.load_gfx()
        self.log("Rebuild OK -> LanguageJournal.gfx reloaded")
        return True, "OK"

    def _action_to_bridge_marker(self, act: str, val: str) -> str | None:
        if act == "play_seq" and ":" in val:
            s_seq, s_lang = val.split(":", 1)
            lang = LANG_CODE_TO_WORKER.get(s_lang, s_lang)
            return f"[LJBRIDGE_PLAY] seq={s_seq} lang={lang}"
        if act == "preload_seq":
            return f"[LJBRIDGE_PRELOAD] seq={val}"
        if act == "stop":
            return "[LJBRIDGE_STOP]"
        if act == "pause_voice":
            return "[LJBRIDGE_PAUSE]"
        if act == "repeat_voice":
            return "[LJBRIDGE_REPEAT]"
        if act == "seek_ratio":
            return f"[LJBRIDGE_SEEK] ratio={val}"
        if act == "set_speed":
            return f"[LJBRIDGE_SPEED] rate={val}"
        if act == "save_word":
            parts = val.split(":")
            if len(parts) >= 4:
                return f"[LJBRIDGE_SAVE_WORD] seq={parts[0]} status={parts[1]} a={parts[2]} b={parts[3]}"
            return f"[LJBRIDGE_SAVE_WORD] seq={val} status=learning a=0 b=0"
        if act == "copy_text":
            return f"[LJBRIDGE_COPY] payload={val}"
        if act == "export_vocab":
            return "[LJBRIDGE_EXPORT_VOCAB]"
        if act == "open_export_dir":
            return "[LJBRIDGE_OPEN_EXPORT_DIR]"
        if act == "install_voice":
            return f"[LJBRIDGE_INSTALL_VOICE] lang={val}"
        if act == "remove_voice":
            return f"[LJBRIDGE_REMOVE_VOICE] lang={val}"
        if act == "rescan_packs":
            return "[LJBRIDGE_RESCAN_PACKS]"
        if act == "clear_dl_cache":
            return "[LJBRIDGE_CLEAR_DL_CACHE]"
        if act == "install_desktop":
            return "[LJBRIDGE_INSTALL_DESKTOP]"
        if act == "select_profile":
            return f"[LJBRIDGE_SELECT_PROFILE] id={val}"
        if act == "cycle_profile":
            return "[LJBRIDGE_CYCLE_PROFILE]"
        if act == "new_profile":
            return "[LJBRIDGE_NEW_PROFILE]"
        if act == "confirm_delete_profile":
            return f"[LJBRIDGE_DELETE_PROFILE] id={val}"
        if act == "confirm_clear_dialogs":
            return f"[LJBRIDGE_CLEAR_DIALOGS] id={val}"
        if act == "toggle_ambient":
            return "[LJBRIDGE_TOGGLE_AMBIENT]"
        return None

    def _process_fscommands(self) -> None:
        if self.vm is None or not self.vm.fscommands:
            return
        cmds = list(self.vm.fscommands)
        self.vm.fscommands.clear()
        for cmd_name, args in cmds:
            self.log(f"fscommand: {cmd_name}({', '.join(repr(a) for a in args)})")
            if cmd_name == "onJournalAction" and len(args) >= 2:
                act = str(args[0])
                val = str(args[1])
                marker = self._action_to_bridge_marker(act, val)
                if marker:
                    self._dispatch_marker(act, marker)

    def _dispatch_marker(self, act: str, marker: str) -> None:
        # Profile/ambient/packs/copy/save work directly without audio worker;
        # audio commands require AudioWorker when real_audio=True.
        needs_audio = act in {"play_seq", "preload_seq", "stop", "pause_voice", "repeat_voice", "seek_ratio", "set_speed"}
        if needs_audio and not self.real_audio:
            self.log(f"bridge (dry-run): {marker}")
            return

        worker = self._ensure_worker() if needs_audio else None
        if needs_audio and worker is None:
            self.log(f"bridge (no worker): {marker}")
            return

        try:
            import log_bridge

            self.request_id = log_bridge.dispatch_bridge_line(
                marker, worker, self.request_id, records_path=self.records_path
            )
            self.log(f"bridge OK: {marker}")
            if act in {"play_seq", "preload_seq", "pause_voice", "repeat_voice", "seek_ratio", "stop"}:
                self._sync_audio_worker_status(force=True)
            if act in {"select_profile", "cycle_profile", "new_profile", "confirm_delete_profile", "confirm_clear_dialogs", "toggle_ambient", "rescan_packs"}:
                self.sync_host_state()
        except Exception as exc:
            self.log(f"bridge ERROR ({marker}): {exc}")


def run_gui(session: InGameUISession) -> int:
    from PySide6.QtCore import QRectF, Qt, QTimer
    from PySide6.QtGui import QColor, QFont, QPainter, QPen
    from PySide6.QtWidgets import (
        QApplication,
        QCheckBox,
        QHBoxLayout,
        QLabel,
        QMainWindow,
        QPlainTextEdit,
        QPushButton,
        QSplitter,
        QVBoxLayout,
        QWidget,
    )

    class AS2CanvasWidget(QWidget):
        def __init__(self, sess: InGameUISession, status_cb) -> None:
            super().__init__()
            self.sess = sess
            self.status_cb = status_cb
            self.setMouseTracking(True)
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self._scale = 1.0
            self._off_x = 0.0
            self._off_y = 0.0

        def _to_stage(self, pos) -> tuple[float, float]:
            x1920 = (pos.x() - self._off_x) / max(self._scale, 1e-6)
            y1080 = (pos.y() - self._off_y) / max(self._scale, 1e-6)
            return x1920, y1080

        def mouseMoveEvent(self, event) -> None:
            sx, sy = self._to_stage(event.position())
            hit = self.sess.hit_test(sx, sy)
            if hit is not None:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
                self.status_cb(f"({sx:.0f}, {sy:.0f}) | Кнопка: {hit.get('actType', '')}:{hit.get('actVal', '')}")
            else:
                self.setCursor(Qt.CursorShape.ArrowCursor)
                self.status_cb(f"({sx:.0f}, {sy:.0f})")

        def mousePressEvent(self, event) -> None:
            if event.button() == Qt.MouseButton.LeftButton:
                sx, sy = self._to_stage(event.position())
                self.sess.click_at(sx, sy)
                self.update()
                self.status_cb(None)

        def wheelEvent(self, event) -> None:
            delta = event.angleDelta().y()
            if delta != 0:
                step = 3 if delta > 0 else -3
                self.sess.wheel(step)
                self.update()

        def keyPressEvent(self, event) -> None:
            if event.key() == Qt.Key.Key_Space:
                self.sess.press_space()
                self.update()
                self.status_cb(None)
            else:
                super().keyPressEvent(event)

        def paintEvent(self, _event) -> None:
            painter = QPainter(self)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.fillRect(self.rect(), QColor(10, 9, 8))

            w, h = self.width(), self.height()
            scale = min(w / 1920.0, h / 1080.0)
            off_x = (w - 1920.0 * scale) / 2.0
            off_y = (h - 1080.0 * scale) / 2.0
            self._scale = scale
            self._off_x = off_x
            self._off_y = off_y

            painter.translate(off_x, off_y)
            painter.scale(scale, scale)
            painter.fillRect(QRectF(0, 0, 1920, 1080), QColor(14, 12, 10))

            if self.sess.vm is not None:
                root_mc = self.sess.vm.root.get("g_rootMC")
                if isinstance(root_mc, AS2MovieClip):
                    self._draw_mc(painter, root_mc, 0.0, 0.0, 1.0, 1.0)

        def _draw_mc(
            self,
            painter: QPainter,
            mc: AS2MovieClip,
            ox: float,
            oy: float,
            sx: float,
            sy: float,
        ) -> None:
            if not mc.get("_visible", True):
                return
            ax = ox + float(mc.get("_x", 0)) * sx
            ay = oy + float(mc.get("_y", 0)) * sy
            xscale = sx * float(mc.get("_xscale", 100.0)) / 100.0
            yscale = sy * float(mc.get("_yscale", 100.0)) / 100.0

            for op in mc.draw_ops:
                _, rx, ry, rw, rh, fill_info, line_info = op
                x0, y0 = ax + rx * xscale, ay + ry * yscale
                w_r, h_r = rw * xscale, rh * yscale
                if fill_info and fill_info[1] > 0:
                    col_int, alpha_pct = fill_info
                    c = QColor((col_int >> 16) & 0xFF, (col_int >> 8) & 0xFF, col_int & 0xFF, int(alpha_pct * 2.55))
                    painter.setBrush(c)
                else:
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                if line_info and line_info[0] > 0 and line_info[2] > 0:
                    thick, col_int, alpha_pct = line_info
                    lc = QColor((col_int >> 16) & 0xFF, (col_int >> 8) & 0xFF, col_int & 0xFF, int(alpha_pct * 2.55))
                    painter.setPen(QPen(lc, max(1.0, float(thick))))
                else:
                    painter.setPen(Qt.PenStyle.NoPen)
                painter.drawRect(QRectF(x0, y0, w_r, h_r))

            tf = mc.get("tField")
            if isinstance(tf, AS2MovieClip) and tf.get("htmlText"):
                html_str = str(tf["htmlText"])
                align, sz, col_hex, plain = parse_html_meta(html_str)
                tw = float(tf.get("_width", 400)) * xscale
                th = float(tf.get("_height", 60)) * yscale
                font = QFont("Segoe UI")
                font.setPixelSize(max(10, sz))
                if "<b>" in html_str:
                    font.setBold(True)
                if "<i>" in html_str:
                    font.setItalic(True)
                painter.setFont(font)
                painter.setPen(QColor(col_hex))
                flags = Qt.TextFlag.TextWordWrap
                if align == "center":
                    flags |= Qt.AlignmentFlag.AlignHCenter
                elif align == "right":
                    flags |= Qt.AlignmentFlag.AlignRight
                else:
                    flags |= Qt.AlignmentFlag.AlignLeft
                flags |= Qt.AlignmentFlag.AlignTop
                painter.drawText(QRectF(ax, ay, max(20.0, tw), max(20.0, th)), flags, plain)

            for child in sorted(mc.children.values(), key=lambda c: int(c.get("_depth", 0))):
                self._draw_mc(painter, child, ax, ay, xscale, yscale)

    class PreviewWindow(QMainWindow):
        def __init__(self, sess: InGameUISession) -> None:
            super().__init__()
            self.sess = sess
            self.setWindowTitle("KCD2 Language Journal — Отладчик внутриигрового окна (Home)")
            self.resize(1360, 860)
            self.setStyleSheet("background:#12100d; color:#f2e8d5;")

            central = QWidget()
            self.setCentralWidget(central)
            vbox = QVBoxLayout(central)
            vbox.setContentsMargins(6, 6, 6, 6)
            vbox.setSpacing(6)

            bar = QHBoxLayout()
            btn_reload = QPushButton("⟳ Перезагрузить GFX")
            btn_rebuild = QPushButton("🔨 Пересобрать PAK + Reload")
            btn_live = QPushButton("+ Тест Live-реплика")
            chk_audio = QCheckBox("🔊 Реальный звук (AudioWorker)")
            chk_audio.setChecked(sess.real_audio)
            chk_log = QCheckBox("📋 Консоль моста")
            chk_log.setChecked(False)
            self.lbl_status = QLabel("(0, 0)")
            self.lbl_status.setStyleSheet("color:#d4b375;")

            for b in (btn_reload, btn_rebuild, btn_live):
                b.setStyleSheet(
                    "QPushButton{background:#292218;border:1px solid #755b33;padding:5px 10px;color:#f2e8d5;}"
                    "QPushButton:hover{background:#3a3022;border-color:#c9a461;}"
                )
            bar.addWidget(btn_reload)
            bar.addWidget(btn_rebuild)
            bar.addWidget(btn_live)
            bar.addWidget(chk_audio)
            bar.addWidget(chk_log)
            bar.addStretch(1)
            bar.addWidget(self.lbl_status)
            vbox.addLayout(bar)

            splitter = QSplitter(Qt.Orientation.Horizontal)
            self.canvas = AS2CanvasWidget(sess, self._on_status)
            splitter.addWidget(self.canvas)

            self.log_box = QPlainTextEdit()
            self.log_box.setReadOnly(True)
            self.log_box.setMinimumWidth(280)
            self.log_box.setMaximumWidth(560)
            self.log_box.setStyleSheet("background:#0d0b09;color:#d6cbb8;border:1px solid #4a3b25;font-family:Consolas;")
            self.log_box.setVisible(False)
            splitter.addWidget(self.log_box)
            splitter.setStretchFactor(0, 1)
            splitter.setStretchFactor(1, 0)
            splitter.setSizes([1040, 320])
            vbox.addWidget(splitter, stretch=1)

            btn_reload.clicked.connect(self._on_reload)
            btn_rebuild.clicked.connect(self._on_rebuild)
            btn_live.clicked.connect(self._on_live)
            chk_audio.toggled.connect(self._on_audio_toggle)
            chk_log.toggled.connect(self.log_box.setVisible)

            self._timer = QTimer(self)
            self._timer.timeout.connect(self._on_tick)
            self._timer.start(33)

            self._last_db_sig = None
            self._db_sync_timer = QTimer(self)
            self._db_sync_timer.timeout.connect(self._on_db_sync_tick)
            self._db_sync_timer.start(1500)
            self._refresh_logs()

        def _on_db_sync_tick(self) -> None:
            try:
                from profile_db import JournalDatabase, get_default_data_dir

                db_path = get_default_data_dir() / "journal.db"
                if not db_path.is_file():
                    return
                db = JournalDatabase(db_path)
                ctx = db.get_active_context()
                profs = db.list_profiles()
                cnt = len(db.get_events(ctx["profile_id"], ctx["playthrough_id"]))
                sig = (ctx["profile_id"], ctx["playthrough_id"], ctx.get("history_generation", 1), len(profs), cnt)
                if self._last_db_sig is None:
                    self._last_db_sig = sig
                elif sig != self._last_db_sig:
                    self._last_db_sig = sig
                    self.sess.sync_host_state()
                    self.canvas.update()
                    self._refresh_logs()
            except Exception:
                pass

        def _on_status(self, txt: str | None) -> None:
            if txt is not None:
                self.lbl_status.setText(txt)
            self._refresh_logs()

        def _refresh_logs(self) -> None:
            joined = "\n".join(self.sess.logs[-60:])
            if joined != self.log_box.toPlainText():
                self.log_box.setPlainText(joined)
                sb = self.log_box.verticalScrollBar()
                sb.setValue(sb.maximum())

        def _on_reload(self) -> None:
            self.sess.load_gfx()
            self.canvas.update()
            self._refresh_logs()

        def _on_rebuild(self) -> None:
            self.lbl_status.setText("Пересборка PAK...")
            QApplication.processEvents()
            ok, msg = self.sess.rebuild_gfx_and_reload()
            self.lbl_status.setText("Пересборка OK" if ok else f"Ошибка: {msg[:80]}")
            self.canvas.update()
            self._refresh_logs()

        def _on_live(self) -> None:
            self.sess.inject_test_event()
            self.canvas.update()
            self._refresh_logs()

        def _on_audio_toggle(self, checked: bool) -> None:
            self.sess.real_audio = checked
            self.sess.log(f"Real audio mode = {checked}")
            self._refresh_logs()

        def _on_tick(self) -> None:
            self.sess.tick(33)
            self.canvas.update()

        def closeEvent(self, event) -> None:
            self.sess.close()
            super().closeEvent(event)

    app = QApplication(sys.argv)
    win = PreviewWindow(session)
    win.show()
    return app.exec()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pak", type=Path, default=PAK_PATH)
    parser.add_argument("--real-audio", action="store_true")
    parser.add_argument("--headless-smoke", action="store_true")
    args = parser.parse_args()

    session = InGameUISession(pak_path=args.pak, real_audio=args.real_audio)
    if args.headless_smoke:
        try:
            session.inject_test_event()
            session.tick(16)
            print(f"PREVIEW_SMOKE_OK events={len(session.vm.root.get('g_events', []))}")
            return 0
        finally:
            session.close()
    return run_gui(session)


if __name__ == "__main__":
    raise SystemExit(main())
