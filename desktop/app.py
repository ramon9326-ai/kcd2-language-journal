#!/usr/bin/env python3
"""KCD2 Language Journal Desktop (PySide6 / Qt 6) — standalone viewer & PAK audio player."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QIcon, QKeySequence, QPainter, QPen, QPixmap, QPolygon, QShortcut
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
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
WORKER_PATH = ROOT / "experiments" / "04-player-controls" / "audio_worker.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from journal_store import (  # noqa: E402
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
from conversation_grouping import build_conversation_groups  # noqa: E402
from profile_db import (  # noqa: E402
    JournalDatabase,
    get_default_data_dir,
    load_capture_settings,
    locate_kcd2_game_dir,
    save_capture_settings,
)
from steam_launch import (  # noqa: E402
    configure_steam_launch,
    get_wrapper_path,
    is_steam_launch_configured,
    is_steam_running,
    unconfigure_steam_launch,
)

TEXT_LANGS = [
    ("ru", "RU Русский", "Russian"),
    ("cs", "CS Čeština", "Czech"),
    ("en", "EN English", "English"),
    ("pl", "PL Polski", "Polish"),
    ("fr", "FR Français", "French"),
    ("de", "DE Deutsch", "German"),
    ("ja", "JA 日本語", "Japanese"),
    ("es", "ES Español", "Spanish"),
]
CODE_TO_XML = {c: x for c, _lbl, x in TEXT_LANGS}

DARK_QSS = """
QMainWindow, QWidget { background-color: #14110c; color: #f6ebd4; font-family: 'Segoe UI'; font-size: 14px; }
QTabWidget::pane { border: 1px solid #5c4b2d; background: #18140f; }
QTabBar::tab { background: #262018; color: #dcd0b8; padding: 8px 16px; border: 1px solid #52432b; margin-right: 2px; font-weight: 600; }
QTabBar::tab:selected { background: #5a431b; color: #fff8df; border-color: #f5d97e; font-weight: bold; }
QListWidget, QTextEdit, QLineEdit, QComboBox, QSpinBox {
    background-color: #1c1711; color: #fff6e0; border: 1px solid #635133; border-radius: 4px; padding: 5px;
}
QListWidget::item { padding: 7px; border-bottom: 1px solid #2e2618; }
QListWidget::item:selected { background-color: #54401c; color: #ffffff; font-weight: 600; }
QPushButton { background-color: #2e2618; color: #ffe699; border: 1px solid #856d3d; border-radius: 4px; padding: 6px 12px; font-weight: 600; }
QPushButton:hover { background-color: #453720; border-color: #f5d97e; }
QPushButton:checked { background-color: #6b5222; color: #ffffff; border-color: #ffe699; }
QPushButton:disabled { background-color: #1b1711; color: #6c6252; border-color: #3a3122; }
QSlider::groove:horizontal { height: 6px; background: #2b2419; border-radius: 3px; }
QSlider::handle:horizontal { background: #f5d97e; width: 14px; margin: -4px 0; border-radius: 7px; }
"""


class AudioController(QObject):
    """Thread-safe async/timeout manager for the headless audio_worker.py subprocess."""

    result_ready = Signal(str, dict)
    error_ready = Signal(str, str)

    def __init__(self, game_dir: Path | None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.game_dir = game_dir
        self.proc: subprocess.Popen | None = None
        self.last_status: dict = {"state": "empty", "position_seconds": 0.0, "duration_seconds": 0.0}
        self._lock = threading.Lock()
        self._queue: queue.Queue = queue.Queue()
        self._busy = False
        self._stop_flag = False
        self._bg_thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._bg_thread.start()

    def _start_unlocked(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        env = os.environ.copy()
        if self.game_dir is not None:
            env["KCD2_GAME_DIR"] = str(self.game_dir)
        kw: dict = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "env": env,
        }
        if os.name == "nt":
            kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        if getattr(sys, "frozen", False):
            cmd_args = [sys.executable, "--audio-worker"]
        else:
            cmd_args = [sys.executable, "-X", "utf8", str(WORKER_PATH)]
        self.proc = subprocess.Popen(cmd_args, **kw)

    def start(self) -> None:
        with self._lock:
            self._start_unlocked()

    def restart_with_game_dir(self, game_dir: Path | None) -> None:
        self.stop_worker()
        self.game_dir = game_dir
        self.start()

    @staticmethod
    def _readline_with_timeout(stdout_pipe, timeout_s: float) -> str:
        box: list[str] = []

        def _reader() -> None:
            try:
                box.append(stdout_pipe.readline())
            except Exception:
                box.append("")

        th = threading.Thread(target=_reader, daemon=True)
        th.start()
        th.join(timeout_s)
        if th.is_alive():
            raise TimeoutError(f"audio_worker timed out after {timeout_s:.1f}s")
        return box[0] if box else ""

    def _kill_proc_unlocked(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is not None:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.5)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
            for pipe in (proc.stdin, proc.stdout):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass

    def cmd(self, payload: dict, timeout_s: float = 10.0) -> dict:
        if threading.current_thread() is not self._bg_thread:
            self._queue.join()
        with self._lock:
            self._start_unlocked()
            assert self.proc is not None and self.proc.stdin is not None and self.proc.stdout is not None
            try:
                self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
                self.proc.stdin.flush()
                line = self._readline_with_timeout(self.proc.stdout, timeout_s)
            except TimeoutError:
                self._kill_proc_unlocked()
                raise
            except (OSError, ValueError) as exc:
                self._kill_proc_unlocked()
                raise RuntimeError(f"audio_worker communication failed: {exc}") from exc
            if not line:
                self._kill_proc_unlocked()
                raise RuntimeError("audio_worker exited unexpectedly")
            res = json.loads(line)
            if res.get("ok"):
                self.last_status = res
            elif res.get("error"):
                raise RuntimeError(str(res["error"]))
            return res

    def submit(
        self,
        commands: list[dict] | dict,
        tag: str = "",
        timeout_s: float = 10.0,
        replace_tag: bool = False,
        skip_if_busy: bool = False,
    ) -> bool:
        if skip_if_busy and (self._busy or not self._queue.empty()):
            return False
        cmd_list = [commands] if isinstance(commands, dict) else list(commands)
        if replace_tag and tag:
            drained: list = []
            while True:
                try:
                    item = self._queue.get_nowait()
                    if item is None or item[0] != tag:
                        drained.append(item)
                    self._queue.task_done()
                except queue.Empty:
                    break
            for item in drained:
                self._queue.put(item)
        self._queue.put((tag, cmd_list, timeout_s))
        return True

    def _worker_loop(self) -> None:
        while not self._stop_flag:
            try:
                item = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            if item is None:
                self._queue.task_done()
                break
            tag, cmd_list, timeout_s = item
            self._busy = True
            try:
                last_res: dict = {}
                for payload in cmd_list:
                    last_res = self.cmd(payload, timeout_s=timeout_s)
                if not self._stop_flag:
                    self.result_ready.emit(tag, last_res)
            except Exception as exc:
                if not self._stop_flag:
                    self.error_ready.emit(tag, str(exc))
            finally:
                self._busy = False
                self._queue.task_done()

    def stop_worker(self) -> None:
        with self._lock:
            if self.proc is not None and self.proc.poll() is None:
                try:
                    assert self.proc.stdin is not None and self.proc.stdout is not None
                    self.proc.stdin.write(json.dumps({"command": "quit"}) + "\n")
                    self.proc.stdin.flush()
                    self._readline_with_timeout(self.proc.stdout, 2.0)
                    self.proc.wait(timeout=2)
                except Exception:
                    pass
            self._kill_proc_unlocked()

    def shutdown(self) -> None:
        self._stop_flag = True
        self._queue.put(None)
        if self._bg_thread.is_alive():
            self._bg_thread.join(timeout=2.0)
        self.stop_worker()


class ABTimelineSlider(QWidget):
    """Interactive audio timeline with draggable A/B loop markers and zero overflow."""

    seek_started = Signal()
    seek_finished = Signal(float)
    ab_changed = Signal(float, float, bool)  # a_s, b_s, is_final

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(34)
        self.setMinimumWidth(220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self._value = 0
        self._maximum = 1000
        self._duration_s = 0.0
        self._ab_start_s = 0.0
        self._ab_end_s = 0.0
        self._ab_loop = False
        self._drag_mode: str | None = None  # 'a' | 'b' | 'seek' | None
        self._pad_x = 12

    def value(self) -> int:
        return self._value

    def setRange(self, _min: int, max_val: int) -> None:  # noqa: N802
        self._maximum = max(1, int(max_val))
        self.update()

    def setValue(self, val: int) -> None:  # noqa: N802
        self._value = max(0, min(self._maximum, int(val)))
        self.update()

    def set_state(self, duration_s: float, ab_start_s: float, ab_end_s: float, ab_loop: bool) -> None:
        self._duration_s = max(0.0, float(duration_s))
        self._ab_start_s = max(0.0, float(ab_start_s))
        self._ab_end_s = max(0.0, float(ab_end_s))
        self._ab_loop = bool(ab_loop)
        self.update()

    def _track_rect(self) -> QRect:
        w = max(20, self.width() - 2 * self._pad_x)
        cy = self.height() // 2 + 3
        return QRect(self._pad_x, cy - 3, w, 6)

    def _sec_to_x(self, sec: float) -> int:
        tr = self._track_rect()
        if self._duration_s <= 0:
            return tr.left()
        ratio = max(0.0, min(1.0, sec / self._duration_s))
        return int(round(tr.left() + ratio * tr.width()))

    def _x_to_ratio(self, x: int) -> float:
        tr = self._track_rect()
        if tr.width() <= 0:
            return 0.0
        return max(0.0, min(1.0, (x - tr.left()) / tr.width()))

    def _x_to_sec(self, x: int) -> float:
        return round(self._x_to_ratio(x) * self._duration_s, 2)

    def _hit_test_marker(self, x: int) -> str:
        if self._duration_s > 0:
            has_a = self._ab_start_s > 0.0 or self._ab_end_s > 0.0 or self._ab_loop
            has_b = self._ab_end_s > 0.0 or self._ab_loop
            ax = self._sec_to_x(self._ab_start_s)
            bx = self._sec_to_x(self._ab_end_s)
            da = abs(x - ax) if has_a else 999
            db = abs(x - bx) if has_b else 999
            if da <= 9 and da <= db:
                return "a"
            if db <= 9:
                return "b"
        return "seek"

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        x = int(event.position().x())
        mode = self._hit_test_marker(x)
        self._drag_mode = mode
        if mode == "seek":
            self.seek_started.emit()
            self.setValue(int(round(self._x_to_ratio(x) * self._maximum)))
        else:
            self._update_ab_drag(x, is_final=False)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        x = int(event.position().x())
        if self._drag_mode is None:
            hit = self._hit_test_marker(x)
            self.setCursor(Qt.CursorShape.SizeHorCursor if hit in ("a", "b") else Qt.CursorShape.PointingHandCursor)
            return
        if self._drag_mode == "seek":
            self.setValue(int(round(self._x_to_ratio(x) * self._maximum)))
        else:
            self._update_ab_drag(x, is_final=False)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or self._drag_mode is None:
            return
        x = int(event.position().x())
        mode = self._drag_mode
        self._drag_mode = None
        if mode == "seek":
            ratio = self._x_to_ratio(x)
            self.setValue(int(round(ratio * self._maximum)))
            self.seek_finished.emit(ratio)
        else:
            self._update_ab_drag(x, is_final=True)

    def _update_ab_drag(self, x: int, is_final: bool) -> None:
        if self._duration_s <= 0:
            return
        sec = self._x_to_sec(x)
        if self._drag_mode == "a":
            upper = (self._ab_end_s - 0.1) if self._ab_end_s > 0.1 else self._duration_s
            self._ab_start_s = max(0.0, min(upper, sec))
        elif self._drag_mode == "b":
            lower = min(self._duration_s, self._ab_start_s + 0.1)
            self._ab_end_s = max(lower, min(self._duration_s, sec))
        self.update()
        self.ab_changed.emit(self._ab_start_s, self._ab_end_s, is_final)

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        tr = self._track_rect()
        cy = tr.center().y()

        # Background track
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor("#2b2419")))
        p.drawRoundedRect(tr, 3, 3)

        # Played progress fill
        ratio = self._value / self._maximum if self._maximum > 0 else 0.0
        fill_w = max(0, int(round(ratio * tr.width())))
        if fill_w > 0:
            p.setBrush(QBrush(QColor("#8c6d32")))
            p.drawRoundedRect(QRect(tr.left(), tr.top(), fill_w, tr.height()), 3, 3)

        # A-B highlight & draggable markers
        if self._duration_s > 0 and (self._ab_start_s > 0.0 or self._ab_end_s > 0.0 or self._ab_loop):
            ax = self._sec_to_x(self._ab_start_s)
            bx = self._sec_to_x(self._ab_end_s) if self._ab_end_s > self._ab_start_s else ax
            if bx > ax:
                ab_color = QColor(245, 217, 126, 120 if self._ab_loop else 65)
                p.setBrush(QBrush(ab_color))
                p.drawRect(QRect(ax, tr.top() - 2, bx - ax, tr.height() + 4))

            # Marker A (teal/green)
            p.setPen(QPen(QColor("#4fd1a5"), 2))
            p.drawLine(ax, tr.top() - 8, ax, tr.bottom() + 6)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(QColor("#4fd1a5")))
            p.drawPolygon(QPolygon([QPoint(ax - 5, tr.top() - 12), QPoint(ax + 5, tr.top() - 12), QPoint(ax, tr.top() - 6)]))

            # Marker B (orange/amber)
            if self._ab_end_s > 0.0 or self._ab_loop:
                p.setPen(QPen(QColor("#f0a860"), 2))
                p.drawLine(bx, tr.top() - 8, bx, tr.bottom() + 6)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(QColor("#f0a860")))
                p.drawPolygon(QPolygon([QPoint(bx - 5, tr.top() - 12), QPoint(bx + 5, tr.top() - 12), QPoint(bx, tr.top() - 6)]))

        # Playhead knob (strictly clamped inside track bounds)
        kx = int(round(tr.left() + ratio * tr.width()))
        p.setPen(QPen(QColor("#14110c"), 1.5))
        p.setBrush(QBrush(QColor("#f5d97e")))
        p.drawEllipse(QPoint(kx, cy), 6, 6)


def get_kcd_app_icon() -> QIcon:
    """Resolve the sword-and-shield icon both in source mode and inside PyInstaller bundles."""
    candidates = [
        Path(__file__).resolve().parent / "assets" / "kcd2_journal_icon.png",
        Path(__file__).resolve().parent / "assets" / "kcd2_journal.ico",
        ROOT / "desktop" / "assets" / "kcd2_journal_icon.png",
        ROOT / "desktop" / "assets" / "kcd2_journal.ico",
    ]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        mp = Path(meipass)
        candidates = [
            mp / "desktop" / "assets" / "kcd2_journal_icon.png",
            mp / "desktop" / "assets" / "kcd2_journal.ico",
            mp / "assets" / "kcd2_journal_icon.png",
            mp / "assets" / "kcd2_journal.ico",
        ] + candidates
    for p in candidates:
        if p.is_file():
            ic = QIcon(str(p))
            if not ic.isNull():
                return ic
    return QIcon()


class CrossedSwordsWidget(QWidget):
    """Centered KCD-style crossed swords emblem with golden side filigree lines."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(44)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w = self.width()
        cy = self.height() / 2.0
        cx = w / 2.0

        # Side golden divider lines
        line_pen = QPen(QColor("#6e562b"), 1)
        p.setPen(line_pen)
        p.drawLine(18, int(cy), int(cx - 32), int(cy))
        p.drawLine(int(cx + 32), int(cy), w - 18, int(cy))

        def _draw_sword(angle_deg: float) -> None:
            p.save()
            p.translate(cx, cy)
            p.rotate(angle_deg)
            # Blade (steel + gold center ridge)
            p.setPen(QPen(QColor("#d8c8a8"), 1.2))
            p.setBrush(QBrush(QColor("#b9c2cc")))
            blade = QPolygon([
                QPoint(0, -18),
                QPoint(3, -12),
                QPoint(2, 6),
                QPoint(-2, 6),
                QPoint(-3, -12),
            ])
            p.drawPolygon(blade)
            p.setPen(QPen(QColor("#f5d97e"), 1))
            p.drawLine(0, -16, 0, 5)
            # Crossguard (gold)
            p.setPen(QPen(QColor("#f5d97e"), 1.2))
            p.setBrush(QBrush(QColor("#c8a458")))
            p.drawRoundedRect(-8, 5, 16, 3, 1.5, 1.5)
            # Grip & pommel
            p.setBrush(QBrush(QColor("#5a3e1f")))
            p.drawRect(-2, 8, 4, 7)
            p.setBrush(QBrush(QColor("#f5d97e")))
            p.drawEllipse(QPoint(0, 17), 3, 3)
            p.restore()

        _draw_sword(-42.0)
        _draw_sword(42.0)


class KcdModalDialog(QDialog):
    """KCD-styled modal dialog with golden border, header icon, and centered crossed swords."""

    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        message: str,
        buttons: list[tuple[str, str, bool]],
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setMinimumWidth(480)
        self.setMaximumWidth(600)
        self.chosen_id: str | None = None
        self._drag_pos: QPoint | None = None

        icon = get_kcd_app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        frame = QFrame()
        frame.setStyleSheet(
            "QFrame#kcdModalFrame { background-color: #17120c; border: 2px solid #c8a458; border-radius: 8px; }"
        )
        frame.setObjectName("kcdModalFrame")
        outer.addWidget(frame)

        lay = QVBoxLayout(frame)
        lay.setContentsMargins(0, 0, 0, 14)
        lay.setSpacing(10)

        # Header bar with sword-and-shield icon + golden title + close button
        hdr = QFrame()
        hdr.setStyleSheet(
            "QFrame { background-color: #261e13; border-top-left-radius: 6px; border-top-right-radius: 6px; "
            "border-bottom: 1px solid #7a6030; }"
        )
        hdr_lay = QHBoxLayout(hdr)
        hdr_lay.setContentsMargins(12, 8, 10, 8)
        hdr_lay.setSpacing(8)

        if not icon.isNull():
            ic_lbl = QLabel()
            ic_lbl.setPixmap(icon.pixmap(22, 22))
            ic_lbl.setStyleSheet("border: none; background: transparent;")
            hdr_lay.addWidget(ic_lbl)

        title_lbl = QLabel(title)
        title_lbl.setStyleSheet("color: #f5d97e; font-weight: bold; font-size: 15px; border: none; background: transparent;")
        hdr_lay.addWidget(title_lbl, 1)

        btn_x = QPushButton("✕")
        btn_x.setFixedSize(26, 26)
        btn_x.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn_x.setStyleSheet(
            "QPushButton { background: transparent; color: #c8b898; border: 1px solid transparent; border-radius: 4px; padding: 0; }"
            "QPushButton:hover { background-color: #4a1e1e; color: #ffffff; border-color: #a84848; }"
        )
        btn_x.clicked.connect(self.reject)
        hdr_lay.addWidget(btn_x)
        lay.addWidget(hdr)

        body_lbl = QLabel(message)
        body_lbl.setWordWrap(True)
        body_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body_lbl.setStyleSheet("color: #f6ebd4; font-size: 14px; padding: 8px 18px 2px 18px; border: none;")
        lay.addWidget(body_lbl)

        # Crossed swords emblem centered below text
        lay.addWidget(CrossedSwordsWidget())

        btn_row = QHBoxLayout()
        btn_row.setContentsMargins(18, 2, 18, 0)
        btn_row.setSpacing(10)
        btn_row.addStretch(1)
        for bid, blbl, is_primary in buttons:
            b = QPushButton(blbl)
            b.setMinimumWidth(120)
            if is_primary:
                b.setStyleSheet(
                    "QPushButton { background-color: #4f3b18; color: #fff4cc; border: 1px solid #e6c15c; padding: 6px 16px; font-weight: bold; }"
                    "QPushButton:hover { background-color: #6b5020; border-color: #ffe899; }"
                )
            else:
                b.setStyleSheet(
                    "QPushButton { background-color: #2a2216; color: #d8c8a8; border: 1px solid #6e5832; padding: 6px 16px; }"
                    "QPushButton:hover { background-color: #3a2f1e; border-color: #b59454; }"
                )
            b.clicked.connect(lambda _=False, _id=bid: self._choose(_id))
            btn_row.addWidget(b)
        btn_row.addStretch(1)
        lay.addLayout(btn_row)

    def _choose(self, bid: str) -> None:
        self.chosen_id = bid
        self.accept()

    def mousePressEvent(self, ev) -> None:
        if ev.button() == Qt.MouseButton.LeftButton and ev.position().y() <= 44:
            self._drag_pos = ev.globalPosition().toPoint() - self.frameGeometry().topLeft()
            ev.accept()
        else:
            super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:
        if self._drag_pos is not None and (ev.buttons() & Qt.MouseButton.LeftButton):
            self.move(ev.globalPosition().toPoint() - self._drag_pos)
            ev.accept()
        else:
            super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:
        self._drag_pos = None
        super().mouseReleaseEvent(ev)


class MainWindow(QMainWindow):
    def __init__(
        self,
        db_path: Path | None = None,
        game_dir: Path | None = None,
        migrate_legacy: bool = True,
    ) -> None:
        super().__init__()
        self.setWindowTitle("KCD2 Language Journal Desktop")
        self.resize(1380, 860)
        self.setStyleSheet(DARK_QSS)

        data_dir = get_default_data_dir()
        self.db = JournalDatabase(db_path or (data_dir / "journal.db"))
        if migrate_legacy and (HISTORY_PATH.is_file() or VOCAB_PATH.is_file()):
            self.db.migrate_legacy_storage(HISTORY_PATH, VOCAB_PATH)
        with self.db._connect() as _conn:
            _migrated_row = _conn.execute("SELECT value FROM schema_meta WHERE key='speaker_fix_v1_applied'").fetchone()
            if not _migrated_row:
                for _p in self.db.list_profiles(include_archived=True):
                    self.db.reclassify_events(_p["profile_id"])
                _conn.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES('speaker_fix_v1_applied', '1')")

        self.game_dir = locate_kcd2_game_dir(game_dir)
        self.audio = AudioController(self.game_dir, parent=self)
        self.audio.result_ready.connect(self._on_audio_result)
        self.audio.error_ready.connect(self._on_audio_error)
        self.records_jsonl = self.db.db_path.parent / "active_records.jsonl"
        self._ensure_supervisor_running()

        self.events: list[dict] = []
        self.filtered_events: list[dict] = []
        self.selected_event: dict | None = None
        self.selected_vocab_card: dict | None = None
        self._xml_cache: dict[str, dict[str, str]] = {}
        self.ab_start_s = 0.0
        self.ab_end_s = 0.0
        self.ab_loop = False
        self.loop_all = False
        self.seeking_drag = False
        self._last_played_code: str | None = None
        self._vocab_keys: set[tuple[str, str]] = set()

        self._build_ui()
        self._apply_list_typography(save=False)
        self.refresh_all()
        self._space_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self._space_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._space_shortcut.activated.connect(self._ui_toggle_pause)

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(200)
        self.poll_timer.timeout.connect(self._on_audio_tick)
        self.poll_timer.start()

        self.sync_timer = QTimer(self)
        self.sync_timer.setInterval(500)
        self.sync_timer.timeout.connect(self._on_db_sync_tick)
        self.sync_timer.start()

        self._steam_blink_on = False
        self._steam_blink_timer = QTimer(self)
        self._steam_blink_timer.setInterval(550)
        self._steam_blink_timer.timeout.connect(self._on_steam_blink_tick)
        self._refresh_steam_hook_ui()
        if self.db.db_path.resolve() == (get_default_data_dir() / "journal.db").resolve():
            QTimer.singleShot(450, self._prompt_steam_hook_on_startup)

    def _build_ui(self) -> None:
        central = QWidget()
        self.setCentralWidget(central)
        root_lay = QVBoxLayout(central)

        # Top header bar: active profile/playthrough + game status + Steam launch hook button
        top_bar = QHBoxLayout()
        self.lbl_ctx = QLabel()
        self.lbl_ctx.setStyleSheet("font-weight: bold; color: #ffe699; font-size: 15px;")
        self.lbl_game = QLabel()
        self.btn_steam_hook = QPushButton("● Steam: не прописан")
        self.btn_steam_hook.setFixedWidth(186)
        self.btn_steam_hook.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_steam_hook.clicked.connect(self._on_steam_hook_clicked)
        top_bar.addWidget(self.lbl_ctx)
        top_bar.addStretch(1)
        top_bar.addWidget(self.lbl_game)
        top_bar.addWidget(self.btn_steam_hook)
        root_lay.addLayout(top_bar)

        self.tabs = QTabWidget()

        t_cfg = load_capture_settings(self.db.db_path.parent)
        typo_corner = QWidget()
        typo_lay = QHBoxLayout(typo_corner)
        typo_lay.setContentsMargins(4, 2, 4, 4)
        typo_lay.setSpacing(6)

        self.global_search_edit = QLineEdit()
        self.global_search_edit.setPlaceholderText("Поиск...")
        self.global_search_edit.setClearButtonEnabled(True)
        self.global_search_edit.setFixedWidth(210)
        self.global_search_edit.textChanged.connect(self._on_global_search_changed)
        typo_lay.addWidget(self.global_search_edit)

        self.search_mode_combo = QComboBox()
        self.search_mode_combo.addItem("Все поля", "all")
        self.search_mode_combo.addItem("По имени", "speaker")
        self.search_mode_combo.addItem("По дате / часам", "datetime")
        self.search_mode_combo.currentIndexChanged.connect(self._apply_global_search)
        typo_lay.addWidget(self.search_mode_combo)

        self.list_size_combo = QComboBox()
        for lbl_s, sz in (("Список: H3 (14px)", 14), ("Список: H2 (16px)", 16), ("Список: H1 (18px)", 18)):
            self.list_size_combo.addItem(lbl_s, sz)
        ls_idx = self.list_size_combo.findData(t_cfg["list_font_size"])
        self.list_size_combo.setCurrentIndex(ls_idx if ls_idx >= 0 else 0)
        self.list_size_combo.currentIndexChanged.connect(self._apply_list_typography)
        typo_lay.addWidget(self.list_size_combo)
        self.tabs.setCornerWidget(typo_corner, Qt.Corner.TopRightCorner)
        root_lay.addWidget(self.tabs, 1)

        # Tab 1: Feed + 3 simultaneous language lanes
        self.tab_feed = QWidget()
        self.tabs.addTab(self.tab_feed, "I. Лента мира")
        feed_lay = QVBoxLayout(self.tab_feed)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Поиск по тексту, NPC, дате или ключу...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(self._on_tab_search_changed)
        filter_row.addWidget(self.search_edit, 1)
        feed_lay.addLayout(filter_row)

        role_row = QHBoxLayout()
        role_row.setSpacing(6)
        self._active_role_filter = "all"
        self._feed_group_key: str | None = None
        self._last_conv_groups: list[dict] = []
        self.role_filter_btns: dict[str, QPushButton] = {}
        for rcode, rlbl in (
            ("all", "Все"),
            ("npc", "NPC"),
            ("protagonist", "Герой"),
            ("ambient", "Фоновые"),
        ):
            rb = QPushButton(rlbl)
            rb.setCheckable(True)
            rb.setChecked(rcode == "all")
            rb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            rb.clicked.connect(lambda _=False, rc=rcode: self._set_role_filter(rc))
            self.role_filter_btns[rcode] = rb
            role_row.addWidget(rb)
        self.btn_feed_back = QPushButton("Назад к списку")
        self.btn_feed_back.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_feed_back.setVisible(False)
        self.btn_feed_back.setStyleSheet(
            "QPushButton { background: #3e1d1b; color: #ffe8bd; border: 1px solid #d46a4e; "
            "border-radius: 4px; padding: 5px 11px; font-weight: bold; } "
            "QPushButton:hover { background: #592925; border-color: #f59b71; } "
            "QPushButton:pressed { background: #2c1312; }"
        )
        hare_icon = self._build_hare_back_icon()
        self.btn_feed_back.setIcon(hare_icon)
        self.btn_feed_back.setIconSize(QSize(22, 22))
        self.btn_feed_back.clicked.connect(self._on_feed_back_clicked)
        role_row.addWidget(self.btn_feed_back)
        role_row.addStretch(1)
        feed_lay.addLayout(role_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        feed_lay.addWidget(splitter, 1)

        self.ev_list = QListWidget()
        self.ev_list.currentRowChanged.connect(self._on_event_selected)
        self.ev_list.itemClicked.connect(self._on_feed_item_clicked)
        splitter.addWidget(self.ev_list)

        right_w = QWidget()
        right_lay = QVBoxLayout(right_w)
        splitter.addWidget(right_w)
        splitter.setSizes([430, 880])

        self.lbl_ev_meta = QLabel("Выберите реплику слева")
        self.lbl_ev_meta.setStyleSheet("color: #f5d97e; font-weight: bold;")
        right_lay.addWidget(self.lbl_ev_meta)

        self.lane_widgets: list[dict] = []
        for idx, (title, def_lang) in enumerate([
            ("Основной текст", "ru"),
            ("Учебный ряд 1", "cs"),
            ("Учебный ряд 2", "en"),
        ]):
            hdr = QHBoxLayout()
            lbl = QLabel(title)
            lbl.setStyleSheet("color: #a8d8ff; font-weight: bold;")
            cmb = QComboBox()
            for code, lstr, _x in TEXT_LANGS:
                cmb.addItem(lstr, code)
            cmb.setCurrentIndex(next(i for i, t in enumerate(TEXT_LANGS) if t[0] == def_lang))
            cmb.currentIndexChanged.connect(self._render_selected_event)

            btn_play = QPushButton("▶ Слушать")
            btn_play.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_play.clicked.connect(lambda _=False, i=idx: self._play_lane(i))
            btn_save = QPushButton("☆ В словарь")
            btn_save.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_save.clicked.connect(lambda _=False, i=idx: self._save_lane_to_vocab(i))

            te = QTextEdit()
            te.setReadOnly(True)
            te.setMinimumHeight(95)

            hdr.addWidget(lbl)
            hdr.addWidget(cmb)
            hdr.addStretch(1)
            hdr.addLayout(self._make_field_style_bar(f"feed_{idx}", te))
            hdr.addWidget(btn_save)
            hdr.addWidget(btn_play)
            right_lay.addLayout(hdr)
            right_lay.addWidget(te)
            self.lane_widgets.append({
                "combo": cmb,
                "text": te,
                "play": btn_play,
                "save": btn_save,
                "save_base": "В словарь",
            })

        # Tab 2: Conversations
        self.tab_convs = QWidget()
        self.tabs.addTab(self.tab_convs, "II. Беседы")
        conv_lay = QHBoxLayout(self.tab_convs)
        conv_left_col = QVBoxLayout()
        conv_sec_row = QHBoxLayout()
        conv_sec_row.setSpacing(6)
        self._active_conv_section = "hero"
        self.conv_section_btns: dict[str, QPushButton] = {}
        for scode, slbl in (
            ("hero", "Диалоги с Генри"),
            ("quick", "Быстрые"),
            ("ambient", "Фоновые сценки"),
            ("npc", "Сценки NPC"),
        ):
            sb = QPushButton(slbl)
            sb.setCheckable(True)
            sb.setChecked(scode == "hero")
            sb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            sb.clicked.connect(lambda _=False, sc=scode: self._set_conv_section(sc))
            self.conv_section_btns[scode] = sb
            conv_sec_row.addWidget(sb)
        conv_left_col.addLayout(conv_sec_row)
        self.conv_list = QListWidget()
        self.conv_list.currentRowChanged.connect(self._on_conv_selected)
        conv_left_col.addWidget(self.conv_list, 1)
        conv_lay.addLayout(conv_left_col, 2)
        conv_right = QVBoxLayout()
        conv_hdr_row = QHBoxLayout()
        self._conv_newest_first = bool(load_capture_settings(self.db.db_path.parent).get("conv_newest_first", False))
        self.btn_conv_sort = QPushButton("↓ Новые сверху" if self._conv_newest_first else "↑ Старые сверху")
        self.btn_conv_sort.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_conv_sort.clicked.connect(self._toggle_conv_sort)
        conv_hdr_lbl = QLabel("Реплики беседы")
        conv_hdr_lbl.setStyleSheet("color: #f5d97e; font-weight: bold;")
        self._conv_follow_mode = str(load_capture_settings(self.db.db_path.parent).get("conv_follow_mode", "scroll_top_keep"))
        self.cmb_conv_follow = QComboBox()
        self.cmb_conv_follow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cmb_conv_follow.addItem("🎯 Автофокус на новом", "follow_new")
        self.cmb_conv_follow.addItem("🔒 Зафиксировать выбор", "lock_current")
        self.cmb_conv_follow.addItem("👁 Верх на новом, выбор на старом", "scroll_top_keep")
        fm_idx = self.cmb_conv_follow.findData(self._conv_follow_mode)
        if fm_idx >= 0:
            self.cmb_conv_follow.setCurrentIndex(fm_idx)
        self.cmb_conv_follow.currentIndexChanged.connect(self._on_conv_follow_changed)
        conv_hdr_row.addWidget(self.btn_conv_sort)
        conv_hdr_row.addSpacing(8)
        conv_hdr_row.addWidget(conv_hdr_lbl)
        conv_hdr_row.addWidget(self.cmb_conv_follow)
        conv_hdr_row.addStretch(1)
        self.btn_conv_merge = QPushButton("⇄ Объединить с пред.")
        self.btn_conv_merge.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_conv_merge.clicked.connect(self._merge_conv_with_prev)
        self.btn_conv_split = QPushButton("✂ Разделить здесь")
        self.btn_conv_split.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_conv_split.clicked.connect(self._split_conv_at_line)
        self.btn_conv_fix_spk = QPushButton("✎ Говорящий")
        self.btn_conv_fix_spk.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_conv_fix_spk.clicked.connect(self._fix_selected_line_speaker)
        conv_hdr_row.addWidget(self.btn_conv_merge)
        conv_hdr_row.addWidget(self.btn_conv_split)
        conv_hdr_row.addWidget(self.btn_conv_fix_spk)
        conv_right.addLayout(conv_hdr_row)
        self.conv_lines = QListWidget()
        self.conv_lines.currentRowChanged.connect(self._on_conv_line_selected)
        self.conv_lines.itemDoubleClicked.connect(lambda _it: self._play_code(self.conv_sides[0]["combo"].currentData()))
        conv_right.addWidget(self.conv_lines, 3)

        conv_split = QHBoxLayout()
        self.conv_sides: list[dict] = []
        for default_code in ("cs", "en"):
            side_box = QVBoxLayout()
            hdr = QHBoxLayout()
            cb = QComboBox()
            for code, label, _xml in TEXT_LANGS:
                cb.addItem(label, code)
            cb.setCurrentIndex(cb.findData(default_code))
            cb.currentIndexChanged.connect(self._render_conv_detail)
            btn_play = QPushButton("▶ Слушать")
            btn_play.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_play.clicked.connect(lambda _c=False, c=cb: self._play_code(c.currentData()))
            te = QTextEdit()
            te.setReadOnly(True)
            te.setMaximumHeight(130)
            btn_save = QPushButton("☆ В словарь")
            btn_save.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_save.clicked.connect(lambda _c=False, c=cb, t=te: self._save_code_to_vocab(c.currentData(), t))
            hdr.addWidget(cb, 1)
            hdr.addWidget(btn_play)
            hdr.addWidget(btn_save)
            side_box.addLayout(hdr)
            side_box.addWidget(te)
            conv_split.addLayout(side_box, 1)
            self.conv_sides.append({
                "combo": cb,
                "play": btn_play,
                "save": btn_save,
                "save_base": "В словарь",
                "text": te,
            })
        conv_right.addLayout(conv_split, 2)

        conv_foot = QHBoxLayout()
        self.btn_conv_open = QPushButton("↗ Открыть в I. Лента мира")
        self.btn_conv_open.clicked.connect(self._open_conv_line_in_feed)
        conv_foot.addWidget(self.btn_conv_open)
        conv_foot.addStretch(1)
        conv_foot.addLayout(self._make_field_style_bar("conv_0", self.conv_sides[0]["text"]))
        conv_foot.addSpacing(8)
        conv_foot.addLayout(self._make_field_style_bar("conv_1", self.conv_sides[1]["text"]))
        conv_right.addLayout(conv_foot)

        conv_lay.addLayout(conv_right, 2)

        # Tab 3: Vocabulary
        self.tab_vocab = QWidget()
        self.tabs.addTab(self.tab_vocab, "III. Словарь")
        voc_lay = QVBoxLayout(self.tab_vocab)
        voc_split_v = QSplitter(Qt.Orientation.Vertical)
        self.vocab_list = QListWidget()
        self.vocab_list.currentRowChanged.connect(self._on_vocab_selected)
        voc_split_v.addWidget(self.vocab_list)

        voc_bottom = QWidget()
        voc_bot_lay = QVBoxLayout(voc_bottom)
        voc_sides_row = QHBoxLayout()
        self.vocab_sides: list[dict] = []
        for side_idx, default_code in enumerate(("cs", "ru")):
            box = QVBoxLayout()
            te = QTextEdit()
            te.setReadOnly(True)
            te.setMaximumHeight(130)
            top_row = QHBoxLayout()
            side_hdr = QLabel("Язык A" if side_idx == 0 else "Язык B")
            side_hdr.setStyleSheet("font-weight: bold; color: #ffe699; font-size: 14px;")
            top_row.addWidget(side_hdr)
            top_row.addStretch(1)
            top_row.addLayout(self._make_field_style_bar(f"vocab_{side_idx}", te))
            box.addLayout(top_row)
            hdr = QHBoxLayout()
            cb = QComboBox()
            for code, label, _xml in TEXT_LANGS:
                cb.addItem(label, code)
            cb.setCurrentIndex(cb.findData(default_code))
            cb.currentIndexChanged.connect(self._render_vocab_detail)
            btn_play = QPushButton("▶ Слушать")
            btn_play.clicked.connect(lambda _c=False, c=cb: self._play_vocab_code(c.currentData()))
            hdr.addWidget(cb, 1)
            hdr.addWidget(btn_play)
            box.addLayout(hdr)
            box.addWidget(te)
            voc_sides_row.addLayout(box, 1)
            self.vocab_sides.append({"combo": cb, "play": btn_play, "text": te})
        voc_bot_lay.addLayout(voc_sides_row)
        voc_split_v.addWidget(voc_bottom)
        voc_split_v.setSizes([380, 220])
        voc_lay.addWidget(voc_split_v)

        # Tab 4: Profiles & .kcdlj Portability
        self.tab_profiles = QWidget()
        self.tabs.addTab(self.tab_profiles, "IV. Профили и перенос")
        prof_lay = QVBoxLayout(self.tab_profiles)
        self.prof_list = QListWidget()
        prof_lay.addWidget(self.prof_list)
        prof_btns = QHBoxLayout()
        for label, cb in [
            ("Выбрать профиль", self._ui_select_profile),
            ("Новый профиль", self._ui_new_profile),
            ("Новое прохождение", self._ui_new_playthrough),
            ("Очистить диалоги", self._ui_clear_dialogs),
            ("Удалить профиль", self._ui_delete_profile),
            ("Экспорт .kcdlj", self._ui_export_kcdlj),
            ("Импорт .kcdlj", self._ui_import_kcdlj),
        ]:
            b = QPushButton(label)
            b.clicked.connect(cb)
            prof_btns.addWidget(b)
        prof_lay.addLayout(prof_btns)

        # Tab 5: Languages, Game Path & Cache
        self.tab_settings = QWidget()
        self.tabs.addTab(self.tab_settings, "V. Языки и настройки")
        set_lay = QVBoxLayout(self.tab_settings)
        path_row = QHBoxLayout()
        self.lbl_game_path = QLabel()
        btn_browse = QPushButton("Выбрать папку KCD2...")
        btn_browse.clicked.connect(self._ui_browse_game)
        path_row.addWidget(self.lbl_game_path, 1)
        path_row.addWidget(btn_browse)
        set_lay.addLayout(path_row)

        cap_cfg = load_capture_settings(self.db.db_path.parent)
        self.chk_record_ambient = QCheckBox("Записывать фоновые реплики окружающих NPC (Ambient)")
        self.chk_record_ambient.setChecked(cap_cfg["record_ambient"])
        self.chk_dedup_ambient = QCheckBox("Фильтровать повторяющиеся фоновые звуки (не дублировать по ключу)")
        self.chk_dedup_ambient.setChecked(cap_cfg["dedup_ambient"])
        self.chk_record_ambient.toggled.connect(self._save_capture_ui)
        self.chk_dedup_ambient.toggled.connect(self._save_capture_ui)
        set_lay.addWidget(self.chk_record_ambient)
        set_lay.addWidget(self.chk_dedup_ambient)

        lbl_vp_hdr = QLabel("ОБНАРУЖЕННЫЕ ЯЗЫКОВЫЕ ПАКЕТЫ В LOCALIZATION/")
        lbl_vp_hdr.setStyleSheet("color: #f5d97e; font-weight: bold; font-size: 14px; margin-top: 6px;")
        set_lay.addWidget(lbl_vp_hdr)

        self.voice_scroll = QScrollArea()
        self.voice_scroll.setWidgetResizable(True)
        self.voice_scroll.setStyleSheet("QScrollArea { border: 1px solid #5c4b2d; background: #14110c; }")
        self.voice_cards_host = QWidget()
        self.voice_cards_lay = QVBoxLayout(self.voice_cards_host)
        self.voice_cards_lay.setSpacing(6)
        self.voice_cards_lay.setContentsMargins(6, 6, 6, 6)
        self.voice_scroll.setWidget(self.voice_cards_host)
        set_lay.addWidget(self.voice_scroll, 1)

        cache_row = QHBoxLayout()
        cache_row.addWidget(QLabel("Лимит ОЗУ-кэша аудио (МиБ):"))
        self.spin_cache = QSpinBox()
        self.spin_cache.setRange(0, 2048)
        self.spin_cache.setValue(128)
        btn_apply_cache = QPushButton("Применить лимит")
        btn_apply_cache.clicked.connect(self._ui_apply_cache_limit)
        btn_clear_cache = QPushButton("Очистить кэш приложения")
        btn_clear_cache.clicked.connect(self._ui_clear_app_cache)
        btn_rescan_voices = QPushButton("↻ Проверить папку")
        btn_rescan_voices.clicked.connect(self._refresh_voices)
        cache_row.addWidget(self.spin_cache)
        cache_row.addWidget(btn_apply_cache)
        cache_row.addWidget(btn_clear_cache)
        cache_row.addWidget(btn_rescan_voices)
        set_lay.addLayout(cache_row)

        for lst in (self.ev_list, self.conv_lines, self.vocab_list):
            lst.setWordWrap(True)
            lst.setTextElideMode(Qt.TextElideMode.ElideNone)
            lst.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            lst.setResizeMode(QListWidget.ResizeMode.Adjust)

        # Bottom Audio Player Bar (Timeline row ABOVE buttons row so buttons never overlap slider)
        player_box = QVBoxLayout()
        player_box.setSpacing(4)
        player_box.setContentsMargins(0, 4, 0, 0)

        timeline_row = QHBoxLayout()
        timeline_row.setSpacing(8)
        self.slider = ABTimelineSlider()
        self.slider.setRange(0, 1000)
        self.slider.seek_started.connect(lambda: setattr(self, "seeking_drag", True))
        self.slider.seek_finished.connect(self._ui_seek_ratio)
        self.slider.ab_changed.connect(self._ui_ab_dragged)
        self.lbl_pos = QLabel("0.0s / 0.0s")
        self.lbl_pos.setMinimumWidth(96)
        timeline_row.addWidget(self.slider, 1)
        timeline_row.addWidget(self.lbl_pos)
        player_box.addLayout(timeline_row)

        player_bar = QHBoxLayout()
        player_bar.setSpacing(6)
        self.btn_pause = QPushButton("⏸ Пауза")
        self.btn_pause.clicked.connect(self._ui_toggle_pause)
        self.btn_stop = QPushButton("■ Стоп")
        self.btn_stop.clicked.connect(self._ui_stop)
        self.btn_repeat = QPushButton("↻ Повтор: Выкл")
        self.btn_repeat.clicked.connect(self._ui_toggle_repeat)
        self.speed_combo = QComboBox()
        self.speed_combo.addItems(["0.75x", "1.0x", "1.25x"])
        self.speed_combo.setCurrentIndex(1)
        self.speed_combo.currentTextChanged.connect(self._ui_change_speed)
        self.btn_a = QPushButton("A: 0.0s")
        self.btn_a.clicked.connect(self._ui_mark_a)
        self.btn_b = QPushButton("B: 0.0s")
        self.btn_b.clicked.connect(self._ui_mark_b)
        self.btn_ab_loop = QPushButton("A–B: Выкл")
        self.btn_ab_loop.clicked.connect(self._ui_toggle_ab)

        for w in (self.btn_pause, self.btn_stop, self.btn_repeat, self.speed_combo, self.btn_a, self.btn_b, self.btn_ab_loop):
            if isinstance(w, QPushButton):
                w.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            player_bar.addWidget(w)
        player_bar.addStretch(1)
        player_box.addLayout(player_bar)
        root_lay.addLayout(player_box)

    def refresh_all(self) -> None:
        ctx = self.db.get_active_context()
        self.lbl_ctx.setText(f"Профиль: {ctx['profile_name']} · Прохождение: {ctx['playthrough_name']}")
        if self.game_dir is not None:
            self.lbl_game.setText(f"KCD2 найдена: {self.game_dir}")
            self.lbl_game.setStyleSheet("color: #a6e278;")
            self.lbl_game_path.setText(str(self.game_dir))
        else:
            self.lbl_game.setText("KCD2 не найдена (только просмотр текста)")
            self.lbl_game.setStyleSheet("color: #f0a860;")
            self.lbl_game_path.setText("Не выбрано")

        self.events = self.db.get_events(ctx["profile_id"], ctx["playthrough_id"])
        self._db_sync_sig = self.db.get_sync_signature()
        self._write_active_records_jsonl()
        self._refresh_conversations()
        self._apply_filter()
        self._refresh_vocab()
        self._refresh_profiles()
        self._refresh_voices()
        self._sync_game_lua()

    def _write_active_records_jsonl(self) -> None:
        lines = []
        for ev in self.events:
            row = {
                "sequence_in_log": ev["sequence_in_profile"],
                "sequence_in_profile": ev["sequence_in_profile"],
                "event_uid": ev["event_uid"],
                "profile_id": ev.get("profile_id", ""),
                "playthrough_id": ev.get("playthrough_id", ""),
                "voice_path": ev["voice_path"],
                "text_key": ev["text_key"],
                "translations": ev["translations"],
                "voice_candidates": {},
            }
            lines.append(json.dumps(row, ensure_ascii=False))
        tmp = self.records_jsonl.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        os.replace(tmp, self.records_jsonl)

    def _on_global_search_changed(self, text: str) -> None:
        if hasattr(self, "search_edit") and self.search_edit.text() != text:
            self.search_edit.blockSignals(True)
            self.search_edit.setText(text)
            self.search_edit.blockSignals(False)
        self._apply_global_search()

    def _on_tab_search_changed(self, text: str) -> None:
        if hasattr(self, "global_search_edit") and self.global_search_edit.text() != text:
            self.global_search_edit.blockSignals(True)
            self.global_search_edit.setText(text)
            self.global_search_edit.blockSignals(False)
        self._apply_global_search()

    def _apply_global_search(self) -> None:
        self._apply_filter()
        self._refresh_conversations()
        self._refresh_vocab()

    @staticmethod
    def _event_matches_search(ev: dict, q: str, mode: str) -> bool:
        if not q:
            return True
        if mode == "speaker":
            hay = " ".join(
                str(ev.get(k, "")) for k in ("speaker_ru", "speaker_en", "speaker_cs", "speaker_pl")
            ).lower()
            return q in hay
        if mode == "datetime":
            hay = f"{ev.get('world_datetime', '')} {ev.get('game_time', '')}".lower()
            return q in hay
        hay = " ".join([
            str(ev.get("speaker_ru", "")),
            str(ev.get("speaker_en", "")),
            str(ev.get("speaker_cs", "")),
            str(ev.get("speaker_pl", "")),
            str(ev.get("world_datetime", "")),
            str(ev.get("game_time", "")),
            str(ev.get("text_key", "")),
            *(v[0] if isinstance(v, list) and v else str(v) for v in (ev.get("translations") or {}).values()),
        ]).lower()
        return q in hay

    @staticmethod
    def _effective_role(ev: dict) -> str:
        vp = str(ev.get("voice_path") or "").lower()
        tk = str(ev.get("text_key") or "").lower()
        is_rozh = "_rozh_" in vp or "_rozh_" in tk or tk.startswith("rozh_")
        role = str(ev.get("role") or "npc").lower()
        if not is_rozh and role != "protagonist" and ("random_events" in vp or "hlasatel" in vp or "/crowd/" in vp or "/chatter/" in vp):
            return "ambient"
        if role in ("protagonist", "npc", "ambient"):
            return role
        return "npc"

    def _ensure_supervisor_running(self) -> None:
        """Auto-start journal_supervisor.py in the background if not already running (skipped under pytest)."""
        if "pytest" in sys.modules or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        sup_script = TOOLS_DIR / "journal_supervisor.py"
        if not sup_script.is_file():
            return
        pid_file = ROOT / "storage" / "supervisor.pid"
        if pid_file.is_file():
            try:
                pid = int(pid_file.read_text(encoding="utf-8").strip())
                if pid > 0 and os.name == "nt":
                    out = subprocess.run(
                        ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    ).stdout
                    if str(pid) in out and "python" in out.lower():
                        return
            except Exception:
                pass
        try:
            subprocess.Popen(
                [sys.executable, "-X", "utf8", str(sup_script)],
                cwd=str(ROOT),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except Exception:
            pass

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
            for gev in g.get("events") or []:
                if int(gev.get("sequence_in_profile") or 0) == seq:
                    npcs = [
                        p for p in g.get("participants", [])
                        if p and not p.startswith("Генри") and not p.startswith("Мир /")
                    ]
                    if npcs:
                        return self._short_speaker(npcs[0])
                    return str(g.get("scene_group") or "собеседник")
        return str(ev.get("scene_group") or "мир")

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
            btn = QPushButton("Беседа →")
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.setFixedHeight(24)
            btn.setStyleSheet("font-size: 11px; padding: 2px 8px; color: #f5d97e; border: 1px solid #7a6438; border-radius: 3px;")
            btn.clicked.connect(lambda _=False, target_ev=ev: self._open_feed_event_in_conv(target_ev))
            lay.addWidget(btn, 0, Qt.AlignmentFlag.AlignTop)
        return w

    def _apply_filter(self) -> None:
        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else self.search_edit.text()).strip().lower()
        mode = self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all"
        counts = {"all": 0, "npc": 0, "protagonist": 0, "ambient": 0}
        self.filtered_events = []
        role_f = getattr(self, "_active_role_filter", "all")
        for ev in self.events:
            eff_role = self._effective_role(ev)
            counts["all"] += 1
            counts[eff_role] = counts.get(eff_role, 0) + 1
            if role_f != "all" and eff_role != role_f:
                continue
            if not self._event_matches_search(ev, q, str(mode or "all")):
                continue
            self.filtered_events.append(ev)

        if hasattr(self, "role_filter_btns"):
            labels = {
                "all": "Все",
                "npc": "NPC",
                "protagonist": "Герой",
                "ambient": "Фоновые",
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

        self.ev_list.blockSignals(True)
        self.ev_list.clear()
        restore_row = 0

        if self._feed_group_key is None:
            import html as _html
            grouped: dict[str, list[dict]] = {}
            group_meta: dict[str, str] = {}
            if role_f == "all":
                ctx = self.db.get_active_context()
                overrides = self.db.list_group_overrides(ctx["profile_id"], ctx["playthrough_id"])
                conv_groups = build_conversation_groups(self.filtered_events, overrides=overrides)
                uid_to_group: dict[int, dict] = {}
                for cg in conv_groups:
                    for cev in cg.get("events") or []:
                        uid_to_group[int(cev.get("sequence_in_profile") or 0)] = cg
                for ev in reversed(self.filtered_events):
                    seq_k = int(ev.get("sequence_in_profile") or 0)
                    cg = uid_to_group.get(seq_k)
                    if cg:
                        gkey = f"grp:{cg['conversation_group_id']}"
                        group_meta[gkey] = str(cg.get("title") or "Беседа")
                    else:
                        eff = self._effective_role(ev)
                        if eff == "ambient":
                            gkey = f"amb:{self._ambient_npc_group_key(ev)}"
                            group_meta[gkey] = f"Фон · {self._ambient_npc_group_key(ev)}"
                        elif eff == "protagonist":
                            partner = self._partner_for_hero_event(ev)
                            gkey = f"hero:{partner}"
                            group_meta[gkey] = f"Генри ({partner})"
                        else:
                            spk = self._short_speaker(ev.get("speaker_ru", "")) or "NPC"
                            gkey = f"npc:{spk}"
                            group_meta[gkey] = spk
                    grouped.setdefault(gkey, []).append(ev)
            else:
                for ev in reversed(self.filtered_events):
                    if role_f == "npc":
                        gkey = self._short_speaker(ev.get("speaker_ru", "")) or "NPC"
                    elif role_f == "ambient":
                        gkey = self._ambient_npc_group_key(ev)
                    else:
                        gkey = self._partner_for_hero_event(ev)
                    grouped.setdefault(gkey, []).append(ev)

            for row_idx, (gkey, gevs) in enumerate(grouped.items()):
                disp_title = group_meta.get(gkey, gkey)
                esc_key = _html.escape(disp_title)
                if role_f == "npc":
                    html_txt = f"<span style='color:#6eb5ff; font-weight:bold;'>{esc_key}</span> <span style='color:#b8aa90;'>({len(gevs)} реплик)</span>"
                elif role_f == "ambient":
                    html_txt = f"<span style='color:#d8cbb4; font-weight:bold;'>{esc_key}</span> <span style='color:#b8aa90;'>({len(gevs)} реплик)</span>"
                elif role_f == "all":
                    col = "#f5d97e" if gkey.startswith("grp:") else ("#d8cbb4" if gkey.startswith("amb:") else "#6eb5ff")
                    html_txt = f"<span style='color:{col}; font-weight:bold;'>{esc_key}</span> <span style='color:#b8aa90;'>({len(gevs)} реплик)</span>"
                else:
                    html_txt = f"<span style='color:#6be07b; font-weight:bold;'>Генри</span> с <span style='color:#6eb5ff; font-weight:bold;'>{esc_key}</span> <span style='color:#b8aa90;'>({len(gevs)} реплик)</span>"
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, {"_group_key": gkey, "_events": gevs})
                rw = self._make_feed_row_widget(html_txt, False)
                item.setSizeHint(rw.sizeHint())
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
                for cg in build_conversation_groups(self.filtered_events, overrides=overrides):
                    for cev in cg.get("events") or []:
                        uid_to_gid[int(cev.get("sequence_in_profile") or 0)] = f"grp:{cg['conversation_group_id']}"
            for ev in reversed(self.filtered_events):
                if self._feed_group_key is not None:
                    if role_f == "npc":
                        ev_gkey = self._short_speaker(ev.get("speaker_ru", "")) or "NPC"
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
                                ev_gkey = f"npc:{self._short_speaker(ev.get('speaker_ru', '')) or 'NPC'}"
                    else:
                        ev_gkey = self._partner_for_hero_event(ev)
                    if ev_gkey != self._feed_group_key:
                        continue
                display_evs.append(ev)

            for row_idx, ev in enumerate(display_evs):
                ru_t = (ev.get("translations") or {}).get("Russian") or [""]
                preview = ru_t[0] if isinstance(ru_t, list) and ru_t else str(ru_t)
                spk = self._short_speaker(ev.get("speaker_ru", ""))
                vp = str(ev.get("voice_path") or "").lower()
                tk = str(ev.get("text_key") or "").lower()
                is_rozh = "_rozh_" in vp or "_rozh_" in tk or tk.startswith("rozh_")
                in_conv = ev.get("source_kind") == "conversation" or ev.get("role") == "protagonist" or is_rozh
                spk_col = "#6be07b" if ev.get("role") == "protagonist" else ("#6eb5ff" if ev.get("role") == "npc" else "#d8cbb4")
                html_txt = (
                    f"<span style='color:#b8aa90;'>#{ev['sequence_in_profile']} [{_html.escape(str(ev.get('world_datetime', '')))}]</span> "
                    f"<span style='color:{spk_col}; font-weight:bold;'>{_html.escape(spk)}</span><br/>"
                    f"{_html.escape(preview)}"
                )
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, ev)
                rw = self._make_feed_row_widget(html_txt, in_conv, ev=ev)
                item.setSizeHint(rw.sizeHint())
                self.ev_list.addItem(item)
                self.ev_list.setItemWidget(item, rw)
                ev_key = ev.get("event_uid") or ev.get("sequence_in_profile")
                if prev_key is not None and ev_key == prev_key:
                    restore_row = row_idx
        self.ev_list.blockSignals(False)

        if self.ev_list.count() > 0:
            self.ev_list.setCurrentRow(restore_row)
            self.ev_list.verticalScrollBar().setValue(prev_scroll)
        else:
            self.selected_event = None
            self.lbl_ev_meta.setText("Нет записей в этом профиле")
            for lw in self.lane_widgets:
                lw["text"].clear()
                lw["play"].setEnabled(False)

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
    def _style_vocab_button(btn: QPushButton, saved: bool, base_label: str) -> None:
        if saved:
            lbl = base_label.replace("В словарь", "В словаре")
            btn.setText(f"★ {lbl}")
            btn.setStyleSheet(
                "QPushButton { color: #ffd56b; background: #3a2d15; border: 1px solid #d4a64a; padding: 4px 10px; font-weight: bold; }"
                "QPushButton:hover { background: #47371a; border-color: #ffd56b; }"
            )
        else:
            btn.setText(f"☆ {base_label}")
            btn.setStyleSheet(
                "QPushButton { color: #ffffff; background: #262018; border: 1px solid #6b583d; padding: 4px 10px; }"
                "QPushButton:hover { border-color: #ffffff; background: #332b20; }"
            )

    def _update_vocab_buttons(self) -> None:
        ev = self.selected_event
        for lw in self.lane_widgets:
            code = lw["combo"].currentData()
            self._style_vocab_button(lw["save"], self._is_in_vocab(ev, code), lw["save_base"])
        for side in self.conv_sides:
            code = side["combo"].currentData()
            self._style_vocab_button(side["save"], self._is_in_vocab(ev, code), side["save_base"])

    def _render_selected_event(self) -> None:
        ev = self.selected_event
        if not ev:
            return
        self.lbl_ev_meta.setText(
            f"Запись #{ev['sequence_in_profile']} · {ev['world_datetime']} · {self._short_speaker(ev.get('speaker_ru', ''))} · ключ: {ev['text_key']}"
        )
        vstat = get_voice_pack_status(self.game_dir) if self.game_dir else {}
        is_choice_no_audio = (ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice") and not ev.get("voice_path")
        for lw in self.lane_widgets:
            code = lw["combo"].currentData()
            txt = self._get_event_text(ev, code) or "(перевод отсутствует)"
            lw["text"].setPlainText(txt)
            can_play = (not is_choice_no_audio) and bool(self.game_dir and code in VOICE_LANG_FOLDERS and vstat.get(code, {}).get("installed"))
            lw["play"].setEnabled(can_play)
            lw["play"].setText("▶ Слушать" if can_play else ("Выбор (без озвучки)" if is_choice_no_audio else "Нет озвучки"))
        self._update_vocab_buttons()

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
        ctx = self.db.get_active_context()
        self.lbl_pos.setText("⏳ Загрузка голоса...")
        self.btn_pause.setText("⏸ Пауза")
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
        return f"Неизвестный NPC #{tag} (сессия {sess_tag})"

    def _refresh_conversations(self) -> None:
        prev_conv_item = self.conv_list.currentItem()
        prev_conv_evs = prev_conv_item.data(Qt.ItemDataRole.UserRole) if prev_conv_item else None
        prev_conv_seq = prev_conv_evs[0].get("sequence_in_profile") if prev_conv_evs else None
        prev_conv_scroll = self.conv_list.verticalScrollBar().value()
        prev_conv_top = self.conv_list.visualItemRect(prev_conv_item).top() if prev_conv_item is not None else None

        prev_line_item = self.conv_lines.currentItem()
        prev_line_ev = prev_line_item.data(Qt.ItemDataRole.UserRole) if prev_line_item else None
        prev_line_seq = (prev_line_ev.get("event_uid") or prev_line_ev.get("sequence_in_profile")) if prev_line_ev else None
        prev_line_scroll = self.conv_lines.verticalScrollBar().value()
        prev_line_top = self.conv_lines.visualItemRect(prev_line_item).top() if prev_line_item is not None else None

        self.conv_list.blockSignals(True)
        self.conv_list.clear()
        self.conv_lines.clear()

        ctx = self.db.get_active_context()
        overrides = self.db.list_group_overrides(ctx["profile_id"], ctx["playthrough_id"])
        groups = build_conversation_groups(self.events, overrides=overrides)

        self._last_conv_groups = groups
        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
        mode = str((self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all") or "all")
        matching_groups = [
            g for g in groups
            if not q or any(self._event_matches_search(ev, q, mode) for ev in g["events"])
        ]

        def _group_sec(g: dict) -> str:
            gk = g.get("group_kind")
            if gk == "quick_interaction":
                return "quick"
            if gk == "ambient_scene":
                return "ambient"
            return "hero" if g.get("has_hero") else "npc"

        sec_counts = {"hero": 0, "quick": 0, "ambient": 0, "npc": 0}
        for g in matching_groups:
            sec_counts[_group_sec(g)] += 1
        if hasattr(self, "conv_section_btns"):
            sec_labels = {
                "hero": "Диалоги с Генри",
                "quick": "Быстрые",
                "ambient": "Фоновые сценки",
                "npc": "Сценки NPC",
            }
            for sc_key, btn in self.conv_section_btns.items():
                btn.setText(f"{sec_labels[sc_key]} ({sec_counts.get(sc_key, 0)})")

        sec = getattr(self, "_active_conv_section", "hero")
        fmode = getattr(self, "_conv_follow_mode", "scroll_top_keep")
        restore_conv_row = 0
        for g in reversed(matching_groups):
            if _group_sec(g) != sec:
                continue
            title = g.get("title") or f"Диалог ({g.get('scene_group', 'world')})"
            it = QListWidgetItem(f"{title} · {g['started_at']} ({len(g['events'])} реплик)")
            it.setData(Qt.ItemDataRole.UserRole, g["events"])
            it.setData(Qt.ItemDataRole.UserRole + 1, g.get("conversation_group_id", ""))
            self.conv_list.addItem(it)
            if fmode != "follow_new" and prev_conv_seq is not None and g["events"][0].get("sequence_in_profile") == prev_conv_seq:
                restore_conv_row = self.conv_list.count() - 1
        self.conv_list.blockSignals(False)

        if self.conv_list.count() > 0:
            if fmode == "follow_new":
                self._pending_conv_line_restore = ("__FOLLOW_NEW__", 0, None)
                self.conv_list.setCurrentRow(0)
                self.conv_list.scrollToItem(self.conv_list.item(0), QListWidget.ScrollHint.PositionAtTop)
            else:
                self._pending_conv_line_restore = (prev_line_seq, prev_line_scroll, prev_line_top)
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
        else:
            self.conv_lines.clear()

    def _merge_conv_with_prev(self) -> None:
        row = self.conv_list.currentRow()
        if row < 0 or row + 1 >= self.conv_list.count():
            return
        cur_gid = str(self.conv_list.item(row).data(Qt.ItemDataRole.UserRole + 1) or "")
        prev_gid = str(self.conv_list.item(row + 1).data(Qt.ItemDataRole.UserRole + 1) or "")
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
        self._refresh_conversations()

    def _toggle_conv_sort(self) -> None:
        self._conv_newest_first = not getattr(self, "_conv_newest_first", False)
        self.btn_conv_sort.setText("↓ Новые сверху" if self._conv_newest_first else "↑ Старые сверху")
        save_capture_settings({"conv_newest_first": self._conv_newest_first}, self.db.db_path.parent)
        row = self.conv_list.currentRow()
        if row >= 0:
            prev_line_item = self.conv_lines.currentItem()
            prev_line_ev = prev_line_item.data(Qt.ItemDataRole.UserRole) if prev_line_item else None
            prev_line_seq = (prev_line_ev.get("event_uid") or prev_line_ev.get("sequence_in_profile")) if prev_line_ev else None
            self._pending_conv_line_restore = (prev_line_seq, self.conv_lines.verticalScrollBar().value(), None)
            self._on_conv_selected(row)

    def _on_conv_selected(self, row: int) -> None:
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
        evs = self.conv_list.item(row).data(Qt.ItemDataRole.UserRole) or []
        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
        mode = str((self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all") or "all")
        indexed = list(enumerate(evs, start=1))
        if newest_first:
            indexed.reverse()
        restore_line_row = 0
        for idx, ev in indexed:
            if q and not self._event_matches_search(ev, q, mode):
                continue
            txt = self._get_event_text(ev, "ru") or self._get_event_text(ev, "en") or ""
            dt_part = f" [{ev['world_datetime']}]" if ev.get("world_datetime") else ""
            is_choice = ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice"
            if is_choice:
                it = QListWidgetItem(f"{idx}.{dt_part} ◉ Выбранный ответ · Генри: {txt}")
                it.setForeground(QBrush(QColor("#ffcf6e")))
            else:
                spk_short = self._short_speaker(ev.get("speaker_ru", ""))
                spk_part = f" {spk_short}:" if spk_short else ""
                it = QListWidgetItem(f"{idx}.{dt_part}{spk_part} {txt}")
            it.setData(Qt.ItemDataRole.UserRole, ev)
            self.conv_lines.addItem(it)
            if restore_info is not None and restore_info[0] != "__FOLLOW_NEW__":
                ev_key = ev.get("event_uid") or ev.get("sequence_in_profile")
                if restore_info[0] is not None and ev_key == restore_info[0]:
                    restore_line_row = self.conv_lines.count() - 1
        self.conv_lines.blockSignals(False)
        cnt = self.conv_lines.count()
        if cnt > 0:
            if restore_info is not None and restore_info[0] == "__FOLLOW_NEW__":
                target_row = 0 if newest_first else (cnt - 1)
                self.conv_lines.setCurrentRow(target_row)
                self.conv_lines.scrollToItem(
                    self.conv_lines.item(target_row),
                    QListWidget.ScrollHint.PositionAtTop if newest_first else QListWidget.ScrollHint.PositionAtBottom,
                )
            else:
                self.conv_lines.setCurrentRow(restore_line_row)
                if restore_info is not None:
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
        vstat = get_voice_pack_status(self.game_dir) if self.game_dir else {}
        is_choice_no_audio = (ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice") and not ev.get("voice_path")
        for side in self.conv_sides:
            code = side["combo"].currentData()
            txt = self._get_event_text(ev, code) or "(перевод отсутствует)"
            side["text"].setPlainText(txt)
            can_play = (not is_choice_no_audio) and bool(self.game_dir and code in VOICE_LANG_FOLDERS and vstat.get(code, {}).get("installed"))
            side["play"].setEnabled(can_play)
            side["play"].setText("▶ Слушать" if can_play else ("Выбор (без озвучки)" if is_choice_no_audio else "Нет озвучки"))
        self._update_vocab_buttons()

    def _open_feed_event_in_conv(self, target_ev: dict) -> None:
        target_seq = int(target_ev.get("sequence_in_profile") or 0)
        target_sec = "hero" if target_ev.get("role") == "protagonist" else None
        for g in getattr(self, "_last_conv_groups", []):
            for gev in g.get("events") or []:
                if int(gev.get("sequence_in_profile") or 0) == target_seq:
                    target_sec = "hero" if g.get("has_hero") else "npc"
                    break
        if target_sec:
            self._set_conv_section(target_sec)
        self.tabs.setCurrentWidget(self.tab_convs)
        for crow in range(self.conv_list.count()):
            cevs = self.conv_list.item(crow).data(Qt.ItemDataRole.UserRole) or []
            if any(int(e.get("sequence_in_profile") or 0) == target_seq for e in cevs):
                self.conv_list.setCurrentRow(crow)
                for lrow in range(self.conv_lines.count()):
                    lev = self.conv_lines.item(lrow).data(Qt.ItemDataRole.UserRole) or {}
                    if int(lev.get("sequence_in_profile") or 0) == target_seq:
                        self.conv_lines.setCurrentRow(lrow)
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

    def _refresh_vocab(self) -> None:
        self.vocab_list.clear()
        self._vocab_keys.clear()
        for side in self.vocab_sides:
            side["text"].clear()
        q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
        mode = str((self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all") or "all")
        ev_by_uid = {str(e.get("event_uid") or ""): e for e in self.events if e.get("event_uid")}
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
            self.vocab_list.addItem(it)
        if self.vocab_list.count() > 0:
            self.vocab_list.setCurrentRow(0)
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
        vstat = get_voice_pack_status(self.game_dir) if self.game_dir else {}
        for side in self.vocab_sides:
            code = side["combo"].currentData()
            txt = self._get_event_text(card, code) or "(перевод отсутствует)"
            side["text"].setPlainText(txt)
            can_play = bool(self.game_dir and int(card.get("sequence_in_profile") or 0) > 0 and code in VOICE_LANG_FOLDERS and vstat.get(code, {}).get("installed"))
            side["play"].setEnabled(can_play)
            side["play"].setText("▶ Слушать" if can_play else "Нет озвучки")

    def _play_vocab_code(self, code: str) -> None:
        card = self.selected_vocab_card
        if not card or not self.game_dir:
            return
        vlang = VOICE_LANG_FOLDERS.get(code)
        seq = int(card.get("sequence_in_profile") or 0)
        if not vlang or seq <= 0:
            return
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
        self.lbl_pos.setText("⏳ Загрузка голоса...")
        self.audio.submit([cmd_obj, {"command": "play"}], tag="play_clip", replace_tag=True)

    def _refresh_profiles(self) -> None:
        self.prof_list.clear()
        active_id = self.db.get_active_context()["profile_id"]
        for p in self.db.list_profiles():
            mark = "★ " if p["profile_id"] == active_id else ""
            it = QListWidgetItem(f"{mark}{p['name']} ({p['event_count']} реплик, {p['vocab_count']} карточек)")
            it.setData(Qt.ItemDataRole.UserRole, p["profile_id"])
            self.prof_list.addItem(it)

    def _refresh_voices(self) -> None:
        while self.voice_cards_lay.count():
            item = self.voice_cards_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not self.game_dir:
            lbl = QLabel("Папка игры KCD2 не найдена")
            lbl.setStyleSheet("color: #d8c8a8; padding: 12px;")
            self.voice_cards_lay.addWidget(lbl)
            self.voice_cards_lay.addStretch(1)
            return

        loc_dir = self.game_dir / "Localization"
        statuses = get_voice_pack_status(self.game_dir)
        active_voice = get_active_game_voice_lang(self.game_dir)

        for code, label_full, xml_lang in TEXT_LANGS:
            display_name = label_full.split(" ", 1)[1] if " " in label_full else label_full
            text_pak = (loc_dir / f"{xml_lang}_xml.pak").is_file()
            text_mark = "Текст: PAK ✓" if text_pak else "Текст: отсутствует"

            card = QFrame()
            card.setStyleSheet(
                "QFrame { background-color: #16120c; border: 1px solid #3d3120; border-radius: 5px; }"
            )
            card_lay = QHBoxLayout(card)
            card_lay.setContentsMargins(12, 8, 12, 8)
            card_lay.setSpacing(10)

            left_col = QVBoxLayout()
            left_col.setSpacing(2)
            lbl_title = QLabel(f"[{code.upper()}] {display_name} · {text_mark}")
            lbl_title.setStyleSheet("color: #f6ebd4; font-weight: 600; border: none; background: transparent;")
            left_col.addWidget(lbl_title)

            info = statuses.get(code)
            if info is None:
                lbl_sub = QLabel("Озвучка: Не предусмотрена в игре")
                lbl_sub.setStyleSheet("color: #9e9178; font-size: 13px; border: none; background: transparent;")
                left_col.addWidget(lbl_sub)
                card_lay.addLayout(left_col, 1)
            elif info.get("installed"):
                lbl_sub = QLabel(f"Озвучка: УСТАНОВЛЕНА ({info['pak_count']} PAK, {info['total_gib']} GiB)")
                lbl_sub.setStyleSheet("color: #82d173; font-size: 13px; border: none; background: transparent;")
                left_col.addWidget(lbl_sub)
                card_lay.addLayout(left_col, 1)

                if code == active_voice:
                    btn_prot = QPushButton("Основной (защищён)")
                    btn_prot.setEnabled(False)
                    btn_prot.setMinimumWidth(190)
                    btn_prot.setStyleSheet(
                        "QPushButton { background-color: #2b2112; color: #d8c08a; border: 1px solid #6b5530; }"
                    )
                    card_lay.addWidget(btn_prot)
                else:
                    btn_inst = QPushButton("✓ Установлена")
                    btn_inst.setEnabled(False)
                    btn_inst.setMinimumWidth(145)
                    btn_inst.setStyleSheet(
                        "QPushButton { background-color: #1d321c; color: #a8e49c; border: 1px solid #3f6d3b; }"
                    )
                    btn_del = QPushButton("✕")
                    btn_del.setFixedWidth(38)
                    btn_del.setToolTip(f"Удалить озвучку [{code.upper()}]")
                    btn_del.setStyleSheet(
                        "QPushButton { background-color: #3a1a1a; color: #f2b4b4; border: 1px solid #7a3838; }"
                        "QPushButton:hover { background-color: #552323; border-color: #d97373; }"
                    )
                    btn_del.clicked.connect(lambda _=False, c=code: self._ui_remove_voice_code(c))
                    card_lay.addWidget(btn_inst)
                    card_lay.addWidget(btn_del)
            else:
                lbl_sub = QLabel("Озвучка: Не установлена")
                lbl_sub.setStyleSheet("color: #b5a78c; font-size: 13px; border: none; background: transparent;")
                left_col.addWidget(lbl_sub)
                card_lay.addLayout(left_col, 1)

                btn_dl = QPushButton("Скачать в Steam")
                btn_dl.setMinimumWidth(190)
                btn_dl.clicked.connect(lambda _=False, c=code: self._ui_install_voice_code(c))
                card_lay.addWidget(btn_dl)

            self.voice_cards_lay.addWidget(card)

        self.voice_cards_lay.addStretch(1)

    def _sync_game_lua(self) -> None:
        try:
            if self.db.db_path.resolve() != (get_default_data_dir() / "journal.db").resolve():
                return
            from journal_supervisor import sync_game_lua_state
            sync_game_lua_state(self.db, self.game_dir)
        except Exception:
            pass

    def _refresh_steam_hook_ui(self) -> None:
        if not hasattr(self, "btn_steam_hook"):
            return
        if is_steam_launch_configured():
            self._steam_blink_timer.stop()
            self.btn_steam_hook.setText("✓ Steam: прописан")
            self.btn_steam_hook.setToolTip("Запуск KCD2 из Steam автоматически запускает KCD2 Language Journal")
            self.btn_steam_hook.setStyleSheet(
                "QPushButton { background-color: #1f4d28; color: #b8f2b8; border: 2px solid #5cb85c; padding: 4px 10px; font-weight: bold; }"
                "QPushButton:hover { background-color: #296635; border-color: #82e682; }"
            )
        else:
            self.btn_steam_hook.setText("● Steam: не прописан")
            self.btn_steam_hook.setToolTip("Нажмите, чтобы прописать автозапуск моста в параметры запуска KCD2 в Steam")
            self._apply_steam_blink_style()
            if not self._steam_blink_timer.isActive():
                self._steam_blink_timer.start()

    def _apply_steam_blink_style(self) -> None:
        if self._steam_blink_on:
            self.btn_steam_hook.setStyleSheet(
                "QPushButton { background-color: #8a2020; color: #ffffff; border: 2px solid #ff6b6b; padding: 4px 10px; font-weight: bold; }"
            )
        else:
            self.btn_steam_hook.setStyleSheet(
                "QPushButton { background-color: #4a1515; color: #ffd4d4; border: 2px solid #a83838; padding: 4px 10px; font-weight: bold; }"
            )

    def _on_steam_blink_tick(self) -> None:
        if is_steam_launch_configured():
            self._refresh_steam_hook_ui()
            return
        self._steam_blink_on = not self._steam_blink_on
        self._apply_steam_blink_style()

    def _prompt_steam_hook_on_startup(self) -> None:
        if self.game_dir is None or is_steam_launch_configured():
            self._refresh_steam_hook_ui()
            return
        self._on_steam_hook_clicked(from_startup=True)

    def _on_steam_hook_clicked(self, _checked: bool = False, from_startup: bool = False) -> None:
        if is_steam_launch_configured():
            wrapper = get_wrapper_path()
            dlg = KcdModalDialog(
                self,
                "Интеграция со Steam",
                f"Автозапуск KCD2 Language Journal уже прописан в Steam (AppID 1771300).\n\n"
                f"Параметры запуска:\n\"{wrapper}\" %command%",
                [("keep", "Оставить", True), ("remove", "Убрать из Steam", False)],
            )
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen_id == "remove":
                unconfigure_steam_launch(restart_steam=True)
                self._refresh_steam_hook_ui()
            return

        wrapper = get_wrapper_path()
        steam_note = (
            "\n\nВнимание: Steam сейчас запущен — он будет кратковременно перезапущен, чтобы применить настройки."
            if is_steam_running()
            else ""
        )
        prefix = (
            "Автозапуск помощника KCD2 Language Journal ещё не прописан в Steam.\n\n"
            if from_startup
            else ""
        )
        dlg = KcdModalDialog(
            self,
            "Прописать запуск в Steam",
            f"{prefix}В параметры запуска Kingdom Come: Deliverance 2 (Steam AppID 1771300) "
            f"будет прописана ссылка запуска:\n\n\"{wrapper}\" %command%\n\n"
            f"После этого вы сможете запускать игру обычной кнопкой «Играть» в Steam.{steam_note}\n\n"
            "Прописать сейчас?",
            [("yes", "Прописать", True), ("no", "Позже", False)],
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen_id == "yes":
            res = configure_steam_launch(ROOT, restart_steam=True)
            self._refresh_steam_hook_ui()
            if not res.get("ok"):
                KcdModalDialog(
                    self,
                    "Ошибка настройки Steam",
                    f"Не удалось настроить Steam: {res.get('reason')}",
                    [("ok", "Понятно", True)],
                ).exec()
            else:
                KcdModalDialog(
                    self,
                    "Готово",
                    "Параметры запуска в Steam обновлены! Теперь можно запускать KCD2 прямо из Steam.",
                    [("ok", "Отлично", True)],
                ).exec()

    def _ui_select_profile(self) -> None:
        it = self.prof_list.currentItem()
        if not it:
            return
        self.db.select_profile(it.data(Qt.ItemDataRole.UserRole))
        self._sync_game_lua()
        self.refresh_all()

    def _ui_new_profile(self) -> None:
        name, ok = QInputDialog.getText(self, "Новый профиль", "Название профиля:")
        if ok and name.strip():
            self.db.create_profile(name.strip(), select=True)
            self._sync_game_lua()
            self.refresh_all()

    def _ui_new_playthrough(self) -> None:
        name, ok = QInputDialog.getText(self, "Новое прохождение", "Название кампании/прохождения:")
        if ok and name.strip():
            pid = self.db.get_active_context()["profile_id"]
            self.db.create_playthrough(pid, name.strip(), select=True)
            self._sync_game_lua()
            self.refresh_all()

    def _ui_clear_dialogs(self) -> None:
        it = self.prof_list.currentItem()
        ctx = self.db.get_active_context()
        pid = it.data(Qt.ItemDataRole.UserRole) if it else ctx["profile_id"]
        profs = {p["profile_id"]: p for p in self.db.list_profiles()}
        prof = profs.get(pid)
        pname = prof["name"] if prof else ctx["profile_name"]
        cnt = int(prof.get("event_count", 0)) if prof else len(self.db.get_events(pid))
        ans = QMessageBox.question(
            self,
            "Очистить диалоги профиля",
            f"Удалить {cnt} реплик из «{pname}»?\nСловарь сохранится, перед очисткой будет создан бэкап .kcdlj.",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.db.clear_profile_dialogs(pid, confirm=True)
            self._sync_game_lua()
            self.refresh_all()

    def _ui_delete_profile(self) -> None:
        it = self.prof_list.currentItem()
        ctx = self.db.get_active_context()
        pid = it.data(Qt.ItemDataRole.UserRole) if it else ctx["profile_id"]
        profs = {p["profile_id"]: p for p in self.db.list_profiles()}
        if pid not in profs:
            return
        if pid == "default":
            QMessageBox.warning(self, "Удаление невозможно", "Нельзя удалить базовый профиль «Default».")
            return
        if len(profs) <= 1:
            QMessageBox.warning(self, "Удаление невозможно", "Нельзя удалить последний активный профиль.")
            return
        pname = profs[pid]["name"]
        ans = QMessageBox.question(
            self,
            "Удалить профиль",
            f"Удалить профиль «{pname}» со всеми его репликами и словарём?\nПеред удалением будет создан бэкап .kcdlj.",
        )
        if ans == QMessageBox.StandardButton.Yes:
            res = self.db.delete_profile(pid, confirm=True)
            if not res.get("ok"):
                QMessageBox.warning(self, "Ошибка удаления", str(res.get("reason")))
                return
            self._sync_game_lua()
            self.refresh_all()

    def _ui_export_kcdlj(self) -> None:
        ctx = self.db.get_active_context()
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт профиля .kcdlj", f"{ctx['profile_name']}.kcdlj", "KCD2 Journal (*.kcdlj)")
        if path:
            self.db.export_profile_kcdlj(ctx["profile_id"], Path(path))
            QMessageBox.information(self, "Экспорт завершён", f"Профиль сохранён в {path}")

    def _ui_import_kcdlj(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Импорт профиля .kcdlj", "", "KCD2 Journal (*.kcdlj)")
        if path:
            res = self.db.import_profile_kcdlj(Path(path), mode="new", game_dir=self.game_dir)
            self._sync_game_lua()
            if res.get("ok"):
                self.db.select_profile(res["profile_id"])
                self.refresh_all()
                QMessageBox.information(self, "Импорт завершён", f"Импортировано реплик: {res['imported_events']}, карточек: {res['imported_vocab']}")
            else:
                QMessageBox.warning(self, "Ошибка импорта", str(res.get("reason")))

    def _apply_list_typography(self, *_args, save: bool = True) -> None:
        sz = int(self.list_size_combo.currentData() or 14)
        list_qss = f"font-size: {sz}px; color: #f8eed8;"
        for lst in (self.ev_list, self.conv_lines, self.vocab_list):
            lst.setStyleSheet(list_qss)
        if save:
            save_capture_settings({"list_font_size": sz}, self.db.db_path.parent)

    def _make_field_style_bar(self, field_key: str, target_edit: QTextEdit) -> QHBoxLayout:
        cfg = (load_capture_settings(self.db.db_path.parent).get("field_styles") or {}).get(field_key, {})
        bar = QHBoxLayout()
        bar.setSpacing(3)

        cb_ff = QComboBox()
        cb_ff.setMaximumWidth(95)
        for ff in ("Segoe UI", "Georgia", "Palatino Linotype", "Verdana", "Consolas"):
            cb_ff.addItem(ff, ff)
        ff_i = cb_ff.findData(cfg.get("font", "Segoe UI"))
        cb_ff.setCurrentIndex(ff_i if ff_i >= 0 else 0)

        cb_sz = QComboBox()
        cb_sz.setMaximumWidth(64)
        for lbl_s, sz in (("H3·14", 14), ("H2·16", 16), ("H1·19", 19), ("XL·22", 22)):
            cb_sz.addItem(lbl_s, sz)
        sz_i = cb_sz.findData(int(cfg.get("size", 16)))
        cb_sz.setCurrentIndex(sz_i if sz_i >= 0 else 1)

        btn_b = QPushButton("Ж")
        btn_b.setCheckable(True)
        btn_b.setChecked(bool(cfg.get("bold", False)))
        btn_b.setFixedWidth(26)
        btn_b.setStyleSheet("font-weight: bold; padding: 3px;")

        btn_i = QPushButton("К")
        btn_i.setCheckable(True)
        btn_i.setChecked(bool(cfg.get("italic", False)))
        btn_i.setFixedWidth(26)
        btn_i.setStyleSheet("font-style: italic; padding: 3px;")

        cb_col = QComboBox()
        cb_col.setMaximumWidth(90)
        for cname, chex in (
            ("Кремовый", "#fff8e6"),
            ("Жёлтый", "#ffe66d"),
            ("Золотой", "#f5c84c"),
            ("Белый", "#ffffff"),
            ("Голубой", "#9ad8ff"),
            ("Мятный", "#9ef0c8"),
            ("Персик", "#ffc299"),
        ):
            cb_col.addItem(cname, chex)
        c_i = cb_col.findData(cfg.get("color", "#fff8e6"))
        cb_col.setCurrentIndex(c_i if c_i >= 0 else 0)

        def _apply(save_it: bool = True) -> None:
            ff_v = str(cb_ff.currentData() or "Segoe UI")
            sz_v = int(cb_sz.currentData() or 16)
            b_v = btn_b.isChecked()
            i_v = btn_i.isChecked()
            col_v = str(cb_col.currentData() or "#fff8e6")
            target_edit.setStyleSheet(
                f"font-family: '{ff_v}'; font-size: {sz_v}px; "
                f"font-weight: {'bold' if b_v else 'normal'}; "
                f"font-style: {'italic' if i_v else 'normal'}; "
                f"color: {col_v}; background-color: #19140e; border: 1px solid #7a6438; padding: 6px;"
            )
            if save_it:
                save_capture_settings(
                    {"field_styles": {field_key: {"font": ff_v, "size": sz_v, "bold": b_v, "italic": i_v, "color": col_v}}},
                    self.db.db_path.parent,
                )

        for w in (cb_ff, cb_sz, cb_col):
            w.currentIndexChanged.connect(lambda _ix: _apply(True))
        for b in (btn_b, btn_i):
            b.toggled.connect(lambda _ch: _apply(True))
        _apply(False)

        for w in (cb_ff, cb_sz, btn_b, btn_i, cb_col):
            bar.addWidget(w)
        return bar

    def _save_capture_ui(self) -> None:
        save_capture_settings(
            {
                "record_ambient": self.chk_record_ambient.isChecked(),
                "dedup_ambient": self.chk_dedup_ambient.isChecked(),
            },
            self.db.db_path.parent,
        )

    def _ui_browse_game(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку KingdomComeDeliverance2")
        if folder:
            loc = locate_kcd2_game_dir(Path(folder))
            if loc:
                self.game_dir = loc
                self.audio.restart_with_game_dir(loc)
                self.refresh_all()
            else:
                QMessageBox.warning(self, "Не найдено", "В выбранной папке отсутствует подкаталог Localization/.")

    def _ui_apply_cache_limit(self) -> None:
        self.audio.cmd({"command": "set_cache_limit", "max_mib": self.spin_cache.value()})

    def _ui_clear_app_cache(self) -> None:
        res = clear_app_audio_cache()
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.cmd({"command": "clear_cache"})
        QMessageBox.information(self, "Кэш очищен", f"Удалено временных файлов: {res['removed_files']}")

    def _ui_remove_voice_code(self, code: str) -> None:
        if not self.game_dir:
            return
        plan = remove_voice_pack(code, game_dir=self.game_dir, dry_run=True)
        if not plan.get("ok"):
            QMessageBox.warning(self, "Удаление недоступно", str(plan.get("reason")))
            return
        ans = QMessageBox.question(
            self,
            "Подтверждение физического удаления",
            f"Удалить озвучку [{code.upper()}] ({plan['file_count']} файлов, {plan['total_gib']} GiB)?\n{plan['warning']}",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.audio.stop_worker()
            res = remove_voice_pack(code, game_dir=self.game_dir, confirm=True)
            self.refresh_all()
            if not res.get("ok"):
                QMessageBox.warning(self, "Частичная или полная ошибка", str(res))

    def _ui_install_voice_code(self, code: str) -> None:
        depot = VOICE_DEPOT_IDS.get(code)
        if not depot:
            QMessageBox.information(self, "Недоступно", f"Для [{code.upper()}] нет отдельного Steam Depot озвучки.")
            return
        cmd = f"download_depot 1771300 {depot}"
        copy_text_to_windows_clipboard(cmd)
        try:
            os.startfile("steam://open/console")
        except OSError:
            pass
        QMessageBox.information(
            self,
            "Скачивание озвучки через Steam",
            f"Команда скопирована в буфер обмена:\n{cmd}\n\n"
            "Вставьте её в консоль Steam (steam://open/console), дождитесь загрузки "
            "и нажмите «↻ Проверить папку».",
        )

    def _ui_toggle_pause(self) -> None:
        st = self.audio.last_status.get("state")
        if st == "playing":
            self.audio.submit({"command": "pause"}, tag="control")
            self.audio.last_status["state"] = "paused"
            self.btn_pause.setText("▶ Продолжить")
        elif st == "paused":
            self.audio.submit({"command": "resume"}, tag="control")
            self.audio.last_status["state"] = "playing"
            self.btn_pause.setText("⏸ Пауза")
        elif st in ("ready", "ended") and self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit({"command": "play"}, tag="control")
            self.audio.last_status["state"] = "playing"
            self.btn_pause.setText("⏸ Пауза")
        elif self._last_played_code and self.selected_event:
            self._play_code(self._last_played_code)

    def _ui_stop(self) -> None:
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit({"command": "stop"}, tag="control")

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
        self.btn_repeat.setText("↻ Повтор: ВКЛ" if self.loop_all else "↻ Повтор: Выкл")
        if self.loop_all and self.ab_loop:
            self.ab_loop = False
            self.btn_ab_loop.setText("A–B: Выкл")
            self._sync_ab()
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            self.audio.submit({"command": "set_loop", "loop": self.loop_all}, tag="control")

    def _ui_toggle_ab(self) -> None:
        self.ab_loop = not self.ab_loop
        if self.ab_loop:
            if self.loop_all:
                self.loop_all = False
                self.btn_repeat.setText("↻ Повтор: Выкл")
                if self.audio.proc is not None and self.audio.proc.poll() is None:
                    self.audio.submit({"command": "set_loop", "loop": False}, tag="control")
            if self.ab_end_s <= self.ab_start_s:
                dur = float(self.audio.last_status.get("duration_seconds", 0.0))
                if dur > 0.2:
                    self.ab_end_s = round(dur, 2)
                    self.btn_b.setText(f"B: {self.ab_end_s:.1f}s")
        self.btn_ab_loop.setText("A–B: ВКЛ" if self.ab_loop else "A–B: Выкл")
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
        if self.audio.proc is None or self.audio.proc.poll() is not None:
            return
        self.audio.submit({"command": "status"}, tag="status", timeout_s=3.0, skip_if_busy=True)

    def _on_audio_result(self, tag: str, st: dict) -> None:
        if not isinstance(st, dict) or "position_seconds" not in st:
            return
        pos = float(st.get("position_seconds", 0.0))
        dur = float(st.get("duration_seconds", 0.0))
        self.lbl_pos.setText(f"{pos:.1f}s / {dur:.1f}s")
        self.btn_pause.setText("▶ Продолжить" if st.get("state") == "paused" else "⏸ Пауза")
        self.slider.set_state(dur, self.ab_start_s, self.ab_end_s, self.ab_loop)
        if not self.seeking_drag and dur > 0:
            self.slider.setValue(min(1000, int((pos / dur) * 1000)))

    def _on_audio_error(self, tag: str, err: str) -> None:
        if tag == "status":
            return
        self.lbl_pos.setText("0.0s / 0.0s")
        QMessageBox.warning(self, "Ошибка воспроизведения", err)

    def _on_db_sync_tick(self) -> None:
        try:
            sig = self.db.get_sync_signature()
            if sig != getattr(self, "_db_sync_sig", None):
                self.refresh_all()
        except Exception:
            pass

    def closeEvent(self, event) -> None:  # noqa: N802
        self.poll_timer.stop()
        self.sync_timer.stop()
        self.audio.shutdown()
        super().closeEvent(event)


def main() -> None:
    if "--audio-worker" in sys.argv[1:]:
        worker_dir = Path(getattr(sys, "_MEIPASS", ROOT)) / "experiments" / "04-player-controls"
        if not worker_dir.is_dir():
            worker_dir = WORKER_PATH.parent
        if str(worker_dir) not in sys.path:
            sys.path.insert(0, str(worker_dir))
        import audio_worker  # noqa: E402
        audio_worker.main()
        return
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("KCD2.LanguageJournal.Desktop")
        except Exception:
            pass
    app = QApplication(sys.argv)
    q_icon = get_kcd_app_icon()
    if not q_icon.isNull():
        app.setWindowIcon(q_icon)
    win = MainWindow()
    if not q_icon.isNull():
        win.setWindowIcon(q_icon)
    win.setWindowState((win.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
    win.show()
    win.raise_()
    win.activateWindow()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
