"""Supervisor PID/meta identity checks, stale helper cleanup, and audio_worker spawning."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import log_bridge
from ingest_pipeline import _safe_atomic_write_text
from journal_constants import ROOT
from journal_store import STORAGE_DIR, get_voice_pack_status
from profile_db import get_default_data_dir

PID_FILE_DEFAULT = STORAGE_DIR / "supervisor.pid"
WORKER_DEFAULT = ROOT / "tools" / "audio_worker.py"

def _get_process_identity(pid: int) -> dict | None:
    """Return {'pid', 'exe', 'create_time_100ns'} for a live process, or None if not running."""
    if pid <= 0:
        return None
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            h = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not h:
                return None
            try:
                code = wintypes.DWORD(0)
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)) or code.value != STILL_ACTIVE:
                    return None
                buf_len = wintypes.DWORD(1024)
                buf = ctypes.create_unicode_buffer(buf_len.value)
                exe_path = ""
                if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(buf_len)):
                    exe_path = str(buf.value)
                ct = wintypes.FILETIME()
                et = wintypes.FILETIME()
                kt = wintypes.FILETIME()
                ut = wintypes.FILETIME()
                ctime = 0
                if k32.GetProcessTimes(h, ctypes.byref(ct), ctypes.byref(et), ctypes.byref(kt), ctypes.byref(ut)):
                    ctime = (int(ct.dwHighDateTime) << 32) | int(ct.dwLowDateTime)
                return {"pid": int(pid), "exe": exe_path, "create_time_100ns": ctime}
            finally:
                k32.CloseHandle(h)
        except Exception:
            return None
    try:
        os.kill(pid, 0)
        exe_path = ""
        try:
            exe_path = os.readlink(f"/proc/{pid}/exe")
        except OSError:
            pass
        ctime = 0
        try:
            stat_txt = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            rparen = stat_txt.rfind(")")
            if rparen != -1:
                fields = stat_txt[rparen + 2 :].split()
                if len(fields) > 19:
                    ctime = int(fields[19])
        except (OSError, ValueError):
            pass
        return {"pid": int(pid), "exe": exe_path, "create_time_100ns": ctime}
    except OSError:
        return None


def _read_supervisor_meta(pid_file: Path) -> dict | None:
    meta_file = pid_file.with_name("supervisor.meta.json")
    if not meta_file.is_file():
        return None
    try:
        data = json.loads(meta_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _write_supervisor_meta(pid_file: Path) -> None:
    ident = _get_process_identity(os.getpid()) or {"pid": os.getpid(), "exe": sys.executable, "create_time_100ns": 0}
    meta = {
        "pid": os.getpid(),
        "data_dir": str(pid_file.parent.resolve()),
        "exe": ident.get("exe") or sys.executable,
        "create_time_100ns": int(ident.get("create_time_100ns") or 0),
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    _safe_atomic_write_text(pid_file.with_name("supervisor.meta.json"), json.dumps(meta, ensure_ascii=False, indent=2))


def _is_supervisor_pid_alive(
    pid: int,
    *,
    expected_data_dir: Path | None = None,
    meta: dict | None = None,
) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    ident = _get_process_identity(pid)
    if ident is None:
        return False
    exe_low = Path(ident.get("exe") or "").name.casefold()
    if os.name == "nt" and exe_low not in {"python.exe", "pythonw.exe"} and not exe_low.startswith("kcd2languagejournal"):
        return False
    if meta is not None:
        try:
            meta_pid = int(meta.get("pid") or 0)
            if meta_pid and meta_pid != pid:
                return False
            meta_ct = int(meta.get("create_time_100ns") or 0)
            ident_ct = int(ident.get("create_time_100ns") or 0)
            if meta_ct and ident_ct and meta_ct != ident_ct:
                return False
            if expected_data_dir is not None and meta.get("data_dir"):
                if str(Path(str(meta["data_dir"])).resolve()).casefold() != str(expected_data_dir.resolve()).casefold():
                    return False
        except (OSError, ValueError, TypeError):
            return False
    return True


def cleanup_stale_helpers(pid_file: Path = PID_FILE_DEFAULT) -> bool:
    """Terminate stale supervisor processes belonging strictly to pid_file.parent's data directory.

    Returns False if a healthy live supervisor for this same data_dir is already running.
    Never kills unrelated processes or supervisors belonging to a different KCDLJ_DATA_DIR.
    """
    cur_pid = os.getpid()
    expected_dir = pid_file.parent.resolve()
    expected_dir_low = str(expected_dir).casefold()
    is_default_dir = expected_dir_low == str(get_default_data_dir().resolve()).casefold()
    pids_to_kill: set[int] = set()

    if pid_file.is_file():
        try:
            old_pid = int(pid_file.read_text(encoding="utf-8").strip())
            meta = _read_supervisor_meta(pid_file)
            if _is_supervisor_pid_alive(old_pid, expected_data_dir=expected_dir, meta=meta):
                return False
        except (OSError, ValueError):
            pass

    if os.name == "nt" and os.environ.get("KCDLJ_FAST_RESTART") != "1":
        ps_cmd = (
            "Get-CimInstance Win32_Process | Where-Object { "
            "$_.ProcessId -ne " + str(cur_pid) + " -and ("
            "(($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -match 'journal_supervisor\\.py|log_bridge\\.py') -or "
            "($_.Name -like 'KCD2LanguageJournal*.exe' -and $_.CommandLine -match '--supervisor')"
            ") } | ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }"
        )
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=(subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0),
            )
            for ln in res.stdout.splitlines():
                if "\t" not in ln:
                    continue
                pid_s, cmdline = ln.split("\t", 1)
                pid_s = pid_s.strip()
                if not pid_s.isdigit():
                    continue
                cand_pid = int(pid_s)
                if cand_pid == cur_pid:
                    continue
                cmd_low = cmdline.casefold()
                if expected_dir_low in cmd_low:
                    pids_to_kill.add(cand_pid)
                elif is_default_dir and "--data-dir" not in cmd_low and "--history" not in cmd_low:
                    pids_to_kill.add(cand_pid)
        except (OSError, subprocess.SubprocessError):
            pass

    for pid in sorted(pids_to_kill):
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(pid)],
                    capture_output=True,
                    timeout=5,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            else:
                os.kill(pid, 15)
            print(f"SUPERVISOR_CLEANED_STALE_PID pid={pid}", flush=True)
        except OSError:
            pass

    pid_file.parent.mkdir(parents=True, exist_ok=True)
    pid_file.write_text(str(cur_pid), encoding="utf-8")
    _write_supervisor_meta(pid_file)
    return True


def spawn_worker(worker_path: Path, validate_fn=None, *, game_dir: Path | None = None, hb_path: Path | None = None):
    popen_kw: dict = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": sys.stderr,
        "text": True,
        "encoding": "utf-8",
    }
    if game_dir is not None:
        env = dict(os.environ)
        env["KCD2_GAME_DIR"] = str(game_dir)
        popen_kw["env"] = env
    if os.name == "nt":
        popen_kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    cmd = [sys.executable, "--audio-worker"] if getattr(sys, "frozen", False) else [sys.executable, "-X", "utf8", str(worker_path)]
    worker = subprocess.Popen(cmd, **popen_kw)
    from journal_store import VOICE_LANG_FOLDERS  # local import to avoid cycle
    vp_status = get_voice_pack_status(game_dir) if game_dir is not None else get_voice_pack_status()
    preload_langs = [VOICE_LANG_FOLDERS[c] for c, info in vp_status.items() if info.get("installed") and c in VOICE_LANG_FOLDERS]
    if not preload_langs:
        preload_langs = ["czech", "english"]
    for language in preload_langs:
        started = time.perf_counter()
        try:
            loaded = log_bridge.command(worker, {"command": "load", "sequence": 1, "language": language})
            rec = loaded.get("recording") or {}
            if validate_fn:
                validate_fn(rec, language)
            elif language in ("czech", "english"):
                log_bridge.validate_recording(rec, language)
            ms = (time.perf_counter() - started) * 1000
            print(
                f"SUPERVISOR_PRELOAD language={language} key={rec.get('text_key')} load_ms={ms:.1f}",
                flush=True,
            )
        except (RuntimeError, ValueError, OSError) as exc:
            print(f"SUPERVISOR_PRELOAD_SKIPPED language={language} err={exc}", flush=True)
        try:
            _hb = hb_path or (STORAGE_DIR / "supervisor.heartbeat")
            _hb.parent.mkdir(parents=True, exist_ok=True)
            _hb.write_text(f"{time.time():.3f}\n", encoding="utf-8")
        except OSError:
            pass
    return worker
