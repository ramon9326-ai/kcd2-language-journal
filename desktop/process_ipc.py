"""Crash logging, single-instance QLocalSocket IPC, and detached supervisor launching."""
from __future__ import annotations

import faulthandler
import hashlib
import os
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtNetwork import QLocalSocket

from install_diagnostics import scaleform_installed
from profile_db import load_capture_settings, save_capture_settings

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
TOOLS_DIR = ROOT / "tools"
SINGLE_INSTANCE_SERVER_NAME = "KCD2_Language_Journal_Desktop_SingleInstance_v1"

def _install_crash_logging(argv: list[str]) -> None:
    if os.environ.get("KCDLJ_DATA_DIR"):
        data_dir = os.environ["KCDLJ_DATA_DIR"]
    elif os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        data_dir = str(Path(os.environ["LOCALAPPDATA"]) / "KCD2LanguageJournal")
    elif os.name == "nt":
        data_dir = str(Path.home() / ".kcd2_language_journal")
    else:
        xdg = os.environ.get("XDG_DATA_HOME", "").strip()
        xdg_dir = (Path(xdg) if xdg else (Path.home() / ".local" / "share")) / "KCD2LanguageJournal"
        legacy = Path.home() / ".kcd2_language_journal"
        data_dir = str(legacy if (legacy.is_dir() and not xdg_dir.exists()) else xdg_dir)
    for i, arg in enumerate(argv):
        if arg == "--data-dir" and i + 1 < len(argv):
            data_dir = argv[i + 1]
        elif arg.startswith("--data-dir="):
            data_dir = arg.partition("=")[2]
    log_path = Path(data_dir) / "crash.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fault_log = log_path.open("a", encoding="utf-8")
        faulthandler.enable(file=fault_log)
    except OSError:
        return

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
