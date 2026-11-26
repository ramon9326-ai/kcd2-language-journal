"""Subprocess JSONL client for tools/audio_worker.py."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
TOOLS_DIR = ROOT / "tools"
WORKER_PATH = TOOLS_DIR / "audio_worker.py"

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
