"""Desktop / Game Overlay display controller and Win32 window adapter for KCD2 Language Journal."""

from __future__ import annotations

import ctypes
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication


@dataclass(frozen=True)
class GameWindowInfo:
    hwnd: int
    pid: int
    process_path: str
    title: str
    rect: tuple[int, int, int, int]  # (left, top, right, bottom) in physical screen pixels


def _win32_is_windows() -> bool:
    return os.name == "nt"


def _win32_query_process_path(pid: int) -> str:
    if not _win32_is_windows() or pid <= 0:
        return ""
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32 = ctypes.windll.kernel32
    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h_proc:
        return ""
    try:
        buf_len = ctypes.c_uint32(1024)
        buf = ctypes.create_unicode_buffer(buf_len.value)
        if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(buf_len)):
            return str(buf.value)
        return ""
    finally:
        kernel32.CloseHandle(h_proc)


def _linux_find_game_pid(
    process_names: tuple[str, ...] = ("KingdomCome.exe",),
    game_dir: Path | None = None,
) -> tuple[int, str] | None:
    """Find running KCD2 Wine/Proton PID and command path on Linux via /proc."""
    if os.name == "nt":
        return None
    wanted = {n.casefold() for n in process_names}
    expected_dir = str(game_dir.resolve()).casefold() if game_dir is not None else ""
    fallback: tuple[int, str] | None = None
    try:
        for proc_dir in Path("/proc").iterdir():
            if not proc_dir.name.isdigit():
                continue
            try:
                raw_cmd = (proc_dir / "cmdline").read_bytes()
            except OSError:
                continue
            if not raw_cmd:
                continue
            parts = [p.decode("utf-8", errors="ignore") for p in raw_cmd.split(b"\x00") if p]
            joined = " ".join(parts)
            joined_low = joined.casefold()
            if not any(w in joined_low for w in wanted):
                continue
            pid = int(proc_dir.name)
            if expected_dir and expected_dir in joined_low:
                return pid, parts[0]
            if fallback is None:
                fallback = (pid, parts[0])
    except OSError:
        return None
    return fallback


def find_game_window(
    process_names: tuple[str, ...] = ("KingdomCome.exe",),
    game_dir: Path | None = None,
) -> GameWindowInfo | None:
    """Locate the live KCD2 window strictly by PID + executable path (not title alone)."""
    if not _win32_is_windows():
        found = _linux_find_game_pid(process_names=process_names, game_dir=game_dir)
        if found is None:
            return None
        pid, proc_path = found
        app = QGuiApplication.instance()
        scr = app.primaryScreen() if app is not None else None
        g = scr.availableGeometry() if scr is not None else QRect(0, 0, 1920, 1080)
        return GameWindowInfo(
            hwnd=0,
            pid=pid,
            process_path=proc_path,
            title="Kingdom Come: Deliverance II",
            rect=(g.x(), g.y(), g.x() + g.width(), g.y() + g.height()),
        )
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    wanted_names = {n.casefold() for n in process_names}
    expected_dir = str(game_dir.resolve()).casefold() if game_dir is not None else ""
    matches: list[tuple[int, GameWindowInfo]] = []

    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
            return True
        rect = wintypes.RECT()
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return True
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w < 320 or h < 240:
            return True

        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if not pid.value:
            return True
        proc_path = _win32_query_process_path(int(pid.value))
        if not proc_path:
            return True
        exe_name = Path(proc_path).name.casefold()
        if exe_name not in wanted_names:
            return True
        if expected_dir and expected_dir not in proc_path.casefold():
            return True

        t_len = user32.GetWindowTextLengthW(hwnd)
        title = ""
        if t_len > 0:
            t_buf = ctypes.create_unicode_buffer(t_len + 1)
            user32.GetWindowTextW(hwnd, t_buf, t_len + 1)
            title = t_buf.value
        area = w * h
        matches.append((
            area,
            GameWindowInfo(
                hwnd=int(hwnd),
                pid=int(pid.value),
                process_path=proc_path,
                title=title,
                rect=(int(rect.left), int(rect.top), int(rect.right), int(rect.bottom)),
            ),
        ))
        return True

    user32.EnumWindows(EnumWindowsProc(_callback), 0)
    if not matches:
        return None
    matches.sort(key=lambda item: item[0], reverse=True)
    return matches[0][1]


