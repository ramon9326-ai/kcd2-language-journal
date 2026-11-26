#!/usr/bin/env python3
"""KCD2 Language Journal Desktop (PySide6 / Qt 6) — standalone viewer & PAK audio player."""
from __future__ import annotations

import faulthandler
import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

def _install_crash_logging(argv: list[str]) -> None:
    data_dir = os.environ.get("KCDLJ_DATA_DIR") or str(
        Path(os.environ["LOCALAPPDATA"]) / "KCD2LanguageJournal"
        if os.name == "nt" and os.environ.get("LOCALAPPDATA")
        else Path.home() / ".kcd2_language_journal"
    )
    for i, arg in enumerate(argv):
        if arg == "--data-dir" and i + 1 < len(argv):
            data_dir = argv[i + 1]
        elif arg.startswith("--data-dir="):
            data_dir = arg.partition("=")[2]
    log_path = Path(data_dir) / "crash.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    fault_log = log_path.open("a", encoding="utf-8")
    faulthandler.enable(file=fault_log)

    def log_exception(exc_type, value, tb) -> None:
        with log_path.open("a", encoding="utf-8") as log:
            print(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} PID={os.getpid()}", file=log)
            traceback.print_exception(exc_type, value, tb, file=log)

    default_hook = sys.excepthook

    def handle_exception(exc_type, value, tb) -> None:
        log_exception(exc_type, value, tb)
        default_hook(exc_type, value, tb)
        # Python exceptions from Qt callbacks bypass the main entry point.
        app_type = globals().get("QApplication")
        if app_type is not None and app_type.instance() is not None:
            app_type.exit(1)

    def handle_thread_exception(args) -> None:
        if args.exc_type is not SystemExit:
            log_exception(args.exc_type, args.exc_value, args.exc_traceback)
        threading.__excepthook__(args)

    sys.excepthook = handle_exception
    threading.excepthook = handle_thread_exception
    # faulthandler retains a file descriptor, so keep the file alive until Python exits.
    handle_exception.fault_log = fault_log


if __name__ == "__main__":
    _install_crash_logging(sys.argv[1:])

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QIcon, QKeySequence, QPainter, QPen, QPixmap, QPolygon, QShortcut
from PySide6.QtNetwork import QLocalServer, QLocalSocket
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
    QLayout,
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
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
TOOLS_DIR = ROOT / "tools"
WORKER_PATH = ROOT / "experiments" / "04-player-controls" / "audio_worker.py"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from journal_store import (  # noqa: E402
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
from conversation_grouping import (  # noqa: E402
    build_conversation_groups,
    character_id,
    collapse_consecutive_choices,
    conversation_character,
    localized_character_names,
)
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
    list_steam_profiles,
    unconfigure_steam_launch,
)
from install_diagnostics import scaleform_installed  # noqa: E402
try:
    from i18n import resolve_ui_locale, tr as ui_tr  # noqa: E402
except ImportError:
    from desktop.i18n import resolve_ui_locale, tr as ui_tr  # noqa: E402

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


class FlowLayout(QLayout):
    """Responsive layout that wraps child items onto new lines when horizontal space is tight."""

    def __init__(self, parent: QWidget | None = None, margin: int = 0, h_spacing: int = 6, v_spacing: int = 4) -> None:
        super().__init__(parent)
        self._items: list = []
        self._h_space = h_spacing
        self._v_space = v_spacing
        self.setContentsMargins(margin, margin, margin, margin)

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int):
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._items:
            w = item.widget()
            if w is not None and w.isHidden():
                continue
            hint = item.sizeHint()
            next_x = x + hint.width() + self._h_space
            if next_x - self._h_space > effective.right() + 1 and line_height > 0:
                x = effective.x()
                y = y + line_height + self._v_space
                next_x = x + hint.width() + self._h_space
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_height = max(line_height, hint.height())

        return y + line_height - rect.y() + m.bottom()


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
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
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
        if self._stop_flag or (skip_if_busy and (self._busy or not self._queue.empty())):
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
                    if self._stop_flag:
                        break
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
            self._bg_thread.join()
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


class ConvTreeWidget(QTreeWidget):
    """Two-level character -> timed-dialogues tree exposing QListWidget-compatible row helpers."""

    currentRowChanged = Signal(int)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setHeaderHidden(True)
        self._flat_items: list[QTreeWidgetItem] = []
        self._just_expanded_item: QTreeWidgetItem | None = None
        self.currentItemChanged.connect(self._emit_row_changed)
        self.itemClicked.connect(self._on_item_clicked)

    def _on_item_clicked(self, item: QTreeWidgetItem, _col: int = 0) -> None:
        if item is not None and item.childCount() > 0:
            if item.data(0, Qt.ItemDataRole.UserRole + 4) == "conv_hdr":
                self._just_expanded_item = None
                self.currentRowChanged.emit(self.currentRow())
                return
            if self._just_expanded_item is item:
                self._just_expanded_item = None
                return
            item.setExpanded(not item.isExpanded())
            if item.data(0, Qt.ItemDataRole.UserRole + 4) != "choice_summary":
                self.currentRowChanged.emit(self.currentRow())

    def clear(self) -> None:
        self._flat_items.clear()
        super().clear()

    def register_leaf(self, item: QTreeWidgetItem) -> int:
        idx = len(self._flat_items)
        self._flat_items.append(item)
        return idx

    def count(self) -> int:
        return len(self._flat_items)

    def item(self, row: int) -> QTreeWidgetItem | None:
        if 0 <= row < len(self._flat_items):
            return self._flat_items[row]
        return None

    def currentRow(self) -> int:  # noqa: N802
        cur = self.currentItem()
        if cur is None:
            return -1
        if cur in self._flat_items:
            return self._flat_items.index(cur)
        if cur.data(0, Qt.ItemDataRole.UserRole + 4) in ("choice_summary", "choice_slice"):
            p = cur.parent()
            while p is not None:
                if p in self._flat_items:
                    return self._flat_items.index(p)
                p = p.parent()
        if cur.childCount() > 0:
            ch0 = cur.child(0)
            if ch0 in self._flat_items:
                return self._flat_items.index(ch0)
        return -1

    def setCurrentRow(self, row: int) -> None:  # noqa: N802
        if 0 <= row < len(self._flat_items):
            it = self._flat_items[row]
            if it.parent() is not None:
                it.parent().setExpanded(True)
            self.setCurrentItem(it)

    def _emit_row_changed(self, current: QTreeWidgetItem | None, _prev=None) -> None:
        if current is not None and current.childCount() > 0 and not current.isExpanded():
            current.setExpanded(True)
            self._just_expanded_item = current
        else:
            self._just_expanded_item = None
        self.currentRowChanged.emit(self.currentRow())