def get_foreground_window_pid() -> tuple[int, int]:
    """Return (hwnd, pid) of the current foreground window on Windows."""
    if not _win32_is_windows():
        return 0, 0
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    hwnd = int(user32.GetForegroundWindow() or 0)
    if not hwnd:
        return 0, 0
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return hwnd, int(pid.value)


def focus_win32_window(hwnd: int) -> bool:
    """Safely restore foreground focus to the given Win32 window handle."""
    if not _win32_is_windows() or not hwnd:
        return False
    user32 = ctypes.windll.user32
    if not user32.IsWindow(hwnd):
        return False
    try:
        user32.AllowSetForegroundWindow(-1)
    except Exception:
        pass
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    if not user32.SetForegroundWindow(hwnd):
        return False
    try:
        return int(user32.GetForegroundWindow()) == int(hwnd)
    except Exception:
        return True


def compute_overlay_geometry(
    game_rect: tuple[int, int, int, int] | None,
    layout_mode: str = "compact",
    screen_finder: Callable[[QPoint], object | None] | None = None,
) -> QRect:
    """Compute DPI-aware logical Qt geometry for the overlay on the game's monitor."""
    app = QGuiApplication.instance()
    if game_rect is None:
        scr = app.primaryScreen() if app is not None else None
        avail = scr.availableGeometry() if scr is not None else QRect(60, 60, 1280, 760)
        if layout_mode == "full":
            return QRect(avail)
        w = max(860, min(int(avail.width() * 0.84), 1440))
        h = max(560, min(int(avail.height() * 0.86), 920))
        x = avail.x() + (avail.width() - w) // 2
        y = avail.y() + (avail.height() - h) // 2
        return QRect(x, y, w, h)

    left, top, right, bottom = game_rect
    phys_w = max(640, right - left)
    phys_h = max(480, bottom - top)
    cx = left + phys_w // 2
    cy = top + phys_h // 2

    scr = None
    if screen_finder is not None:
        scr = screen_finder(QPoint(cx, cy))
    elif app is not None:
        scr = app.screenAt(QPoint(cx, cy)) or app.primaryScreen()

    if scr is not None:
        dpr = float(scr.devicePixelRatio() or 1.0)
        scr_geo = scr.geometry()
        avail = scr.availableGeometry()
        # Convert physical Win32 coordinates relative to the target screen origin
        phys_scr_x = int(round(scr_geo.x() * dpr))
        phys_scr_y = int(round(scr_geo.y() * dpr))
        rel_x = int(round((left - phys_scr_x) / dpr))
        rel_y = int(round((top - phys_scr_y) / dpr))
        logical_game = QRect(
            scr_geo.x() + rel_x,
            scr_geo.y() + rel_y,
            max(640, int(round(phys_w / dpr))),
            max(480, int(round(phys_h / dpr))),
        )
        bounded = logical_game.intersected(avail)
        if bounded.width() < 640 or bounded.height() < 480:
            bounded = avail
    else:
        bounded = QRect(left, top, phys_w, phys_h)

    if layout_mode == "full":
        margin_x = 12
        margin_y = 12
        w = max(640, bounded.width() - margin_x * 2)
        h = max(480, bounded.height() - margin_y * 2)
        return QRect(bounded.x() + margin_x, bounded.y() + margin_y, w, h)

    w = max(860, min(int(bounded.width() * 0.82), 1480))
    h = max(560, min(int(bounded.height() * 0.84), 940))
    w = min(w, bounded.width() - 24) if bounded.width() > 680 else bounded.width()
    h = min(h, bounded.height() - 24) if bounded.height() > 500 else bounded.height()
    x = bounded.x() + max(0, (bounded.width() - w) // 2)
    y = bounded.y() + max(0, (bounded.height() - h) // 2)
    return QRect(x, y, w, h)


class _Win32HotKeyFilter(QAbstractNativeEventFilter):
    """Receives WM_HOTKEY notifications from RegisterHotKey on Windows."""

    WM_HOTKEY = 0x0312

    def __init__(self, hotkey_id: int, callback: Callable[[], None]):
        super().__init__()
        self.hotkey_id = int(hotkey_id)
        self.callback = callback

    def nativeEventFilter(self, event_type, message):  # noqa: N802
        if os.name != "nt" or event_type != b"windows_generic_MSG":
            return False, 0
        try:
            from ctypes import wintypes

            msg = wintypes.MSG.from_address(int(message))
            if msg.message == self.WM_HOTKEY and int(msg.wParam) == self.hotkey_id:
                self.callback()
                return True, 0
        except Exception:
            pass
        return False, 0


class _X11HotKeyWatcher(QObject):
    """Lightweight X11 root-window XGrabKey watcher via libX11.so.6 (no external deps)."""

    def __init__(self, hotkey_mode: str, callback: Callable[[], None], parent: QObject | None = None):
        super().__init__(parent)
        self._callback = callback
        self._lib = None
        self._dpy = None
        self._root = 0
        self._keycode = 0
        self._mods = 0
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._poll)
        self._setup(hotkey_mode)

    def _setup(self, hotkey_mode: str) -> None:
        if os.name == "nt" or os.environ.get("XDG_SESSION_TYPE", "").lower() == "wayland":
            return
        if not os.environ.get("DISPLAY"):
            return
        try:
            lib = ctypes.CDLL("libX11.so.6")
        except OSError:
            return
        lib.XOpenDisplay.argtypes = [ctypes.c_char_p]
        lib.XOpenDisplay.restype = ctypes.c_void_p
        lib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        lib.XDefaultRootWindow.restype = ctypes.c_ulong
        lib.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        lib.XKeysymToKeycode.restype = ctypes.c_uint
        lib.XGrabKey.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong,
            ctypes.c_int, ctypes.c_int, ctypes.c_int,
        ]
        lib.XGrabKey.restype = ctypes.c_int
        lib.XUngrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong]
        lib.XPending.argtypes = [ctypes.c_void_p]
        lib.XPending.restype = ctypes.c_int
        lib.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        lib.XCloseDisplay.argtypes = [ctypes.c_void_p]

        dpy = lib.XOpenDisplay(None)
        if not dpy:
            return
        root = lib.XDefaultRootWindow(dpy)
        if hotkey_mode == "home":
            keysym = 0xFF50  # XK_Home
            base_mods = 0
        else:
            keysym = 0x006A  # XK_j
            base_mods = 0x0004 | 0x0008  # ControlMask | Mod1Mask
        keycode = int(lib.XKeysymToKeycode(dpy, keysym))
        if not keycode:
            lib.XCloseDisplay(dpy)
            return
        for extra in (0, 0x0002, 0x0010, 0x0012):  # none, LockMask, Mod2Mask, both
            lib.XGrabKey(dpy, keycode, base_mods | extra, root, 1, 1, 1)
        self._lib = lib
        self._dpy = dpy
        self._root = root
        self._keycode = keycode
        self._mods = base_mods
        self._timer.start()

    @property
    def active(self) -> bool:
        return self._dpy is not None

    def _poll(self) -> None:
        if not self._dpy or not self._lib:
            return
        ev_buf = (ctypes.c_byte * 192)()
        while self._lib.XPending(self._dpy) > 0:
            self._lib.XNextEvent(self._dpy, ctypes.byref(ev_buf))
            ev_type = ctypes.c_int.from_buffer(ev_buf, 0).value
            if ev_type == 2:  # KeyPress
                self._callback()

    def close(self) -> None:
        self._timer.stop()
        if self._dpy and self._lib:
            try:
                for extra in (0, 0x0002, 0x0010, 0x0012):
                    self._lib.XUngrabKey(self._dpy, self._keycode, self._mods | extra, self._root)
                self._lib.XCloseDisplay(self._dpy)
            except Exception:
                pass
        self._dpy = None
        self._lib = None


class OverlayController(QObject):
    """Coordinates Desktop Mode <-> Game Overlay Mode for a single MainWindow instance."""

    mode_changed = Signal(str)
    layout_changed = Signal(str)
    visibility_changed = Signal(bool)
    pause_state_changed = Signal(str)
    focus_diagnostic = Signal(bool, str)

    HOTKEY_ID_CTRL_ALT_J = 0x4B43  # 'KC'
    HOTKEY_ID_HOME = 0x4B48        # 'KH'

    def __init__(
        self,
        window,
        *,
        game_dir: Path | None = None,
        initial_mode: str = "desktop",
        hotkey_mode: str = "home",
        pause_mode: str = "manual",
        window_finder: Callable[..., GameWindowInfo | None] = find_game_window,
        fg_pid_getter: Callable[[], tuple[int, int]] = get_foreground_window_pid,
        window_focuser: Callable[[int], bool] = focus_win32_window,
        parent: QObject | None = None,
    ):
        super().__init__(parent or window)
        self.win = window
        self.game_dir = game_dir
        self._window_finder = window_finder
        self._fg_pid_getter = fg_pid_getter
        self._window_focuser = window_focuser

        self.mode: str = "overlay" if initial_mode == "overlay" else "desktop"
        self.overlay_layout: str = "compact"
        self.hotkey_mode: str = hotkey_mode  # "ctrl_alt_j" | "home"
        self.pause_mode: str = pause_mode    # "manual" | "auto"
        self.pause_ownership: str = "none"   # "none" | "user_paused" | "overlay_paused"

        self._saved_desktop_flags: Qt.WindowType | None = None
        self._saved_desktop_geometry: QRect | None = None
        self._saved_desktop_maximized: bool = False
        self._last_game_info: GameWindowInfo | None = None

        self._hotkey_filter: _Win32HotKeyFilter | None = None
        self._x11_hotkey: _X11HotKeyWatcher | None = None
        self._registered_hotkey_id: int | None = None
        self._last_toggle_ms: int = 0
        self._hotkey_armed: bool = False
        self.last_focus_ok: bool = True
        self.last_focus_reason: str = ""

        self._alt_tab_timer = QTimer(self)
        self._alt_tab_timer.setInterval(250)
        self._alt_tab_timer.timeout.connect(self._check_foreground_and_game)

        self._hotkey_guard_timer = QTimer(self)
        self._hotkey_guard_timer.setInterval(350)
        self._hotkey_guard_timer.timeout.connect(self.sync_hotkey_with_game_state)

        if self.mode == "overlay":
            self._capture_desktop_state()
            self._apply_overlay_window_flags()

    def is_game_running(self) -> bool:
        return self._window_finder(game_dir=self.game_dir) is not None

    def _capture_desktop_state(self) -> None:
        if self._saved_desktop_flags is None:
            self._saved_desktop_flags = self.win.windowFlags()
        if not self.win.isMaximized():
            geo = self.win.normalGeometry()
            if geo.isValid() and geo.width() >= 400 and geo.height() >= 300:
                self._saved_desktop_geometry = QRect(geo)
        self._saved_desktop_maximized = bool(self.win.isMaximized())

    def _apply_overlay_window_flags(self) -> None:
        if self._saved_desktop_flags is None:
            self._saved_desktop_flags = self.win.windowFlags()
        flags = (
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        if self.win.windowFlags() != flags:
            self.win.setWindowFlags(flags)

    def _restore_desktop_window_flags(self) -> None:
        if self._saved_desktop_flags is not None:
            flags = self._saved_desktop_flags
        else:
            flags = Qt.WindowType.Window
        flags = (
            flags
            & ~Qt.WindowType.FramelessWindowHint
            & ~Qt.WindowType.WindowStaysOnTopHint
        ) | Qt.WindowType.Window
        if self.win.windowFlags() != flags:
            self.win.setWindowFlags(flags)
        app = QApplication.instance()
        scr = app.primaryScreen() if app is not None else None
        avail = scr.availableGeometry() if scr is not None else QRect(60, 60, 1380, 860)
        if self._saved_desktop_geometry is not None:
            g = QRect(self._saved_desktop_geometry)
            x = max(avail.x() + 12, min(g.x(), avail.right() - 240))
            y = max(avail.y() + 36, min(g.y(), avail.bottom() - 160))
            w = min(g.width(), max(640, avail.width() - 24))
            h = min(g.height(), max(420, avail.height() - 48))
            self.win.setGeometry(x, y, w, h)
        else:
            w = min(1380, max(860, avail.width() - 80))
            h = min(860, max(560, avail.height() - 80))
            self.win.setGeometry(avail.x() + (avail.width() - w) // 2, avail.y() + max(36, (avail.height() - h) // 2), w, h)
        if self._saved_desktop_maximized:
            self.win.setWindowState(self.win.windowState() | Qt.WindowState.WindowMaximized)
        else:
            self.win.setWindowState(self.win.windowState() & ~Qt.WindowState.WindowMaximized)

    def _should_register_home_hotkey(self) -> bool:
        game_info = self._window_finder(game_dir=self.game_dir)
        if game_info is None:
            return False
        _, fg_pid = self._fg_pid_getter()
        return fg_pid in {os.getpid(), game_info.pid}

    def _start_hotkey_guard(self) -> None:
        if not os.environ.get("PYTEST_CURRENT_TEST") and "pytest" not in sys.modules:
            if not self._hotkey_guard_timer.isActive():
                self._hotkey_guard_timer.start()

    def _log_focus_diagnostic(self, reason: str) -> None:
        try:
            from datetime import datetime as _dt
            base = (
                Path(self.win.db.db_path).parent
                if hasattr(self.win, "db") and getattr(self.win.db, "db_path", None)
                else Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "KCD2LanguageJournal"
            )
            base.mkdir(parents=True, exist_ok=True)
            log_path = base / "overlay_focus.log"
            stamp = _dt.now().strftime("%Y-%m-%d %H:%M:%S")
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(f"[{stamp}] {reason}\n")
        except Exception:
            pass

    def install_global_hotkey(self, app: QGuiApplication | None = None, *, _from_guard: bool = False) -> bool:
        """Register the configured global hotkey (Win32 on Windows, X11 XGrabKey on Linux X11)."""
        self._hotkey_armed = True
        if not _from_guard:
            self._start_hotkey_guard()
        if self.hotkey_mode == "home" and not self._should_register_home_hotkey():
            self.uninstall_global_hotkey(app)
            return False
        self.uninstall_global_hotkey(app)
        if not _win32_is_windows():
            watcher = _X11HotKeyWatcher(self.hotkey_mode, self._on_hotkey_triggered, parent=self)
            if not watcher.active:
                return False
            self._x11_hotkey = watcher
            self._registered_hotkey_id = (
                self.HOTKEY_ID_HOME if self.hotkey_mode == "home" else self.HOTKEY_ID_CTRL_ALT_J
            )
            return True
        user32 = ctypes.windll.user32
        MOD_ALT = 0x0001
        MOD_CONTROL = 0x0002
        MOD_NOREPEAT = 0x4000
        if self.hotkey_mode == "home":
            hk_id = self.HOTKEY_ID_HOME
            mods = MOD_NOREPEAT
            vk = 0x24  # VK_HOME
        else:
            hk_id = self.HOTKEY_ID_CTRL_ALT_J
            mods = MOD_CONTROL | MOD_ALT | MOD_NOREPEAT
            vk = ord("J")
        if not user32.RegisterHotKey(None, hk_id, mods, vk):
            return False
        self._registered_hotkey_id = hk_id
        self._hotkey_filter = _Win32HotKeyFilter(hk_id, self._on_hotkey_triggered)
        target_app = app or QGuiApplication.instance()
        if target_app is not None:
            target_app.installNativeEventFilter(self._hotkey_filter)
        return True

    def disarm_global_hotkey(self, app: QGuiApplication | None = None) -> None:
        self._hotkey_armed = False
        self._hotkey_guard_timer.stop()
        self.uninstall_global_hotkey(app)

    def shutdown(self) -> None:
        self._alt_tab_timer.stop()
        self.disarm_global_hotkey()

    def sync_hotkey_with_game_state(self, app: QGuiApplication | None = None) -> bool:
        """Keep Home registered only while KCD2 is running and KCD2/overlay is in foreground."""
        if not self._hotkey_armed or self.hotkey_mode != "home":
            return self._registered_hotkey_id is not None
        if self._should_register_home_hotkey():
            if self._registered_hotkey_id is None:
                return self.install_global_hotkey(app, _from_guard=True)
            return True
        if self._registered_hotkey_id is not None:
            self.uninstall_global_hotkey(app)
        return False

    def uninstall_global_hotkey(self, app: QGuiApplication | None = None) -> None:
        if _win32_is_windows() and self._registered_hotkey_id is not None:
            try:
                ctypes.windll.user32.UnregisterHotKey(None, self._registered_hotkey_id)
            except Exception:
                pass
        if self._hotkey_filter is not None:
            target_app = app or QGuiApplication.instance()
            if target_app is not None:
                try:
                    target_app.removeNativeEventFilter(self._hotkey_filter)
                except Exception:
                    pass
        if self._x11_hotkey is not None:
            try:
                self._x11_hotkey.close()
            except Exception:
                pass
            self._x11_hotkey = None
        self._registered_hotkey_id = None
        self._hotkey_filter = None

    def _on_hotkey_triggered(self) -> None:
        import time
        now_ms = int(time.monotonic() * 1000)
        if now_ms - self._last_toggle_ms < 220:
            return

        # Never intercept Home in unrelated third-party applications
        if self.hotkey_mode == "home":
            _, fg_pid = self._fg_pid_getter()
            game_info = self._window_finder(game_dir=self.game_dir)
            allowed_pids = {os.getpid()}
            if game_info is not None:
                allowed_pids.add(game_info.pid)
            if fg_pid and fg_pid not in allowed_pids:
                return

        self.toggle_overlay()
        self._last_toggle_ms = int(time.monotonic() * 1000)

    def set_overlay_layout(self, layout_mode: str) -> None:
        norm = "full" if layout_mode == "full" else "compact"
        if norm == self.overlay_layout:
            return
        self.overlay_layout = norm
        if self.mode == "overlay" and self.win.isVisible():
            self.reposition_overlay()
        self.layout_changed.emit(self.overlay_layout)

    def reposition_overlay(self) -> QRect:
        info = self._window_finder(game_dir=self.game_dir)
        if info is not None:
            self._last_game_info = info
        rect = compute_overlay_geometry(
            info.rect if info is not None else (self._last_game_info.rect if self._last_game_info else None),
            layout_mode=self.overlay_layout,
        )
        self.win.setGeometry(rect)
        return rect

    def show_desktop(self) -> None:
        """Switch to standard framed Windows Desktop Mode and bring window to front."""
        self._alt_tab_timer.stop()
        self.mode = "desktop"
        was_visible = self.win.isVisible()
        if was_visible:
            self.win.hide()
        self._restore_desktop_window_flags()
        self.win.setWindowState((self.win.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
        self.win.show()
        self.win.raise_()
        self.win.activateWindow()
        if hasattr(self.win, "on_overlay_shown"):
            self.win.on_overlay_shown()
        self.mode_changed.emit("desktop")
        self.visibility_changed.emit(True)

    def show_overlay(self, *, pause_from_user: bool = True) -> None:
        """Show frameless always-on-top overlay aligned to the live KCD2 window."""
        if self.mode != "overlay":
            self._capture_desktop_state()
        self.mode = "overlay"
        self.pause_ownership = "user_paused" if pause_from_user else "overlay_paused"
        self.pause_state_changed.emit(self.pause_ownership)

        was_visible = self.win.isVisible()
        self._apply_overlay_window_flags()
        self.reposition_overlay()
        if not was_visible or not self.win.isVisible():
            self.win.show()
        self.win.raise_()
        self.win.activateWindow()
        try:
            ok = bool(self._window_focuser(int(self.win.winId())))
            self.last_focus_ok = ok
            self.last_focus_reason = "" if ok else "focus_win32_window failed for overlay"
            if not ok:
                self._log_focus_diagnostic(self.last_focus_reason)
            self.focus_diagnostic.emit(ok, self.last_focus_reason)
        except Exception as exc:
            self.last_focus_ok = False
            self.last_focus_reason = str(exc)
            self._log_focus_diagnostic(self.last_focus_reason)
            self.focus_diagnostic.emit(False, self.last_focus_reason)
        self._alt_tab_timer.start()
        if hasattr(self.win, "on_overlay_shown"):
            self.win.on_overlay_shown()
        self.mode_changed.emit("overlay")
        self.visibility_changed.emit(True)

    def hide_overlay(self, *, restore_game_focus: bool = True) -> None:
        """Hide overlay without closing the app or resetting UI state; stop learning audio."""
        self._alt_tab_timer.stop()
        try:
            if hasattr(self.win, "audio"):
                self.win.audio.stop()
        except Exception:
            pass
        if self.win.isVisible():
            self.win.hide()
        self.visibility_changed.emit(False)

        game_info = self._window_finder(game_dir=self.game_dir) or self._last_game_info
        if restore_game_focus and game_info is not None:
            try:
                ok = bool(self._window_focuser(game_info.hwnd))
                self.last_focus_ok = ok
                self.last_focus_reason = "" if ok else f"focus_win32_window failed for game hwnd={game_info.hwnd}"
                if not ok:
                    self._log_focus_diagnostic(self.last_focus_reason)
                self.focus_diagnostic.emit(ok, self.last_focus_reason)
            except Exception as exc:
                self.last_focus_ok = False
                self.last_focus_reason = str(exc)
                self._log_focus_diagnostic(self.last_focus_reason)
                self.focus_diagnostic.emit(False, self.last_focus_reason)

        # Respect pause ownership: only clear overlay_paused after hiding & refocusing
        if self.pause_ownership == "overlay_paused":
            self.pause_ownership = "none"
            self.pause_state_changed.emit("none")
        elif self.pause_ownership == "user_paused":
            # Keep user_paused semantics clear: overlay never auto-resumes user's pause
            self.pause_ownership = "none"
            self.pause_state_changed.emit("none")

    def prepare_overlay(self, app: QGuiApplication | None = None) -> None:
        """Switch an already-open Desktop window into hidden overlay standby with hotkey armed."""
        if self.mode != "overlay":
            self._capture_desktop_state()
            self.mode = "overlay"
            self._apply_overlay_window_flags()
            self.mode_changed.emit("overlay")
        self.hide_overlay(restore_game_focus=False)
        self._hotkey_armed = True
        self._start_hotkey_guard()
        self.sync_hotkey_with_game_state(app)

    def toggle_overlay(self) -> None:
        if self.mode == "overlay" and self.win.isVisible():
            self.hide_overlay(restore_game_focus=True)
        else:
            self.show_overlay(pause_from_user=True)

    def handle_escape(self) -> bool:
        """Close active modal/popup first; only hide overlay when nothing child is open."""
        if self.mode != "overlay" or not self.win.isVisible():
            return False
        app = QApplication.instance()
        if app is not None:
            popup = app.activePopupWidget() if hasattr(app, "activePopupWidget") else None
            if popup is not None and popup is not self.win:
                popup.close()
                return True
            modal = app.activeModalWidget() if hasattr(app, "activeModalWidget") else None
            if modal is not None and modal is not self.win:
                modal.close()
                return True
        self.hide_overlay(restore_game_focus=True)
        return True

    def _check_foreground_and_game(self) -> None:
        if self.mode != "overlay" or not self.win.isVisible():
            self._alt_tab_timer.stop()
            return
        game_info = self._window_finder(game_dir=self.game_dir)
        if game_info is None:
            # Game closed while overlay is open: transition cleanly to Desktop window & free Home hotkey
            self._last_game_info = None
            if self.hotkey_mode == "home":
                self.uninstall_global_hotkey()
            self.show_desktop()
            return
        self._last_game_info = game_info
        _, fg_pid = self._fg_pid_getter()
        if not fg_pid:
            return
        allowed = {os.getpid(), game_info.pid}
        if fg_pid not in allowed:
            # User Alt+Tabbed to a third-party app: hide overlay without stealing focus back
            self.hide_overlay(restore_game_focus=False)