class MainWindow(QMainWindow):
    def __init__(
        self,
        db_path: Path | None = None,
        game_dir: Path | None = None,
        migrate_legacy: bool = True,
        initial_mode: str = "desktop",
        start_hidden: bool = False,
        hotkey_mode: str = "home",
    ) -> None:
        super().__init__()
        self._start_hidden = bool(start_hidden)
        self._started_in_overlay = (initial_mode == "overlay")
        self.setWindowTitle("KCD2 Language Journal Desktop")
        self.resize(1460, 880)
        self._overlay_drag_offset: QPoint | None = None
        self._search_debounce_timer = QTimer(self)
        self._search_debounce_timer.setSingleShot(True)
        self._search_debounce_timer.setInterval(120)
        self._search_debounce_timer.timeout.connect(self._apply_global_search)
        self._search_index_cache: dict[tuple, dict[int, str]] = {}
        self.setStyleSheet(DARK_QSS)

        data_dir = get_default_data_dir()
        self.db = JournalDatabase(db_path or (data_dir / "journal.db"))
        legacy_dir = self.db.db_path.parent
        legacy_hist = legacy_dir / "journal_history.jsonl"
        legacy_vocab = legacy_dir / "vocabulary.json"
        if migrate_legacy and (legacy_hist.is_file() or legacy_vocab.is_file()):
            self.db.migrate_legacy_storage(legacy_hist, legacy_vocab)
        with self.db._connect() as _conn:
            _migrated_row = _conn.execute("SELECT value FROM schema_meta WHERE key='speaker_fix_v5_applied'").fetchone()
            if not _migrated_row:
                for _p in self.db.list_profiles(include_archived=True):
                    self.db.reclassify_events(_p["profile_id"])
                _conn.execute("INSERT OR REPLACE INTO schema_meta(key, value) VALUES('speaker_fix_v5_applied', '1')")

        self.game_dir = locate_kcd2_game_dir(game_dir)
        self._hud_relaunch_args: list[str] | None = None
        self._managed_by_main = False
        self._effective_ui_mode()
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
        self._style_bar_widgets: list[dict] = []
        self._ui_loc = resolve_ui_locale(load_capture_settings(self.db.db_path.parent).get("ui_locale"), self.game_dir)

        self._build_ui()
        self._apply_list_typography(save=False)

        try:
            from overlay_controller import OverlayController  # noqa: E402
        except ImportError:
            from desktop.overlay_controller import OverlayController  # noqa: E402
        self.overlay = OverlayController(
            self,
            game_dir=self.game_dir,
            initial_mode=initial_mode,
            hotkey_mode=hotkey_mode,
        )
        self.overlay.mode_changed.connect(self._sync_overlay_buttons)
        self.overlay.layout_changed.connect(self._sync_overlay_buttons)
        self._sync_overlay_buttons()

        self.refresh_all()
        self._space_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Space), self)
        self._space_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._space_shortcut.activated.connect(self._ui_toggle_pause)
        self._esc_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._esc_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        self._esc_shortcut.activated.connect(self.overlay.handle_escape)

        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(200)
        self.poll_timer.timeout.connect(self._on_audio_tick)
        self.poll_timer.start()

        self.sync_timer = QTimer(self)
        self.sync_timer.setInterval(150)
        self.sync_timer.timeout.connect(self._on_db_sync_tick)
        self.sync_timer.start()

        self._steam_blink_on = False
        self._steam_blink_timer = QTimer(self)
        self._steam_blink_timer.setInterval(550)
        self._steam_blink_timer.timeout.connect(self._on_steam_blink_tick)
        self._apply_ui_locale()
        if (
            not self._start_hidden
            and not self._started_in_overlay
            and self.db.db_path.resolve() == (get_default_data_dir() / "journal.db").resolve()
        ):
            QTimer.singleShot(450, self, self._prompt_steam_hook_on_startup)
        if not os.environ.get("PYTEST_CURRENT_TEST") and self.game_dir is not None:
            if self.chk_audio_preload.isChecked():
                QTimer.singleShot(250, self, self._trigger_audio_warmup)
            elif self.chk_audio_pak_cache.isChecked():
                QTimer.singleShot(250, self, self._sync_audio_pak_cache_setting)

    def _build_ui(self) -> None:
        central = QWidget()
        central.setMinimumWidth(0)
        self.setCentralWidget(central)
        root_lay = QVBoxLayout(central)

        # Top header bar: active profile/playthrough + game status + Steam launch hook button
        top_bar = QHBoxLayout()
        self.lbl_ctx = QLabel()
        self.lbl_ctx.setStyleSheet("font-weight: bold; color: #ffe699; font-size: 15px;")
        self.lbl_ctx.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_ctx.setMinimumWidth(0)
        self.lbl_game = QLabel()
        self.lbl_game.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_game.setMinimumWidth(0)
        self.btn_steam_hook = QPushButton("● Steam: не прописан")
        self.btn_steam_hook.setMinimumWidth(186)
        self.btn_steam_hook.setMinimumHeight(36)
        self.btn_steam_hook.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_steam_hook.clicked.connect(self._on_steam_hook_clicked)
        self.btn_supervisor = QPushButton("● Супервизор")
        self.btn_supervisor.setMinimumWidth(152)
        self.btn_supervisor.setMinimumHeight(36)
        self.btn_supervisor.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_supervisor.clicked.connect(self._on_supervisor_btn_clicked)
        self.btn_hud = QPushButton("🟢 HUD")
        self.btn_hud.setMinimumWidth(96)
        self.btn_hud.setMinimumHeight(36)
        self.btn_hud.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_hud.setToolTip("Перезагрузить интерфейс HUD без перезапуска игры.")
        self.btn_hud.setStyleSheet(
            "QPushButton { background-color: #1f4d28; color: #b8f2b8; border: 2px solid #5cb85c; padding: 2px 10px; font-weight: bold; }"
            "QPushButton:hover { background-color: #296635; border-color: #82e682; }"
        )
        self.btn_hud.clicked.connect(self._on_hud_btn_clicked, Qt.ConnectionType.QueuedConnection)
        self.btn_overlay_mode = QPushButton("Оверлей")
        self.btn_overlay_mode.setMinimumWidth(96)
        self.btn_overlay_mode.setMinimumHeight(36)
        self.btn_overlay_mode.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_overlay_mode.setToolTip("Переключить режим: Обычное окно ↔ Оверлей поверх KCD2")
        self.btn_overlay_mode.clicked.connect(self._on_overlay_mode_clicked)
        self.btn_overlay_layout = QPushButton("Компакт")
        self.btn_overlay_layout.setMinimumWidth(88)
        self.btn_overlay_layout.setMinimumHeight(36)
        self.btn_overlay_layout.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_overlay_layout.setToolTip("Размер оверлея: Компакт ↔ Полный")
        self.btn_overlay_layout.clicked.connect(self._on_overlay_layout_clicked)
        top_bar.addWidget(self.lbl_ctx, 1)
        top_bar.addWidget(self.lbl_game, 1)
        top_bar.addWidget(self.btn_overlay_mode)
        top_bar.addWidget(self.btn_overlay_layout)
        top_bar.addWidget(self.btn_supervisor)
        top_bar.addWidget(self.btn_hud)
        top_bar.addWidget(self.btn_steam_hook)
        root_lay.addLayout(top_bar)

        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setMinimumWidth(0)
        self.tabs.currentChanged.connect(lambda _i: self._update_search_matches_badge())

        t_cfg = load_capture_settings(self.db.db_path.parent)
        typo_corner = QWidget()
        typo_lay = QHBoxLayout(typo_corner)
        typo_lay.setContentsMargins(4, 2, 4, 4)
        typo_lay.setSpacing(6)

        self.global_search_edit = QLineEdit()
        self.global_search_edit.setPlaceholderText("Поиск...")
        self.global_search_edit.setClearButtonEnabled(True)
        self.global_search_edit.setFixedWidth(185)
        self.global_search_edit.textChanged.connect(self._on_global_search_changed)
        self.global_search_edit.returnPressed.connect(self._search_next_match)
        typo_lay.addWidget(self.global_search_edit)

        self.btn_search_matches = QPushButton("≡ 0")
        self.btn_search_matches.setMinimumWidth(62)
        self.btn_search_matches.setMaximumWidth(84)
        self.btn_search_matches.setStyleSheet("QPushButton { padding: 4px 6px; }")
        self.btn_search_matches.setEnabled(False)
        self.btn_search_matches.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_search_matches.setToolTip("Показать список всех найденных вхождений на вкладке")
        self.btn_search_matches.clicked.connect(self._show_search_matches_popup)
        typo_lay.addWidget(self.btn_search_matches)

        self.chk_search_filter = QCheckBox("Фильтр")
        self.chk_search_filter.setChecked(False)
        self.chk_search_filter.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.chk_search_filter.setToolTip("Вкл: скрывать несовпадающие строки. Выкл: переход и подсветка без скрытия")
        self.chk_search_filter.toggled.connect(lambda _c: self._apply_global_search())
        typo_lay.addWidget(self.chk_search_filter)

        self.search_mode_combo = QComboBox()
        self.search_mode_combo.setMaximumWidth(120)
        self.search_mode_combo.addItem("Все поля", "all")
        self.search_mode_combo.addItem("По имени", "speaker")
        self.search_mode_combo.addItem("По дате / часам", "datetime")
        self.search_mode_combo.currentIndexChanged.connect(self._apply_global_search)
        typo_lay.addWidget(self.search_mode_combo)

        self.list_size_combo = QComboBox()
        self.list_size_combo.setMaximumWidth(135)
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

        role_row = FlowLayout(h_spacing=6, v_spacing=4)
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
        feed_lay.addLayout(role_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        feed_lay.addWidget(splitter, 1)

        self.ev_list = QListWidget()
        self.ev_list.setMinimumWidth(0)
        self.ev_list.currentRowChanged.connect(self._on_event_selected)
        self.ev_list.itemClicked.connect(self._on_feed_item_clicked)
        self.ev_list.itemDoubleClicked.connect(self._on_feed_item_double_clicked)
        splitter.addWidget(self.ev_list)

        right_w = QWidget()
        right_w.setMinimumWidth(0)
        right_lay = QVBoxLayout(right_w)
        splitter.addWidget(right_w)
        splitter.setSizes([430, 690])

        self.lbl_ev_meta = QLabel("Выберите реплику слева")
        self.lbl_ev_meta.setMinimumWidth(0)
        self.lbl_ev_meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_ev_meta.setStyleSheet("color: #f5d97e; font-weight: bold;")
        right_lay.addWidget(self.lbl_ev_meta)

        self.lane_widgets: list[dict] = []
        for idx, (title, def_lang) in enumerate([
            ("Основной текст", "ru"),
            ("Учебный ряд 1", "cs"),
            ("Учебный ряд 2", "en"),
        ]):
            hdr = FlowLayout(h_spacing=6, v_spacing=4)
            lbl = QLabel(title)
            lbl.setStyleSheet("color: #a8d8ff; font-weight: bold;")
            cmb = QComboBox()
            cmb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cmb.setMinimumContentsLength(8)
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
            te.setMinimumHeight(64)

            hdr.addWidget(lbl)
            hdr.addWidget(cmb)
            hdr.addWidget(self._make_field_style_bar(f"feed_{idx}", te))
            hdr.addWidget(btn_save)
            hdr.addWidget(btn_play)
            right_lay.addLayout(hdr)
            right_lay.addWidget(te)
            self.lane_widgets.append({
                "lbl_hdr": lbl,
                "combo": cmb,
                "text": te,
                "play": btn_play,
                "btn_save": btn_save,
                "save": btn_save,
                "save_base": "В словарь",
            })

        # Tab 2: Conversations
        self.tab_convs = QWidget()
        self.tabs.addTab(self.tab_convs, "II. Беседы")
        conv_lay = QHBoxLayout(self.tab_convs)
        conv_splitter = QSplitter(Qt.Orientation.Horizontal)
        conv_lay.addWidget(conv_splitter)

        conv_left_w = QWidget()
        conv_left_w.setMinimumWidth(0)
        conv_left_col = QVBoxLayout(conv_left_w)
        conv_left_col.setContentsMargins(0, 0, 0, 0)
        conv_sec_row = FlowLayout(h_spacing=6, v_spacing=4)
        self._active_conv_section = "hero"
        self.conv_section_btns: dict[str, QPushButton] = {}
        for scode, slbl in (
            ("hero", "Диалоги с Генри"),
            ("hero_self", "Мысли Генри"),
            ("quick", "Быстрые"),
            ("ambient", "Фоновые сценки"),
            ("npc", "Сценки NPC"),
        ):
            sb = QPushButton(slbl)
            sb.setCheckable(True)
            sb.setChecked(scode == "hero")
            sb.setMinimumWidth(0)
            sb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            sb.clicked.connect(lambda _=False, sc=scode: self._set_conv_section(sc))
            self.conv_section_btns[scode] = sb
            conv_sec_row.addWidget(sb)
        conv_left_col.addLayout(conv_sec_row)
        self.conv_list = ConvTreeWidget()
        self.conv_list.setMinimumWidth(0)
        self.conv_list.currentRowChanged.connect(self._on_conv_selected)
        self.conv_list.itemClicked.connect(self._on_conv_tree_item_clicked)
        conv_left_col.addWidget(self.conv_list, 1)
        conv_splitter.addWidget(conv_left_w)

        conv_right_w = QWidget()
        conv_right_w.setMinimumWidth(0)
        conv_right = QVBoxLayout(conv_right_w)
        conv_right.setContentsMargins(0, 0, 0, 0)
        conv_hdr_row1 = FlowLayout(h_spacing=6, v_spacing=4)
        self._conv_newest_first = bool(load_capture_settings(self.db.db_path.parent).get("conv_newest_first", False))
        self.btn_conv_sort = QPushButton("↓ Новые сверху" if self._conv_newest_first else "↑ Старые сверху")
        self.btn_conv_sort.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_conv_sort.clicked.connect(self._toggle_conv_sort)
        self.lbl_conv_hdr = QLabel("Реплики беседы")
        self.lbl_conv_hdr.setStyleSheet("color: #f5d97e; font-weight: bold;")
        self._conv_follow_mode = str(load_capture_settings(self.db.db_path.parent).get("conv_follow_mode", "scroll_top_keep"))
        self.cmb_conv_follow = QComboBox()
        self.cmb_conv_follow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cmb_conv_follow.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.cmb_conv_follow.setMinimumWidth(235)
        self.cmb_conv_follow.setMaximumWidth(340)
        self.cmb_conv_follow.addItem("🎯 Автофокус на новом", "follow_new")
        self.cmb_conv_follow.addItem("🔒 Зафиксировать выбор", "lock_current")
        self.cmb_conv_follow.addItem("👁 Верх на новом, выбор на старом", "scroll_top_keep")
        fm_idx = self.cmb_conv_follow.findData(self._conv_follow_mode)
        if fm_idx >= 0:
            self.cmb_conv_follow.setCurrentIndex(fm_idx)
        self.cmb_conv_follow.currentIndexChanged.connect(self._on_conv_follow_changed)
        self.btn_conv_editor = QPushButton("✎ Редактор")
        self.btn_conv_editor.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_conv_editor.setToolTip("Инструменты редактирования беседы и говорящего")
        self.btn_conv_editor.clicked.connect(self._show_conv_editor_popup)
        conv_hdr_row1.addWidget(self.btn_conv_sort)
        conv_hdr_row1.addWidget(self.lbl_conv_hdr)
        conv_hdr_row1.addWidget(self.cmb_conv_follow)
        conv_hdr_row1.addWidget(self.btn_conv_editor)
        conv_right.addLayout(conv_hdr_row1)

        self.conv_version_bar = QWidget()
        self.conv_version_bar.setMinimumWidth(0)
        self.conv_version_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.conv_version_lay = QHBoxLayout(self.conv_version_bar)
        self.conv_version_lay.setContentsMargins(0, 0, 0, 0)
        self.conv_version_lay.setSpacing(4)
        conv_right.addWidget(self.conv_version_bar)
        self.conv_version_bar.setVisible(False)

        self.conv_lines = QListWidget()
        self.conv_lines.setMinimumWidth(0)
        self.conv_lines.currentRowChanged.connect(self._on_conv_line_selected)
        self.conv_lines.itemDoubleClicked.connect(self._on_conv_line_double_clicked)
        conv_right.addWidget(self.conv_lines, 3)

        conv_split = QHBoxLayout()
        self.conv_sides: list[dict] = []
        for default_code in ("cs", "en"):
            side_box = QVBoxLayout()
            hdr = FlowLayout(h_spacing=4, v_spacing=4)
            cb = QComboBox()
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
            for code, label, _xml in TEXT_LANGS:
                cb.addItem(label, code)
            cb.setCurrentIndex(cb.findData(default_code))
            cb.currentIndexChanged.connect(self._render_conv_detail)
            btn_play = QPushButton("▶ Слушать")
            btn_play.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_play.clicked.connect(lambda _c=False, c=cb: self._play_code(c.currentData()))
            te = QTextEdit()
            te.setReadOnly(True)
            te.setMinimumHeight(65)
            btn_save = QPushButton("☆ В словарь")
            btn_save.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn_save.clicked.connect(lambda _c=False, c=cb, t=te: self._save_code_to_vocab(c.currentData(), t))
            hdr.addWidget(cb)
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

        conv_foot = FlowLayout(h_spacing=6, v_spacing=4)
        self.btn_conv_open = QPushButton("↗ Открыть в I. Лента мира")
        self.btn_conv_open.clicked.connect(self._open_conv_line_in_feed)
        conv_foot.addWidget(self.btn_conv_open)
        conv_foot.addWidget(self._make_field_style_bar("conv_0", self.conv_sides[0]["text"]))
        conv_foot.addWidget(self._make_field_style_bar("conv_1", self.conv_sides[1]["text"]))
        conv_right.addLayout(conv_foot)

        conv_splitter.addWidget(conv_right_w)
        conv_splitter.setSizes([360, 620])

        # Tab 3: Dialogue Choices (collapsible conversations & branching options)
        self.tab_choices = QWidget()
        self.tabs.addTab(self.tab_choices, "III. Выбор диалога")
        ch_lay = QVBoxLayout(self.tab_choices)
        ch_top = FlowLayout(h_spacing=6, v_spacing=4)
        self.lbl_choices_count = QLabel("Развилок: 0")
        self.lbl_choices_count.setStyleSheet("font-weight: bold; color: #ffe699;")
        ch_cfg = load_capture_settings(self.db.db_path.parent)
        self._choices_newest_first = bool(ch_cfg.get("choices_newest_first", True))
        self.btn_choices_sort = QPushButton("↓ Новые сверху" if self._choices_newest_first else "↑ Старые сверху")
        self.btn_choices_sort.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_choices_sort.clicked.connect(self._toggle_choices_sort)
        self._choices_follow_mode = str(ch_cfg.get("choices_follow_mode", "follow_new"))
        self.cmb_choices_follow = QComboBox()
        self.cmb_choices_follow.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.cmb_choices_follow.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.cmb_choices_follow.setMinimumWidth(235)
        self.cmb_choices_follow.setMaximumWidth(340)
        self.cmb_choices_follow.addItem("🎯 Автофокус на новом", "follow_new")
        self.cmb_choices_follow.addItem("🔒 Зафиксировать выбор", "lock_current")
        self.cmb_choices_follow.addItem("👁 Верх на новом, выбор на старом", "scroll_top_keep")
        cfm_idx = self.cmb_choices_follow.findData(self._choices_follow_mode)
        if cfm_idx >= 0:
            self.cmb_choices_follow.setCurrentIndex(cfm_idx)
        self.cmb_choices_follow.currentIndexChanged.connect(self._on_choices_follow_changed)
        self.btn_ch_expand = QPushButton("Развернуть всё")
        self.btn_ch_collapse = QPushButton("Свернуть всё")
        ch_top.addWidget(self.lbl_choices_count)
        ch_top.addWidget(self.btn_choices_sort)
        ch_top.addWidget(self.cmb_choices_follow)
        ch_top.addWidget(self.btn_ch_expand)
        ch_top.addWidget(self.btn_ch_collapse)
        ch_lay.addLayout(ch_top)

        ch_cat_row = FlowLayout(h_spacing=6, v_spacing=4)
        self._active_choice_category = "all"
        self.choice_cat_btns: dict[str, QPushButton] = {}
        for ccode, clbl in (
            ("all", "Все"),
            ("dialogue", "Диалоги с персонажами"),
            ("quick", "Быстрые действия"),
            ("other", "Прочие развилки"),
        ):
            cb = QPushButton(clbl)
            cb.setCheckable(True)
            cb.setChecked(ccode == "all")
            cb.setMinimumWidth(0)
            cb.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            cb.clicked.connect(lambda _=False, cc=ccode: self._set_choice_category(cc))
            self.choice_cat_btns[ccode] = cb
            ch_cat_row.addWidget(cb)
        ch_lay.addLayout(ch_cat_row)

        self.choice_version_bar = QWidget()
        self.choice_version_bar.setMinimumWidth(0)
        self.choice_version_bar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.choice_version_lay = QHBoxLayout(self.choice_version_bar)
        self.choice_version_lay.setContentsMargins(0, 0, 0, 0)
        self.choice_version_lay.setSpacing(4)
        ch_lay.addWidget(self.choice_version_bar)
        self.choice_version_bar.setVisible(False)

        ch_split = QSplitter(Qt.Orientation.Vertical)
        self.choices_tree = QTreeWidget()
        self.choices_tree.setHeaderHidden(True)
        self.choices_tree.currentItemChanged.connect(self._on_choice_tree_selected)
        self.choices_tree.itemDoubleClicked.connect(self._jump_from_choice_to_conv)
        self.btn_ch_expand.clicked.connect(self.choices_tree.expandAll)
        self.btn_ch_collapse.clicked.connect(self.choices_tree.collapseAll)
        ch_split.addWidget(self.choices_tree)

        ch_detail = QWidget()
        ch_det_lay = QVBoxLayout(ch_detail)
        self.lbl_choice_meta = QLabel("Выберите развилку или вариант диалога (без озвучки)")
        self.lbl_choice_meta.setMinimumWidth(0)
        self.lbl_choice_meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_choice_meta.setStyleSheet("color: #c8bfa8;")
        ch_det_lay.addWidget(self.lbl_choice_meta)

        ch_lanes = QHBoxLayout()
        self.choice_sides: list[dict] = []
        for _side_idx, (hdr_title, def_code) in enumerate([
            ("Основной текст", "ru"),
            ("Учебный ряд 1", "cs"),
            ("Учебный ряд 2", "en"),
        ]):
            box = QVBoxLayout()
            hdr = FlowLayout(h_spacing=4, v_spacing=4)
            lbl = QLabel(hdr_title)
            lbl.setStyleSheet("font-weight: bold; color: #ffe699;")
            cb = QComboBox()
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(6)
            for code, label, _xml in TEXT_LANGS:
                cb.addItem(label, code)
            cb.setCurrentIndex(cb.findData(def_code))
            cb.currentIndexChanged.connect(self._render_choice_detail)
            btn_v = QPushButton("☆ В словарь")
            btn_v.clicked.connect(lambda _c=False, c=cb: self._add_choice_to_vocab(c.currentData()))
            hdr.addWidget(lbl)
            hdr.addWidget(cb)
            hdr.addWidget(btn_v)
            box.addLayout(hdr)
            te = QTextEdit()
            te.setReadOnly(True)
            te.setMinimumHeight(60)
            box.addWidget(te)
            ch_lanes.addLayout(box, 1)
            self.choice_sides.append({"lbl_hdr": lbl, "combo": cb, "text": te, "btn_vocab": btn_v, "vocab": btn_v})
        ch_det_lay.addLayout(ch_lanes)
        ch_split.addWidget(ch_detail)
        ch_split.setSizes([380, 200])
        ch_lay.addWidget(ch_split)

        # Tab 4: Vocabulary
        self.tab_vocab = QWidget()
        self.tabs.addTab(self.tab_vocab, "IV. Словарь")
        voc_lay = QVBoxLayout(self.tab_vocab)
        voc_split_v = QSplitter(Qt.Orientation.Vertical)
        self.vocab_list = QListWidget()
        self.vocab_list.currentRowChanged.connect(self._on_vocab_selected)
        voc_split_v.addWidget(self.vocab_list)

        voc_bottom = QWidget()
        voc_bot_lay = QVBoxLayout(voc_bottom)
        voc_sides_row = QHBoxLayout()
        self.vocab_sides: list[dict] = []
        self.vocab_side_hdrs: list[QLabel] = []
        self.vocab_play_btns: list[QPushButton] = []
        for side_idx, default_code in enumerate(("cs", "ru")):
            box = QVBoxLayout()
            te = QTextEdit()
            te.setReadOnly(True)
            te.setMinimumHeight(65)
            top_row = FlowLayout(h_spacing=4, v_spacing=4)
            side_hdr = QLabel("Язык A" if side_idx == 0 else "Язык B")
            side_hdr.setStyleSheet("font-weight: bold; color: #ffe699; font-size: 14px;")
            self.vocab_side_hdrs.append(side_hdr)
            top_row.addWidget(side_hdr)
            top_row.addWidget(self._make_field_style_bar(f"vocab_{side_idx}", te))
            box.addLayout(top_row)
            hdr = FlowLayout(h_spacing=4, v_spacing=4)
            cb = QComboBox()
            cb.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)
            for code, label, _xml in TEXT_LANGS:
                cb.addItem(label, code)
            cb.setCurrentIndex(cb.findData(default_code))
            cb.currentIndexChanged.connect(self._render_vocab_detail)
            btn_play = QPushButton("▶ Слушать")
            btn_play.clicked.connect(lambda _c=False, c=cb: self._play_vocab_code(c.currentData()))
            self.vocab_play_btns.append(btn_play)
            hdr.addWidget(cb)
            hdr.addWidget(btn_play)
            box.addLayout(hdr)
            box.addWidget(te)
            voc_sides_row.addLayout(box, 1)
            self.vocab_sides.append({"combo": cb, "play": btn_play, "text": te})
        voc_bot_lay.addLayout(voc_sides_row)
        voc_split_v.addWidget(voc_bottom)
        voc_split_v.setSizes([380, 220])
        voc_lay.addWidget(voc_split_v)

        # Tab 5: Profiles & .kcdlj Portability
        self.tab_profiles = QWidget()
        self.tabs.addTab(self.tab_profiles, "V. Профили и перенос")
        prof_lay = QVBoxLayout(self.tab_profiles)
        self.prof_list = QListWidget()
        prof_lay.addWidget(self.prof_list)
        prof_btns = FlowLayout(h_spacing=6, v_spacing=4)
        self.prof_btns_map: dict[str, QPushButton] = {}
        for pkey, label, cb in [
            ("prof_select", "Выбрать профиль", self._ui_select_profile),
            ("prof_new", "Новый профиль", self._ui_new_profile),
            ("prof_new_pt", "Новое прохождение", self._ui_new_playthrough),
            ("prof_clear", "Очистить диалоги", self._ui_clear_dialogs),
            ("prof_delete", "Удалить профиль", self._ui_delete_profile),
            ("prof_export", "Экспорт .kcdlj", self._ui_export_kcdlj),
            ("prof_import", "Импорт .kcdlj", self._ui_import_kcdlj),
        ]:
            b = QPushButton(label)
            b.clicked.connect(cb)
            self.prof_btns_map[pkey] = b
            prof_btns.addWidget(b)
        prof_lay.addLayout(prof_btns)

        # Tab 6: Languages, Game Path & Cache
        self.tab_settings = QWidget()
        self.tabs.addTab(self.tab_settings, "VI. Языки и настройки")
        set_lay = QVBoxLayout(self.tab_settings)
        path_row = QHBoxLayout()
        self.lbl_game_path = QLabel()
        self.lbl_game_path.setMinimumWidth(0)
        self.lbl_game_path.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.btn_browse_game = QPushButton("Выбрать папку KCD2...")
        self.btn_browse_game.clicked.connect(self._ui_browse_game)
        path_row.addWidget(self.lbl_game_path, 1)
        path_row.addWidget(self.btn_browse_game)
        set_lay.addLayout(path_row)

        cap_cfg = load_capture_settings(self.db.db_path.parent)
        cap_opts_row = FlowLayout(h_spacing=14, v_spacing=4)
        self.chk_record_ambient = QCheckBox("Записывать фоновые реплики окружающих NPC (Ambient)")
        self.chk_record_ambient.setChecked(cap_cfg["record_ambient"])
        self.chk_record_ambient.toggled.connect(self._save_capture_ui)
        self.chk_audio_preload = QCheckBox("Прогревать озвучку в память при старте")
        self.chk_audio_preload.setToolTip(
            "При запуске заранее индексирует оглавление голосовых PAK в ОЗУ (без записи на диск),\n"
            "чтобы первое нажатие «Слушать» воспроизводилось без задержки «Загружаю...»."
        )
        self.chk_audio_preload.setChecked(cap_cfg.get("audio_preload_on_start", False))
        self.chk_audio_preload.toggled.connect(self._save_capture_ui)
        self.chk_audio_pak_cache = QCheckBox("Кэшировать оглавление голосовых PAK на диск")
        self.chk_audio_pak_cache.setToolTip(
            "Сохраняет только карту смещений (оглавление) голосовых PAK на диск,\n"
            "чтобы ускорить холодный старт после перезапуска программы."
        )
        self.chk_audio_pak_cache.setChecked(cap_cfg.get("audio_pak_index_cache", False))
        self.chk_audio_pak_cache.toggled.connect(self._save_capture_ui)
        cap_opts_row.addWidget(self.chk_record_ambient)
        cap_opts_row.addWidget(self.chk_audio_preload)
        cap_opts_row.addWidget(self.chk_audio_pak_cache)
        set_lay.addLayout(cap_opts_row)

        ui_mode_row = FlowLayout(h_spacing=10, v_spacing=4)
        self.lbl_ui_mode_title = QLabel("Режим интерфейса в игре:")
        ui_mode_row.addWidget(self.lbl_ui_mode_title)
        self.cmb_ui_mode = QComboBox()
        self._refresh_ui_modes()
        self.cmb_ui_mode.currentIndexChanged.connect(self._on_ui_mode_changed)
        ui_mode_row.addWidget(self.cmb_ui_mode)

        self.lbl_ui_locale_title = QLabel("Язык интерфейса:")
        ui_mode_row.addWidget(self.lbl_ui_locale_title)
        self.cmb_ui_locale = QComboBox()
        self.cmb_ui_locale.addItem("Авто (язык игры)", "auto")
        for code, short, _eng, native, _st in ALL_16_LANGS:
            self.cmb_ui_locale.addItem(f"[{short}] {native}", code)
        cur_ul = str(cap_cfg.get("ui_locale") or "auto").strip().lower()
        idx_ul = max(0, self.cmb_ui_locale.findData(cur_ul))
        self.cmb_ui_locale.setCurrentIndex(idx_ul)
        self.cmb_ui_locale.currentIndexChanged.connect(self._on_ui_locale_changed)
        ui_mode_row.addWidget(self.cmb_ui_locale)
        set_lay.addLayout(ui_mode_row)

        dep_box = QFrame()
        dep_box.setStyleSheet("QFrame { background: #16120c; border: 1px solid #5c4b2d; border-radius: 5px; }")
        dep_lay = QVBoxLayout(dep_box)
        dep_lay.setContentsMargins(10, 8, 10, 8)
        dep_lay.setSpacing(6)
        self.lbl_dep_diag = QLabel("Диагностика зависимостей KCD2...")
        self.lbl_dep_diag.setWordWrap(True)
        self.lbl_dep_diag.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_dep_diag.setOpenExternalLinks(True)
        self.lbl_dep_diag.setStyleSheet("border: none; background: transparent; color: #f6ebd4; font-size: 13px;")
        dep_lay.addWidget(self.lbl_dep_diag)
        dep_btns = FlowLayout(h_spacing=8, v_spacing=4)
        self.btn_dep_refresh = QPushButton("↻ Проверить зависимости")
        self.btn_dep_refresh.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dep_refresh.clicked.connect(self._refresh_dependency_ui)
        self.btn_dep_deploy = QPushButton("Установить / обновить компоненты мода")
        self.btn_dep_deploy.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dep_deploy.clicked.connect(self._ui_deploy_game_components)
        self.btn_dep_speaklog = QPushButton("Включить SpeakLog=*")
        self.btn_dep_speaklog.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_dep_speaklog.clicked.connect(self._ui_enable_speaklog)
        dep_btns.addWidget(self.btn_dep_refresh)
        dep_btns.addWidget(self.btn_dep_deploy)
        dep_btns.addWidget(self.btn_dep_speaklog)
        dep_lay.addLayout(dep_btns)
        set_lay.addWidget(dep_box)

        self.lbl_vp_hdr = QLabel("ОБНАРУЖЕННЫЕ ЯЗЫКОВЫЕ ПАКЕТЫ В LOCALIZATION/")
        self.lbl_vp_hdr.setStyleSheet("color: #f5d97e; font-weight: bold; font-size: 14px; margin-top: 6px;")
        set_lay.addWidget(self.lbl_vp_hdr)

        self.voice_scroll = QScrollArea()
        self.voice_scroll.setWidgetResizable(True)
        self.voice_scroll.setStyleSheet("QScrollArea { border: 1px solid #5c4b2d; background: #14110c; }")
        self.voice_cards_host = QWidget()
        self.voice_cards_lay = QVBoxLayout(self.voice_cards_host)
        self.voice_cards_lay.setSpacing(6)
        self.voice_cards_lay.setContentsMargins(6, 6, 6, 6)
        self.voice_scroll.setWidget(self.voice_cards_host)
        set_lay.addWidget(self.voice_scroll, 1)

        cache_row = FlowLayout(h_spacing=6, v_spacing=4)
        self.lbl_cache_limit = QLabel("Лимит ОЗУ-кэша аудио (МиБ):")
        cache_row.addWidget(self.lbl_cache_limit)
        self.spin_cache = QSpinBox()
        self.spin_cache.setRange(0, 2048)
        self.spin_cache.setValue(128)
        self.btn_apply_cache = QPushButton("Применить лимит")
        self.btn_apply_cache.clicked.connect(self._ui_apply_cache_limit)
        self.btn_clear_cache = QPushButton("Очистить кэш приложения")
        self.btn_clear_cache.clicked.connect(self._ui_clear_app_cache)
        self.btn_rescan_voices = QPushButton("↻ Проверить папку")
        self.btn_rescan_voices.clicked.connect(self._refresh_voices)
        cache_row.addWidget(self.spin_cache)
        cache_row.addWidget(self.btn_apply_cache)
        cache_row.addWidget(self.btn_clear_cache)
        cache_row.addWidget(self.btn_rescan_voices)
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

        player_bar = FlowLayout(h_spacing=6, v_spacing=4)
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
        player_box.addLayout(player_bar)
        root_lay.addLayout(player_box)

    def _tr(self, key_: str, /, **kwargs) -> str:
        loc = getattr(self, "_ui_loc", None) or self._current_ui_locale()
        return ui_tr(loc, key_, **kwargs)

    _SCENE_LOCALIZATIONS: dict[str, dict[str, str]] = {
        "world": {"ru": "Мир", "en": "World", "cs": "Svět", "pl": "Świat", "uk": "Світ", "de": "Welt", "fr": "Monde"},
        "мир": {"ru": "Мир", "en": "World", "cs": "Svět", "pl": "Świat", "uk": "Світ", "de": "Welt", "fr": "Monde"},
        "open_world": {"ru": "Открытый мир", "en": "Open World", "cs": "Otevřený svět", "pl": "Otwarty świat", "uk": "Відкритий світ", "de": "Offene Welt", "fr": "Monde ouvert"},
        "открытый мир": {"ru": "Открытый мир", "en": "Open World", "cs": "Otevřený svět", "pl": "Otwarty świat", "uk": "Відкритий світ", "de": "Offene Welt", "fr": "Monde ouvert"},
        "horse": {"ru": "Лошадь", "en": "Horse", "cs": "Kůň", "pl": "Koń", "uk": "Кінь", "de": "Pferd", "fr": "Cheval"},
        "combat": {"ru": "Бой", "en": "Combat", "cs": "Boj", "pl": "Walka", "uk": "Бій", "de": "Kampf", "fr": "Combat"},
        "boj_a_zraneni": {"ru": "Бой и ранения", "en": "Combat & Injuries", "cs": "Boj a zranění", "pl": "Walka i rany", "uk": "Бій і поранення", "de": "Kampf & Verletzungen", "fr": "Combat et blessures"},
        "stavy_hrace_unavahlad": {"ru": "Усталость и голод", "en": "Fatigue & Hunger", "cs": "Únava a hlad", "pl": "Zmęczenie i głód", "uk": "Втома і голод", "de": "Müdigkeit & Hunger", "fr": "Fatigue et faim"},
        "stavy_hrace": {"ru": "Состояние героя", "en": "Hero State", "cs": "Stav hráče", "pl": "Stan bohatera", "uk": "Стан героя", "de": "Zustand", "fr": "État du héros"},
        "reakce_na_stav_hrace": {"ru": "Реакции", "en": "Reactions", "cs": "Reakce", "pl": "Reakcje", "uk": "Реакції", "de": "Reaktionen", "fr": "Réactions"},
        "реакции": {"ru": "Реакции", "en": "Reactions", "cs": "Reakce", "pl": "Reakcje", "uk": "Реакції", "de": "Reaktionen", "fr": "Réactions"},
        "legacy_of_the_forge": {"ru": "Наследие кузницы", "en": "Legacy of the Forge", "cs": "Odkaz kovárny", "pl": "Dziedzictwo kuźni", "uk": "Спадщина кузні", "de": "Vermächtnis der Schmiede", "fr": "Héritage de la forge"},
        "dlc2_lore_dialogy": {"ru": "Наследие кузницы", "en": "Legacy of the Forge", "cs": "Odkaz kovárny", "pl": "Dziedzictwo kuźni", "uk": "Спадщина кузні", "de": "Vermächtnis der Schmiede", "fr": "Héritage de la forge"},
        "наследие кузницы": {"ru": "Наследие кузницы", "en": "Legacy of the Forge", "cs": "Odkaz kovárny", "pl": "Dziedzictwo kuźni", "uk": "Спадщина кузні", "de": "Vermächtnis der Schmiede", "fr": "Héritage de la forge"},
        "pocestny": {"ru": "Путник", "en": "Wayfarer", "cs": "Pocestný", "pl": "Wędrowiec", "uk": "Подорожній", "de": "Wanderer", "fr": "Voyageur"},
        "путник": {"ru": "Путник", "en": "Wayfarer", "cs": "Pocestný", "pl": "Wędrowiec", "uk": "Подорожній", "de": "Wanderer", "fr": "Voyageur"},
        "minihry": {"ru": "Мини-игры", "en": "Mini-games", "cs": "Minihry", "pl": "Minigry", "uk": "Міні-ігри", "de": "Minispiele", "fr": "Mini-jeux"},
        "мини-игры": {"ru": "Мини-игры", "en": "Mini-games", "cs": "Minihry", "pl": "Minigry", "uk": "Міні-ігри", "de": "Minispiele", "fr": "Mini-jeux"},
        "pozdravy_na_zacatku_dialogu": {"ru": "Приветствие", "en": "Greeting", "cs": "Pozdrav", "pl": "Powitanie", "uk": "Привітання", "de": "Begrüßung", "fr": "Salutation"},
        "приветствие": {"ru": "Приветствие", "en": "Greeting", "cs": "Pozdrav", "pl": "Powitanie", "uk": "Привітання", "de": "Begrüßung", "fr": "Salutation"},
        "setkanivratbori1": {"ru": "Встреча в Ратборже", "en": "Meeting in Ratboř", "cs": "Setkání v Ratboři", "pl": "Spotkanie w Ratborzu", "uk": "Зустріч у Ратборі", "de": "Treffen in Ratboř", "fr": "Rencontre à Ratboř"},
        "setkanivratbori": {"ru": "Встреча в Ратборже", "en": "Meeting in Ratboř", "cs": "Setkání v Ratboři", "pl": "Spotkanie w Ratborzu", "uk": "Зустріч у Ратборі", "de": "Treffen in Ratboř", "fr": "Rencontre à Ratboř"},
    }

    def _localize_scene_name(self, raw_scene: str) -> str:
        sc = str(raw_scene or "").strip()
        if not sc or sc.casefold() in ("world", "мир"):
            return self._tr("scene_world")
        loc = getattr(self, "_ui_loc", "ru")
        key = sc.casefold()
        entry = self._SCENE_LOCALIZATIONS.get(key) or self._SCENE_LOCALIZATIONS.get(re.sub(r"\d+$", "", key))
        if entry:
            return entry.get(loc) or entry.get("en") or entry.get("ru") or sc
        # Fallback for unseen internal keys (snake_case / camelCase): make human-readable instead of raw key
        if "_" in sc or re.search(r"[a-z][A-Z]", sc):
            cleaned = re.sub(r"\d+$", "", sc)
            cleaned = re.sub(r"([a-z])([A-Z])", r"\1 \2", cleaned).replace("_", " ").strip()
            if cleaned:
                return cleaned[:1].upper() + cleaned[1:]
        return sc

    def _localize_group_title(self, raw_title: str, *, short_bv: bool = False) -> str:
        t = str(raw_title or "").strip()
        if not t:
            return self._tr("grp_dlg_world")
        if t == "Прочие развилки":
            return self._tr("other_choices")
        if t == "Диалог (Мир)":
            return self._tr("grp_dlg_world")
        if t.startswith("Диалог с "):
            return self._tr("grp_dlg_with", npc=self._localize_scene_name(t[len("Диалог с "):].strip()))
        if t.startswith("Диалог: "):
            return self._tr("grp_dlg_list", npcs=t[len("Диалог: "):].strip())
        if t.startswith("Диалог (") and t.endswith(")"):
            sc = self._localize_scene_name(t[len("Диалог ("):-1].strip())
            return self._tr("grp_dlg_scene", scene=sc)
        if t.startswith("Быстрое взаимодействие: "):
            return self._tr("grp_bv_with" if short_bv else "grp_bv_full", npcs=t[len("Быстрое взаимодействие: "):].strip())
        if t.startswith("Быстрое взаимодействие (") and t.endswith(")"):
            sc = self._localize_scene_name(t[len("Быстрое взаимодействие ("):-1].strip())
            return self._tr("grp_bv_scene", scene=sc)
        if t.startswith("Мысли Генри (") and t.endswith(")"):
            sc = self._localize_scene_name(t[len("Мысли Генри ("):-1].strip())
            return self._tr("grp_thoughts", scene=sc)
        if t.startswith("Фоновая сценка: "):
            return self._tr("grp_ambient", npcs=t[len("Фоновая сценка: "):].strip())
        if t.startswith("Фоновая сценка (") and t.endswith(")"):
            sc = self._localize_scene_name(t[len("Фоновая сценка ("):-1].strip())
            return self._tr("grp_ambient_scene", scene=sc)
        return self._localize_scene_name(t)

    def _localize_speaker(self, ev: dict) -> str:
        if ev.get("source_kind") == "player_choice" or ev.get("interaction_type") == "player_choice":
            return self._tr("spk_henry_choice")
        return self._format_speaker_for_display(ev)

    def _build_groups_cached(self, events: list[dict], overrides: list[dict] | None = None) -> list[dict]:
        """Cache build_conversation_groups across repeated calls in refresh_all/tabs."""
        n = len(events)
        first_uid = events[0].get("event_uid") if n else None
        mid_uid = events[n // 2].get("event_uid") if n else None
        last_uid = events[-1].get("event_uid") if n else None
        sync_sig = getattr(self, "_db_sync_sig", None)
        if sync_sig is None:
            sync_sig = self.db.get_sync_signature()
        is_full = events is getattr(self, "events", None)
        if is_full:
            scope: tuple = ("full",)
        else:
            q = (self.global_search_edit.text() if hasattr(self, "global_search_edit") else "").strip().lower()
            mode = str((self.search_mode_combo.currentData() if hasattr(self, "search_mode_combo") else "all") or "all")
            scope = ("filtered", getattr(self, "_active_role_filter", "all"), q, mode, self._is_search_filter_mode())
        ov_sig = tuple(
            (
                o.get("override_id"),
                o.get("override_type"),
                o.get("target_key"),
                o.get("payload_json") if "payload_json" in o else json.dumps(o.get("payload") or {}, sort_keys=True),
                o.get("created_at"),
            )
            for o in (overrides or ())
        )
        key = (sync_sig, scope, n, first_uid, mid_uid, last_uid, ov_sig)
        cache = getattr(self, "_groups_cache", None)
        if cache is None:
            cache = {}
            self._groups_cache = cache
        if key in cache:
            return cache[key]
        groups = build_conversation_groups(events, overrides=overrides)
        if len(cache) >= 4:
            cache.clear()
        cache[key] = groups
        return groups

    def refresh_all(self, *, full: bool = True) -> None:
        ctx = self.db.get_active_context()
        self.lbl_ctx.setText(self._tr("ctx_header", profile=ctx["profile_name"], playthrough=ctx["playthrough_name"]))
        if self.game_dir is not None:
            self.lbl_game.setText(self._tr("game_found", path=self.game_dir))
            self.lbl_game.setStyleSheet("color: #a6e278;")
            self.lbl_game_path.setText(str(self.game_dir))
        else:
            self.lbl_game.setText(self._tr("game_not_found"))
            self.lbl_game.setStyleSheet("color: #f0a860;")
            self.lbl_game_path.setText(self._tr("not_selected"))

        events: list[dict] = []
        synced_sig = None
        for _ in range(3):
            sig_before = self.db.get_sync_signature()
            events = self.db.get_events(ctx["profile_id"], ctx["playthrough_id"])
            sig_after = self.db.get_sync_signature()
            if sig_before == sig_after:
                synced_sig = sig_after
                break
        self.events = events
        self._db_sync_sig = synced_sig
        self._write_active_records_jsonl()
        self._refresh_conversations()
        self._refresh_choices_tab()
        self._apply_filter()
        self._refresh_vocab()
        self._refresh_profiles()
        if full:
            self._refresh_dependency_ui()
            self._refresh_voices()
            self._refresh_all_lang_combos()
            self._sync_game_lua()

    def _write_active_records_jsonl(self) -> None:
        # When Supervisor is running on the default DB, it is the single authoritative writer.
        try:
            if (
                self._is_supervisor_running()
                and self.db.db_path.resolve() == (get_default_data_dir() / "journal.db").resolve()
            ):
                return
        except OSError:
            pass
        lines = []
        seen_uids: set[str] = set()
        for ev in self.events:
            uid = str(ev.get("event_uid") or "")
            if uid:
                seen_uids.add(uid)
            row = {
                "sequence_in_log": ev["sequence_in_profile"],
                "sequence_in_profile": ev["sequence_in_profile"],
                "event_uid": uid,
                "profile_id": ev.get("profile_id", ""),
                "playthrough_id": ev.get("playthrough_id", ""),
                "voice_path": ev["voice_path"],
                "text_key": ev["text_key"],
                "translations": ev["translations"],
                "voice_candidates": {},
            }
            lines.append(json.dumps(row, ensure_ascii=False))
        # Keep vocabulary cards playable even after clearing profile dialogs.
        try:
            for card in self.db.get_vocabulary():
                uid = str(card.get("event_uid") or "")
                if not uid or uid in seen_uids:
                    continue
                seen_uids.add(uid)
                seq_p = int(card.get("sequence_in_profile") or 0)
                lines.append(json.dumps({
                    "sequence_in_log": seq_p,
                    "sequence_in_profile": seq_p,
                    "event_uid": uid,
                    "profile_id": card.get("profile_id", ""),
                    "playthrough_id": "",
                    "voice_path": card.get("voice_path", ""),
                    "text_key": card.get("text_key", ""),
                    "translations": card.get("translations") or {},
                    "voice_candidates": {},
                }, ensure_ascii=False))
        except Exception:
            pass
        # Avoid overwriting with a stale snapshot if DB advanced during UI build.
        try:
            if self.db.get_sync_signature() != getattr(self, "_db_sync_sig", None):
                return
        except Exception:
            pass
        from journal_supervisor import _safe_atomic_write_text
        _safe_atomic_write_text(
            self.records_jsonl,
            "\n".join(lines) + ("\n" if lines else ""),
        )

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
        return q in MainWindow._build_search_hay(ev, mode)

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
                        if vw > 40 and rw.layout() is not None and rw.layout().hasHeightForWidth():
                            avail_w = max(240, vw - 8)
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

    def _refresh_profiles(self) -> None:
        self.prof_list.clear()
        active_id = self.db.get_active_context()["profile_id"]
        for p in self.db.list_profiles():
            mark = "★ " if p["profile_id"] == active_id else ""
            it = QListWidgetItem(
                self._tr("prof_row", mark=mark, name=p["name"], events=p["event_count"], cards=p["vocab_count"])
            )
            it.setData(Qt.ItemDataRole.UserRole, p["profile_id"])
            self.prof_list.addItem(it)

    def _refresh_voices(self) -> None:
        while self.voice_cards_lay.count():
            item = self.voice_cards_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not self.game_dir:
            lbl = QLabel(self._tr("game_dir_missing"))
            lbl.setStyleSheet("color: #d8c8a8; padding: 12px;")
            self.voice_cards_lay.addWidget(lbl)
            self.voice_cards_lay.addStretch(1)
            return

        loc_dir = self.game_dir / "Localization"
        statuses = self._get_cached_voice_pack_status(force=True)
        active_voice = get_active_game_voice_lang(self.game_dir)

        for code, label_full, xml_lang in TEXT_LANGS:
            display_name = label_full.split(" ", 1)[1] if " " in label_full else label_full
            text_pak = (loc_dir / f"{xml_lang}_xml.pak").is_file()
            text_mark = self._tr("vp_text_ok") if text_pak else self._tr("vp_text_missing")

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
                lbl_sub = QLabel(self._tr("vp_voice_none"))
                lbl_sub.setStyleSheet("color: #9e9178; font-size: 13px; border: none; background: transparent;")
                left_col.addWidget(lbl_sub)
                card_lay.addLayout(left_col, 1)
            elif info.get("installed"):
                lbl_sub = QLabel(self._tr("vp_voice_installed", paks=info["pak_count"], gib=info["total_gib"]))
                lbl_sub.setStyleSheet("color: #82d173; font-size: 13px; border: none; background: transparent;")
                left_col.addWidget(lbl_sub)
                card_lay.addLayout(left_col, 1)

                if code == active_voice:
                    btn_prot = QPushButton(self._tr("vp_btn_primary"))
                    btn_prot.setEnabled(False)
                    btn_prot.setMinimumWidth(190)
                    btn_prot.setStyleSheet(
                        "QPushButton { background-color: #2b2112; color: #d8c08a; border: 1px solid #6b5530; }"
                    )
                    card_lay.addWidget(btn_prot)
                else:
                    btn_inst = QPushButton(self._tr("vp_btn_installed"))
                    btn_inst.setEnabled(False)
                    btn_inst.setMinimumWidth(145)
                    btn_inst.setStyleSheet(
                        "QPushButton { background-color: #1d321c; color: #a8e49c; border: 1px solid #3f6d3b; }"
                    )
                    btn_del = QPushButton("✕")
                    btn_del.setFixedWidth(38)
                    btn_del.setToolTip(f"[{code.upper()}]")
                    btn_del.setStyleSheet(
                        "QPushButton { background-color: #3a1a1a; color: #f2b4b4; border: 1px solid #7a3838; }"
                        "QPushButton:hover { background-color: #552323; border-color: #d97373; }"
                    )
                    btn_del.clicked.connect(lambda _=False, c=code: self._ui_remove_voice_code(c))
                    card_lay.addWidget(btn_inst)
                    card_lay.addWidget(btn_del)
            else:
                lbl_sub = QLabel(self._tr("vp_voice_missing"))
                lbl_sub.setStyleSheet("color: #b5a78c; font-size: 13px; border: none; background: transparent;")
                left_col.addWidget(lbl_sub)
                card_lay.addLayout(left_col, 1)

                btn_dl = QPushButton(self._tr("vp_btn_download"))
                btn_dl.setMinimumWidth(190)
                btn_dl.clicked.connect(lambda _=False, c=code: self._ui_install_voice_code(c))
                card_lay.addWidget(btn_dl)

            self.voice_cards_lay.addWidget(card)

        self.voice_cards_lay.addStretch(1)

    def _refresh_dependency_ui(self) -> None:
        if not hasattr(self, "lbl_dep_diag"):
            return
        try:
            from install_diagnostics import check_dependencies

            bundle_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
            dep = check_dependencies(self.game_dir, bundle_dir=bundle_dir)
            g = dep["game"]
            lines: list[str] = []
            if not g["valid"]:
                errs = ", ".join(g.get("errors") or [])
                lines.append(f"<b style='color:#ff8a8a;'>KCD2: папка игры не подтверждена</b> ({errs})")
            else:
                bid = f" (Steam build {g['buildid']})" if g.get("buildid") else ""
                lines.append(f"<b style='color:#9be38a;'>KCD2 подтверждена</b>{bid}")

            def _badge(status: str, ok_vals: tuple[str, ...]) -> str:
                col = "#9be38a" if status in ok_vals else "#ffcf6e"
                return f"<span style='color:{col};'>{status}</span>"

            di = dep["dinput8_dll"]
            sf = dep["sound_framework_asi"]
            si = dep["sound_framework_ini"]
            fl = dep["sfw_flush_asi"]
            jb = dep["journal_bridge_asi"]
            lines.append(
                f"• Ultimate ASI Loader (dinput8.dll, MIT): {_badge(di['status'], ('present_known', 'present_third_party'))}"
                + (f" — <a style='color:#ffe699;' href='{di['url']}'>Скачать с GitHub</a>" if di["status"] == "missing" else "")
            )
            lines.append(
                f"• KCD2 Sound Framework (MIT): {_badge(sf['status'], ('present_known', 'present_other_version'))}"
                + (f" — <a style='color:#ffe699;' href='{sf['url']}'>Скачать с GitHub</a>" if sf["status"] == "missing" else "")
            )
            lines.append(f"• SoundFramework.ini (SpeakLog): {_badge(si['status'], ('speaklog_enabled',))}")
            lines.append(
                f"• Наши компоненты: lj_sfw_flush.asi={_badge(fl['status'], ('up_to_date', 'installed'))}, "
                f"KCD2_JournalBridge.asi={_badge(jb['status'], ('up_to_date', 'installed'))}"
            )
            self.lbl_dep_diag.setText("<br>".join(lines))
            if hasattr(self, "btn_dep_speaklog"):
                self.btn_dep_speaklog.setEnabled(si["status"] == "speaklog_disabled")
            if hasattr(self, "btn_dep_deploy"):
                self.btn_dep_deploy.setEnabled(bool(g["valid"]))
        except Exception as exc:
            self.lbl_dep_diag.setText(f"Ошибка диагностики зависимостей: {exc}")

    def _ui_deploy_game_components(self) -> None:
        if not self.game_dir:
            return
        if hasattr(self, "overlay") and self.overlay.is_game_running():
            QMessageBox.warning(self, "Игра запущена", "Закройте KCD2 перед установкой компонентов в папку игры.")
            return
        from install_diagnostics import deploy_own_game_components

        bundle_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
        res = deploy_own_game_components(
            self.game_dir, bundle_dir, install_scaleform=False,
            manifest_path=bundle_dir / "install_manifest.json",
        )
        self._refresh_dependency_ui()
        if res.get("ok"):
            QMessageBox.information(
                self,
                "Компоненты обновлены",
                f"Установлено/обновлено собственных файлов: {len(res.get('installed_files') or [])}\n"
                "Сторонние dinput8.dll и KCD2_SoundFramework.asi не изменялись.",
            )
        else:
            QMessageBox.warning(self, "Ошибка", str(res.get("reason")))

    def _ui_enable_speaklog(self) -> None:
        if not self.game_dir:
            return
        from install_diagnostics import ensure_soundframework_speaklog

        res = ensure_soundframework_speaklog(self.game_dir)
        self._refresh_dependency_ui()
        if res.get("ok"):
            QMessageBox.information(self, "Готово", "SpeakLog=* включён в KCD2_SoundFramework.ini (создана резервная копия .lj_bak).")
        else:
            QMessageBox.warning(self, "Ошибка", str(res.get("reason")))

    def _sync_game_lua(self) -> None:
        try:
            if self.db.db_path.resolve() != (get_default_data_dir() / "journal.db").resolve():
                return
            # Avoid competing with live Supervisor GameSyncScheduler on the same game files
            if self._is_supervisor_running():
                return
            from journal_supervisor import sync_game_lua_state
            sync_game_lua_state(self.db, self.game_dir)
        except Exception:
            pass

    def _refresh_steam_hook_ui(self) -> None:
        if not hasattr(self, "btn_steam_hook"):
            return
        rdir = self._runtime_dir()
        if is_steam_launch_configured(data_dir=rdir):
            if hasattr(self, "_steam_blink_timer"):
                self._steam_blink_timer.stop()
            self.btn_steam_hook.setText(self._tr("steam_ok"))
            self.btn_steam_hook.setToolTip("Запуск KCD2 из Steam автоматически запускает KCD2 Language Journal")
            self.btn_steam_hook.setStyleSheet(
                "QPushButton { background-color: #1f4d28; color: #b8f2b8; border: 2px solid #5cb85c; padding: 5px 10px; font-weight: bold; }"
                "QPushButton:hover { background-color: #296635; border-color: #82e682; }"
            )
        else:
            self.btn_steam_hook.setText(self._tr("steam_no"))
            self.btn_steam_hook.setToolTip("Нажмите, чтобы прописать автозапуск моста в параметры запуска KCD2 в Steam")
            self._apply_steam_blink_style()
            if hasattr(self, "_steam_blink_timer") and not self._steam_blink_timer.isActive():
                self._steam_blink_timer.start()

    def _apply_steam_blink_style(self) -> None:
        if self._steam_blink_on:
            self.btn_steam_hook.setStyleSheet(
                "QPushButton { background-color: #8a2020; color: #ffffff; border: 2px solid #ff6b6b; padding: 5px 10px; font-weight: bold; }"
            )
        else:
            self.btn_steam_hook.setStyleSheet(
                "QPushButton { background-color: #4a1515; color: #ffd4d4; border: 2px solid #a83838; padding: 5px 10px; font-weight: bold; }"
            )

    def _on_steam_blink_tick(self) -> None:
        if is_steam_launch_configured(data_dir=self._runtime_dir()):
            self._refresh_steam_hook_ui()
            return
        self._steam_blink_on = not self._steam_blink_on
        self._apply_steam_blink_style()

    def _prompt_steam_hook_on_startup(self) -> None:
        if self.game_dir is None or is_steam_launch_configured(data_dir=self._runtime_dir()):
            self._refresh_steam_hook_ui()
            return
        self._on_steam_hook_clicked(from_startup=True)

    def _on_steam_hook_clicked(self, _checked: bool = False, from_startup: bool = False) -> None:
        if hasattr(self, "overlay") and self.overlay.is_game_running():
            if not from_startup:
                KcdModalDialog(
                    self,
                    "Ограничение во время игры",
                    "KCD2 сейчас запущена.\n\n"
                    "Закройте игру перед изменением параметров запуска Steam, чтобы не прервать игровой сеанс.",
                    [("ok", "Понятно", True)],
                ).exec()
            return
        rdir = self._runtime_dir()
        if is_steam_launch_configured(data_dir=rdir):
            wrapper = get_wrapper_path(rdir)
            dlg = KcdModalDialog(
                self,
                "Интеграция со Steam",
                f"Автозапуск KCD2 Language Journal уже прописан в Steam (AppID 1771300).\n\n"
                f"Параметры запуска:\n\"{wrapper}\" %command%",
                [("keep", "Оставить", True), ("remove", "Убрать из Steam", False)],
            )
            if dlg.exec() == QDialog.DialogCode.Accepted and dlg.chosen_id == "remove":
                do_restart = False
                if is_steam_running():
                    rdlg = KcdModalDialog(
                        self,
                        "Перезапуск Steam",
                        "Steam сейчас запущен. Для применения изменений требуется закрыть и заново открыть Steam.\n\n"
                        "Выполнить мягкий перезапуск Steam сейчас?",
                        [("restart", "Перезапустить Steam", True), ("no_restart", "Изменить без перезапуска", False)],
                    )
                    if rdlg.exec() != QDialog.DialogCode.Accepted:
                        return
                    do_restart = rdlg.chosen_id == "restart"
                unconfigure_steam_launch(data_dir=rdir, restart_steam=do_restart, allow_force_kill=False)
                self._refresh_steam_hook_ui()
            return

        wrapper = get_wrapper_path(rdir)
        steam_running = is_steam_running()
        steam_note = (
            "\n\nВнимание: Steam сейчас запущен — можно выполнить мягкий перезапуск Steam (без принудительного завершения), "
            "либо применить после ручного перезапуска Steam."
            if steam_running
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
            profiles = list_steam_profiles(data_dir=rdir)
            selected_ids: list[str] | None = None
            if len(profiles) > 1:
                labels = [f"{p['persona_name']} (ID {p['account_id']})" for p in profiles]
                chosen, ok_sel = QInputDialog.getItem(
                    self,
                    "Выбор профиля Steam",
                    "Обнаружено несколько профилей Steam. Выберите профиль для интеграции:",
                    labels,
                    0,
                    False,
                )
                if not ok_sel or chosen not in labels:
                    return
                selected_ids = [profiles[labels.index(chosen)]["account_id"]]
            do_restart = False
            if steam_running:
                rdlg = KcdModalDialog(
                    self,
                    "Перезапуск Steam",
                    "Steam сейчас запущен. Мягко перезапустить Steam после записи localconfig.vdf?",
                    [("restart", "Да, перезапустить Steam", True), ("no_restart", "Нет, только записать файл", False)],
                )
                if rdlg.exec() != QDialog.DialogCode.Accepted:
                    return
                do_restart = rdlg.chosen_id == "restart"

            res = configure_steam_launch(
                ROOT,
                data_dir=rdir,
                restart_steam=do_restart,
                allow_force_kill=False,
                profile_ids=selected_ids,
            )
            self._refresh_steam_hook_ui()
            if not res.get("ok"):
                reason = res.get("reason")
                if reason == "third_party_command_conflict":
                    confs = res.get("conflicts") or []
                    msg = confs[0].get("manual_instruction") if confs else "Конфликт стороннего %command%."
                    KcdModalDialog(
                        self,
                        "Обнаружен сторонний лаунчер Steam",
                        f"Автоматическое объединение отменено, чтобы не повредить ваши параметры запуска.\n\n{msg}",
                        [("ok", "Понятно", True)],
                    ).exec()
                else:
                    KcdModalDialog(
                        self,
                        "Ошибка настройки Steam",
                        f"Не удалось настроить Steam: {reason}",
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

    def _make_field_style_bar(self, field_key: str, target_edit: QTextEdit) -> QWidget:
        cfg = (load_capture_settings(self.db.db_path.parent).get("field_styles") or {}).get(field_key, {})
        host = QWidget()
        bar = QHBoxLayout(host)
        bar.setContentsMargins(0, 0, 0, 0)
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

        btn_b = QPushButton(self._tr("btn_bold"))
        btn_b.setCheckable(True)
        btn_b.setChecked(bool(cfg.get("bold", False)))
        btn_b.setFixedWidth(26)
        btn_b.setStyleSheet("font-weight: bold; padding: 3px;")

        btn_i = QPushButton(self._tr("btn_italic"))
        btn_i.setCheckable(True)
        btn_i.setChecked(bool(cfg.get("italic", False)))
        btn_i.setFixedWidth(26)
        btn_i.setStyleSheet("font-style: italic; padding: 3px;")

        cb_col = QComboBox()
        cb_col.setMaximumWidth(95)
        for ckey, chex in (
            ("col_cream", "#fff8e6"),
            ("col_yellow", "#ffe66d"),
            ("col_gold", "#f5c84c"),
            ("col_white", "#ffffff"),
            ("col_blue", "#9ad8ff"),
            ("col_mint", "#9ef0c8"),
            ("col_peach", "#ffc299"),
        ):
            cb_col.addItem(self._tr(ckey), chex)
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
        self._style_bar_widgets.append({"btn_b": btn_b, "btn_i": btn_i, "cb_col": cb_col})
        return host

    def _audio_pak_cache_dir(self) -> str:
        return str(self.db.db_path.parent / "pak_index_cache")

    def _sync_audio_pak_cache_setting(self) -> None:
        if self.game_dir is None:
            return
        self.audio.submit(
            {
                "command": "set_pak_index_cache",
                "use_disk_cache": self.chk_audio_pak_cache.isChecked(),
                "cache_dir": self._audio_pak_cache_dir(),
            },
            tag="set_pak_index_cache",
        )

    def _trigger_audio_warmup(self) -> None:
        if self.game_dir is None:
            return
        self.audio.submit(
            {
                "command": "warmup",
                "use_disk_cache": self.chk_audio_pak_cache.isChecked(),
                "cache_dir": self._audio_pak_cache_dir(),
            },
            tag="warmup",
        )

    def _current_ui_locale(self) -> str:
        val = str(self.cmb_ui_locale.currentData() or "auto") if hasattr(self, "cmb_ui_locale") else "auto"
        return resolve_ui_locale(val, self.game_dir)

    def _on_ui_locale_changed(self) -> None:
        if not hasattr(self, "cmb_ui_locale"):
            return
        val = str(self.cmb_ui_locale.currentData() or "auto")
        save_capture_settings({"ui_locale": val}, self.db.db_path.parent)
        self._apply_ui_locale()
        self.refresh_all(full=True)

    def _apply_ui_locale(self) -> None:
        loc = self._current_ui_locale()
        self._ui_loc = loc
        self.setWindowTitle(ui_tr(loc, "app_title"))
        tab_keys = ("tab_feed", "tab_conv", "tab_choices", "tab_vocab", "tab_profiles", "tab_settings")
        if hasattr(self, "tabs"):
            for i, k in enumerate(tab_keys):
                if i < self.tabs.count():
                    self.tabs.setTabText(i, ui_tr(loc, k))
        mapping = (
            ("global_search_edit", "setPlaceholderText", "global_search_ph"),
            ("search_edit", "setPlaceholderText", "search_ph"),
            ("chk_search_filter", "setText", "chk_filter"),
            ("btn_feed_back", "setText", "btn_back_feed"),
            ("lbl_ev_meta", "setText", "lbl_select_left"),
            ("btn_browse_game", "setText", "btn_browse_game"),
            ("chk_record_ambient", "setText", "chk_ambient"),
            ("chk_audio_preload", "setText", "chk_preload"),
            ("chk_audio_pak_cache", "setText", "chk_pak_cache"),
            ("lbl_ui_mode_title", "setText", "lbl_ui_mode"),
            ("lbl_ui_locale_title", "setText", "lbl_ui_locale"),
            ("btn_apply_cache", "setText", "btn_apply_cache"),
            ("btn_clear_cache", "setText", "btn_clear_cache"),
            ("btn_rescan_voices", "setText", "btn_rescan"),
            ("btn_stop", "setText", "btn_stop"),
            ("btn_conv_editor", "setText", "btn_editor"),
            ("btn_ch_expand", "setText", "btn_expand_all"),
            ("btn_ch_collapse", "setText", "btn_collapse_all"),
            ("btn_conv_open", "setText", "btn_open_feed"),
            ("btn_hud", "setText", "btn_hud"),
            ("lbl_vp_hdr", "setText", "vp_hdr"),
            ("lbl_cache_limit", "setText", "lbl_cache_limit"),
            ("lbl_conv_hdr", "setText", "conv_lines_hdr"),
            ("lbl_choice_meta", "setText", "choice_empty_meta"),
        )
        for attr, method, key in mapping:
            w = getattr(self, attr, None)
            if w is not None and hasattr(w, method):
                getattr(w, method)(ui_tr(loc, key))
        if hasattr(self, "cmb_ui_locale") and self.cmb_ui_locale.count() > 0:
            self.cmb_ui_locale.setItemText(0, ui_tr(loc, "ui_locale_auto"))
        if hasattr(self, "cmb_ui_mode"):
            for i, ukey in enumerate(("ui_mode_overlay", "ui_mode_scaleform")):
                if i < self.cmb_ui_mode.count():
                    self.cmb_ui_mode.setItemText(i, ui_tr(loc, ukey))
        if hasattr(self, "list_size_combo"):
            for i, lkey in enumerate(("list_h3", "list_h2", "list_h1")):
                if i < self.list_size_combo.count():
                    self.list_size_combo.setItemText(i, ui_tr(loc, lkey))
        if hasattr(self, "btn_pause"):
            self.btn_pause.setText(ui_tr(loc, "btn_pause"))
        if hasattr(self, "btn_repeat"):
            self.btn_repeat.setText(ui_tr(loc, "btn_repeat_on" if self.loop_all else "btn_repeat_off"))
        if hasattr(self, "btn_ab_loop"):
            self.btn_ab_loop.setText(ui_tr(loc, "btn_ab_on" if self.ab_loop else "btn_ab_off"))
        if hasattr(self, "btn_conv_sort"):
            self.btn_conv_sort.setText(ui_tr(loc, "sort_new" if self._conv_newest_first else "sort_old"))
        if hasattr(self, "btn_choices_sort"):
            self.btn_choices_sort.setText(ui_tr(loc, "sort_new" if self._choices_newest_first else "sort_old"))
        if hasattr(self, "search_mode_combo"):
            for i, skey in enumerate(("search_all", "search_spk", "search_dt")):
                if i < self.search_mode_combo.count():
                    self.search_mode_combo.setItemText(i, ui_tr(loc, skey))
        for cmb_name in ("cmb_conv_follow", "cmb_choices_follow"):
            cmb = getattr(self, cmb_name, None)
            if cmb is not None:
                for i, fkey in enumerate(("follow_new", "follow_lock", "follow_keep")):
                    if i < cmb.count():
                        cmb.setItemText(i, ui_tr(loc, fkey))
        col_keys = ("col_cream", "col_yellow", "col_gold", "col_white", "col_blue", "col_mint", "col_peach")
        for sb in getattr(self, "_style_bar_widgets", []):
            sb["btn_b"].setText(ui_tr(loc, "btn_bold"))
            sb["btn_i"].setText(ui_tr(loc, "btn_italic"))
            cb_col = sb["cb_col"]
            for i, ckey in enumerate(col_keys):
                if i < cb_col.count():
                    cb_col.setItemText(i, ui_tr(loc, ckey))
        lane_keys = ("lane_primary", "lane_study1", "lane_study2")
        for idx, lw in enumerate(getattr(self, "lane_widgets", [])):
            if idx < len(lane_keys) and lw.get("lbl_hdr") is not None:
                lw["lbl_hdr"].setText(ui_tr(loc, lane_keys[idx]))
            if lw.get("btn_save") is not None:
                lw["btn_save"].setText(ui_tr(loc, "btn_save_vocab"))
        for side in getattr(self, "conv_sides", []):
            if side.get("save") is not None:
                side["save"].setText(ui_tr(loc, "btn_save_vocab"))
            if side.get("play") is not None and not side["play"].isEnabled():
                side["play"].setText(ui_tr(loc, "no_audio"))
        for idx, cs in enumerate(getattr(self, "choice_sides", [])):
            if idx < len(lane_keys) and cs.get("lbl_hdr") is not None:
                cs["lbl_hdr"].setText(ui_tr(loc, lane_keys[idx]))
            if cs.get("btn_vocab") is not None:
                cs["btn_vocab"].setText(ui_tr(loc, "btn_save_vocab"))
        for idx, hdr in enumerate(getattr(self, "vocab_side_hdrs", [])):
            hdr.setText(ui_tr(loc, "lang_a" if idx == 0 else "lang_b"))
        for pb in getattr(self, "vocab_play_btns", []):
            pb.setText(ui_tr(loc, "btn_listen"))
        for pkey, pb in getattr(self, "prof_btns_map", {}).items():
            pb.setText(ui_tr(loc, pkey))
        self._sync_overlay_buttons()
        self._refresh_supervisor_ui()
        self._refresh_steam_hook_ui()

    def _on_ui_mode_changed(self) -> None:
        if not hasattr(self, "cmb_ui_mode"):
            return
        um = str(self.cmb_ui_mode.currentData() or "desktop_overlay")
        if um == "classic_scaleform" and not scaleform_installed(self.game_dir):
            self._refresh_ui_modes()
            um = "desktop_overlay"
        save_capture_settings({"ui_mode": um}, self.db.db_path.parent)
        try:
            from journal_supervisor import _GAME_SYNC_HASHES, _GAME_SYNC_WRITE_LOCK, sync_game_lua_state, sync_ui_mode_marker
            sync_ui_mode_marker(self.game_dir, um)
            if um == "classic_scaleform" and self.game_dir is not None and not self._is_supervisor_running():
                with _GAME_SYNC_WRITE_LOCK:
                    _GAME_SYNC_HASHES.clear()
                sync_game_lua_state(self.db, self.game_dir)
        except Exception:
            pass
        if hasattr(self, "overlay"):
            if um == "classic_scaleform":
                if self.overlay.mode == "overlay":
                    self.overlay.show_desktop()
                self.overlay.disarm_global_hotkey()
            else:
                self.overlay.install_global_hotkey()

    def _effective_ui_mode(self) -> str:
        return _effective_ui_mode(self.db.db_path.parent, self.game_dir)

    def _refresh_ui_modes(self) -> None:
        combo = self.cmb_ui_mode
        previous = combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem(self._tr("ui_mode_overlay"), "desktop_overlay")
            if scaleform_installed(self.game_dir):
                combo.addItem(self._tr("ui_mode_scaleform"), "classic_scaleform")
            combo.setCurrentIndex(combo.findData(self._effective_ui_mode()))
        finally:
            combo.blockSignals(previous)

    def _save_capture_ui(self) -> None:
        save_capture_settings(
            {
                "record_ambient": self.chk_record_ambient.isChecked(),
                "audio_preload_on_start": self.chk_audio_preload.isChecked(),
                "audio_pak_index_cache": self.chk_audio_pak_cache.isChecked(),
            },
            self.db.db_path.parent,
        )
        if not os.environ.get("PYTEST_CURRENT_TEST") and self.game_dir is not None:
            if self.chk_audio_preload.isChecked():
                self._trigger_audio_warmup()
            else:
                self._sync_audio_pak_cache_setting()

    def _ui_browse_game(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Выберите папку KingdomComeDeliverance2")
        if folder:
            loc = locate_kcd2_game_dir(Path(folder))
            if loc:
                self.game_dir = loc
                save_capture_settings({"game_dir": str(loc)}, self.db.db_path.parent)
                if hasattr(self, "overlay"):
                    self.overlay.game_dir = loc
                self._refresh_ui_modes()
                self._on_ui_mode_changed()
                self.audio.restart_with_game_dir(loc)
                if self._is_supervisor_running():
                    self._on_supervisor_btn_clicked()
                self.refresh_all()
            else:
                QMessageBox.warning(self, "Не найдено", "В выбранной папке отсутствует подкаталог Localization/.")

    def _ui_apply_cache_limit(self) -> None:
        try:
            self.audio.cmd({"command": "set_cache_limit", "max_mib": self.spin_cache.value()})
        except Exception as exc:
            QMessageBox.warning(self, "Ошибка кэша", str(exc))

    def _ui_clear_app_cache(self) -> None:
        res = clear_app_audio_cache()
        if self.audio.proc is not None and self.audio.proc.poll() is None:
            try:
                self.audio.cmd({"command": "clear_cache"})
            except Exception as exc:
                QMessageBox.warning(self, "Ошибка очистки кэша", str(exc))
                return
        QMessageBox.information(self, "Кэш очищен", f"Удалено временных файлов: {res['removed_files']}")

    def _ui_remove_voice_code(self, code: str) -> None:
        if not self.game_dir:
            return
        if hasattr(self, "overlay") and self.overlay.is_game_running():
            QMessageBox.warning(
                self,
                "Удаление недоступно во время игры",
                "KCD2 сейчас запущена.\n\nЗакройте игру перед удалением голосовых пакетов PAK.",
            )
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

    def _sync_overlay_buttons(self, *_args) -> None:
        if not hasattr(self, "btn_overlay_mode"):
            return
        if self.overlay.mode == "overlay":
            self.btn_overlay_mode.setText(self._tr("btn_desktop"))
            self.btn_overlay_layout.setVisible(True)
            self.btn_overlay_layout.setText(self._tr("btn_full" if self.overlay.overlay_layout == "compact" else "btn_compact"))
        else:
            self.btn_overlay_mode.setText(self._tr("btn_overlay"))
            self.btn_overlay_layout.setVisible(False)

    def _on_overlay_mode_clicked(self) -> None:
        if self.overlay.mode == "overlay":
            self.overlay.show_desktop()
        else:
            self.overlay.show_overlay(pause_from_user=True)

    def _on_overlay_layout_clicked(self) -> None:
        next_layout = "full" if self.overlay.overlay_layout == "compact" else "compact"
        self.overlay.set_overlay_layout(next_layout)

    def on_overlay_shown(self) -> None:
        try:
            sig = self.db.get_sync_signature()
            if sig != getattr(self, "_db_sync_sig", None):
                self.refresh_all(full=False)
        except Exception:
            pass

    def handle_instance_command(self, cmd: str) -> None:
        c = str(cmd or "").strip().lower()
        if c == "show_overlay":
            self.overlay.show_overlay(pause_from_user=True)
        elif c == "prepare_overlay":
            self.overlay.prepare_overlay(QApplication.instance())
        elif c == "toggle_overlay":
            self.overlay.toggle_overlay()
        elif c == "ensure_supervisor":
            self._ensure_supervisor_running()
        elif c == "exit_desktop":
            QTimer.singleShot(0, self, QApplication.quit)
        else:
            self.overlay.show_desktop()

    def _on_db_sync_tick(self) -> None:
        now = time.monotonic()
        if now - getattr(self, "_last_sup_check", 0.0) >= 3.0:
            self._last_sup_check = now
            self._ensure_supervisor_running()
            if self.isVisible():
                self._refresh_supervisor_ui()
                try:
                    new_loc = self._current_ui_locale()
                    if new_loc and new_loc != getattr(self, "_ui_loc", None):
                        self._apply_ui_locale()
                        self.refresh_all(full=True)
                except Exception:
                    pass
        if not self.isVisible():
            return
        try:
            sig = self.db.get_sync_signature()
            if sig != getattr(self, "_db_sync_sig", None):
                self.refresh_all(full=False)
        except Exception:
            pass

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.overlay.mode == "overlay" and event.button() == Qt.MouseButton.LeftButton:
            win_handle = self.windowHandle()
            if win_handle is not None and win_handle.startSystemMove():
                self._overlay_drag_offset = None
                event.accept()
                return
            self._overlay_drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._overlay_drag_offset is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            self.move(event.globalPosition().toPoint() - self._overlay_drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._overlay_drag_offset = None
        super().mouseReleaseEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._shutdown()
        super().closeEvent(event)
        if not self._managed_by_main:
            self.deleteLater()

    def _shutdown(self) -> None:
        if getattr(self, "_shutting_down", False):
            return
        self._shutting_down = True
        self.poll_timer.stop()
        self.sync_timer.stop()
        self._steam_blink_timer.stop()
        if hasattr(self, "_search_debounce_timer"):
            self._search_debounce_timer.stop()
        if hasattr(self, "_search_index_cache"):
            self._search_index_cache.clear()
        if hasattr(self, "_groups_cache"):
            self._groups_cache.clear()
        self.overlay.shutdown()
        srv = getattr(self, "_single_instance_server", None)
        if srv is not None:
            srv.close()
        self.audio.shutdown()
        for layout in self.findChildren(FlowLayout):
            while layout.count():
                layout.takeAt(0)


SINGLE_INSTANCE_SERVER_NAME = "KCD2_Language_Journal_Desktop_SingleInstance_v1"


def _effective_ui_mode(data_dir: Path, game_dir: Path | None) -> str:
    mode = load_capture_settings(data_dir).get("ui_mode")
    if mode == "classic_scaleform":
        if scaleform_installed(game_dir):
            return mode
        save_capture_settings({"ui_mode": "desktop_overlay"}, data_dir)
    return "desktop_overlay"


def _independent_process_env() -> dict[str, str]:
    env = os.environ.copy()
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def _single_instance_server_name() -> str:
    env_dir = os.environ.get("KCDLJ_DATA_DIR", "").strip()
    if not env_dir:
        return SINGLE_INSTANCE_SERVER_NAME
    tag = hashlib.sha1(str(Path(env_dir).resolve()).encode("utf-8")).hexdigest()[:10]
    return f"{SINGLE_INSTANCE_SERVER_NAME}_{tag}"


def _spawn_detached_supervisor(
    data_dir: Path,
    game_dir: Path | None = None,
    *,
    fast_restart: bool = False,
) -> bool:
    is_frozen = bool(getattr(sys, "frozen", False))
    sup_script = TOOLS_DIR / "journal_supervisor.py"
    if not is_frozen and not sup_script.is_file():
        return False
    try:
        rdir = Path(data_dir)
        log_path = rdir / "supervisor.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_fh = log_path.open("a", encoding="utf-8", errors="replace")
        env = _independent_process_env()
        env["KCDLJ_DATA_DIR"] = str(rdir)
        if game_dir is not None:
            env["KCD2_GAME_DIR"] = str(game_dir)
        if fast_restart:
            env["KCDLJ_FAST_RESTART"] = "1"
        cmd = [sys.executable, "--supervisor"] if is_frozen else [sys.executable, "-X", "utf8", str(sup_script)]
        cmd.extend(["--data-dir", str(rdir)])
        if game_dir is not None:
            cmd.extend(["--game-dir", str(game_dir)])
        try:
            subprocess.Popen(
                cmd,
                cwd=str(rdir),
                env=env,
                stdout=log_fh,
                stderr=log_fh,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return True
        finally:
            log_fh.close()
    except OSError:
        sys.excepthook(*sys.exc_info())
        return False


def _send_single_instance_command(cmd: str, server_name: str | None = None) -> str:
    """Send command to existing instance. Returns 'ok', 'error' (server exists but failed/timed out), or 'no_server'."""
    sock = QLocalSocket()
    sock.connectToServer(server_name or _single_instance_server_name())
    if not sock.waitForConnected(250):
        return "no_server"
    sock.write((cmd.strip() + "\n").encode("utf-8"))
    sock.flush()
    if sock.bytesToWrite():
        sock.waitForBytesWritten(1000)
    status = "error"
    if sock.bytesAvailable() or sock.waitForReadyRead(3000):
        resp = bytes(sock.readAll()).decode("utf-8", errors="ignore").strip()
        if resp == "OK":
            status = "ok"
    sock.disconnectFromServer()
    return status


def main() -> int:
    argv = sys.argv[1:]
    if {"--audio-worker", "--supervisor", "--install-helper"}.intersection(argv):
        for stream in (sys.stdin, sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
    if "--audio-worker" in argv:
        worker_dir = Path(getattr(sys, "_MEIPASS", ROOT)) / "experiments" / "04-player-controls"
        if not worker_dir.is_dir():
            worker_dir = WORKER_PATH.parent
        if str(worker_dir) not in sys.path:
            sys.path.insert(0, str(worker_dir))
        import audio_worker  # noqa: E402
        audio_worker.main()
        return 0

    if "--supervisor" in argv:
        sup_dir = Path(getattr(sys, "_MEIPASS", ROOT)) / "tools"
        if not sup_dir.is_dir():
            sup_dir = TOOLS_DIR
        if str(sup_dir) not in sys.path:
            sys.path.insert(0, str(sup_dir))
        import journal_supervisor  # noqa: E402
        journal_supervisor.main([a for a in argv if a != "--supervisor"])
        return 0

    if "--install-helper" in argv:
        tools_dir = Path(getattr(sys, "_MEIPASS", ROOT)) / "tools"
        if not tools_dir.is_dir():
            tools_dir = TOOLS_DIR
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        import install_diagnostics  # noqa: E402
        return install_diagnostics.cli_main([a for a in argv if a != "--install-helper"])

    if "--export-diagnostics" in argv:
        tools_dir = Path(getattr(sys, "_MEIPASS", ROOT)) / "tools"
        if not tools_dir.is_dir():
            tools_dir = TOOLS_DIR
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        import export_diagnostics  # noqa: E402
        return export_diagnostics.main([a for a in argv if a != "--export-diagnostics"])

    steam_launch = "--steam-launch" in argv
    use_overlay = "--overlay" in argv
    start_hidden = "--start-hidden" in argv
    toggle_existing = "--toggle" in argv
    exit_existing = "--exit-desktop" in argv

    if steam_launch:
        data_dir = get_default_data_dir()
        game_dir = locate_kcd2_game_dir()
        cur_ui_mode = _effective_ui_mode(data_dir, game_dir)
        if cur_ui_mode == "classic_scaleform":
            ipc_sup = _send_single_instance_command("ensure_supervisor")
            if ipc_sup == "ok":
                return 0
            if ipc_sup == "error":
                return 1
            return 0 if _spawn_detached_supervisor(data_dir, game_dir) else 1
        use_overlay = True
        start_hidden = True
    elif use_overlay and not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            save_capture_settings({"ui_mode": "desktop_overlay"})
        except Exception:
            pass

    hotkey_mode = "home"
    for arg in argv:
        if arg.startswith("--hotkey="):
            val = arg.split("=", 1)[1].strip().lower()
            if val in {"home", "ctrl_alt_j"}:
                hotkey_mode = val

    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("KCD2.LanguageJournal.Desktop")
        except Exception:
            pass
    app = QApplication(sys.argv)

    target_cmd = (
        "exit_desktop" if exit_existing else "toggle_overlay"
        if toggle_existing
        else ("prepare_overlay" if (use_overlay and start_hidden) else ("show_overlay" if use_overlay else "show_desktop"))
    )
    server_name = _single_instance_server_name()
    ipc_status = _send_single_instance_command(target_cmd, server_name=server_name)
    if ipc_status != "no_server" or exit_existing:
        app.shutdown()
        return 1 if ipc_status == "error" else 0

    q_icon = get_kcd_app_icon()
    if not q_icon.isNull():
        app.setWindowIcon(q_icon)
    win = MainWindow(
        initial_mode=("overlay" if use_overlay else "desktop"),
        start_hidden=start_hidden,
        hotkey_mode=hotkey_mode,
    )
    win._managed_by_main = True
    if not q_icon.isNull():
        win.setWindowIcon(q_icon)

    server = QLocalServer(win)
    if server.listen(server_name):
        win._single_instance_server = server

        def _on_new_instance_conn() -> None:
            while server.hasPendingConnections():
                conn = server.nextPendingConnection()
                if conn is None:
                    continue
                if conn.bytesAvailable() or conn.waitForReadyRead(1000):
                    raw = bytes(conn.readAll()).decode("utf-8", errors="ignore").strip()
                    try:
                        win.handle_instance_command(raw)
                        conn.write(b"OK\n")
                    except Exception as exc:
                        conn.write(f"ERR: {exc}\n".encode("utf-8", errors="replace"))
                    conn.flush()
                    if conn.bytesToWrite():
                        conn.waitForBytesWritten(1000)
                conn.close()
                conn.deleteLater()

        server.newConnection.connect(_on_new_instance_conn)
    else:
        win._shutdown()
        error = server.errorString()
        win.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.shutdown()
        raise RuntimeError(f"Cannot listen on {server_name}: {error}")

    if use_overlay:
        win.overlay.install_global_hotkey(app)
        if win.overlay.hotkey_mode == "home" and win.overlay._should_register_home_hotkey() and win.overlay._registered_hotkey_id is None:
            win.overlay.hotkey_mode = "ctrl_alt_j"
            win.overlay.install_global_hotkey(app)
    elif str(load_capture_settings(win.db.db_path.parent).get("ui_mode") or "desktop_overlay") == "desktop_overlay":
        win.overlay.install_global_hotkey(app)

    if use_overlay and start_hidden:
        win.hide()
    elif use_overlay:
        win.overlay.show_overlay(pause_from_user=True)
    elif start_hidden:
        win.hide()
    else:
        win.setWindowState((win.windowState() & ~Qt.WindowMinimized) | Qt.WindowActive)
        win.show()
        win.raise_()
        win.activateWindow()
    try:
        rc = app.exec()
    finally:
        win._shutdown()
        relaunch = win._hud_relaunch_args
        win.deleteLater()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.shutdown()
    if rc == 0 and relaunch:
        subprocess.Popen(
            relaunch,
            cwd=Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT,
            env=_independent_process_env(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    return rc


if __name__ == "__main__":
    sys.exit(main())
