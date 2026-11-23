#!/usr/bin/env python3
"""Resilient Helper Lifecycle Supervisor for KCD2 Language Journal.

Manages:
1. Single-instance PID lock (`storage/supervisor.pid`) and cleanup of stale helper processes.
2. `audio_worker.py` subprocess lifecycle with automatic health checks & crash recovery.
3. Resilient tailing of `kcd.log` across game launches, rotations, and log truncations.
4. Live tailing of `KCD2_SoundFramework.log` (`SpeakLog:`) into `storage/journal_history.jsonl`.
5. Unified dispatching of UI audio/playback/clipboard/vocabulary/export markers via `log_bridge.dispatch_bridge_line`.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / "tools"
BRIDGE_DIR = ROOT / "experiments" / "05-game-bridge"
WORKER_DIR = ROOT / "experiments" / "04-player-controls"
for p in (TOOLS_DIR, BRIDGE_DIR, WORKER_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import log_bridge  # noqa: E402
from journal_store import (  # noqa: E402
    GAME_DEFAULT,
    HISTORY_PATH,
    SFW_LOG_DEFAULT,
    STORAGE_DIR,
    JournalStore,
    detect_ready_steam_depots,
    get_depot_download_progress,
    get_voice_pack_status,
    import_steam_content_depots,
)
from profile_db import JournalDatabase, get_default_data_dir, load_capture_settings  # noqa: E402

KCD_LOG_DEFAULT = GAME_DEFAULT / "kcd.log"
PID_FILE_DEFAULT = STORAGE_DIR / "supervisor.pid"
WORKER_DEFAULT = WORKER_DIR / "audio_worker.py"
SUPERVISOR_LOG_DEFAULT = STORAGE_DIR / "supervisor.log"


def _ensure_stdio_for_pythonw() -> None:
    """When launched via pythonw.exe, sys.stdout/sys.stderr are None; redirect to supervisor.log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    SUPERVISOR_LOG_DEFAULT.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(SUPERVISOR_LOG_DEFAULT, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_fh
    if sys.stderr is None:
        sys.stderr = log_fh


_ensure_stdio_for_pythonw()


class ResilientLogTailer:
    """Non-blocking file tailer that survives missing files, rotations, and truncations."""

    def __init__(
        self,
        path: Path,
        label: str,
        start_at_eof: bool = True,
        checkpoint_path: Path | None = None,
    ) -> None:
        self.path = Path(path)
        self.label = label
        self.start_at_eof = start_at_eof
        self.checkpoint_path = Path(checkpoint_path) if checkpoint_path else None
        self.fh = None
        self.ino: int | None = None
        self.pending = b""
        self.waiting_logged = False
        self._committed_offset: int = 0

    def save_checkpoint(self) -> None:
        """Persist confirmed byte offset + inode only after durable SQLite commit."""
        if not self.checkpoint_path or self.fh is None or self.ino is None:
            return
        try:
            pos = max(0, self.fh.tell() - len(self.pending))
            self._committed_offset = pos
            self.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.checkpoint_path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps({"ino": self.ino, "offset": pos}),
                encoding="utf-8",
            )
            os.replace(tmp, self.checkpoint_path)
        except OSError:
            pass

    def close(self) -> None:
        if self.fh is not None:
            try:
                self.fh.close()
            except OSError:
                pass
            self.fh = None
        self.ino = None
        self.pending = b""

    def _open_if_ready(self, reset_reason: str | None = None) -> bool:
        if not self.path.is_file():
            if not self.waiting_logged:
                print(f"SUPERVISOR_LOG_WAITING label={self.label} path={self.path}", flush=True)
                self.waiting_logged = True
            return False
        self.waiting_logged = False
        fh = self.path.open("rb")
        stat = os.fstat(fh.fileno())
        if self.start_at_eof:
            fh.seek(0, 2)
            pos = fh.tell()
            if pos:
                fh.seek(pos - 1)
                self.pending = b"" if fh.read(1) == b"\n" else b"\x00"
            else:
                self.pending = b""
        else:
            self.pending = b""
            if self.checkpoint_path and self.checkpoint_path.is_file():
                try:
                    cp = json.loads(self.checkpoint_path.read_text(encoding="utf-8"))
                    cp_ino = int(cp.get("ino") or 0)
                    cp_off = int(cp.get("offset") or 0)
                    if cp_ino == stat.st_ino and 0 <= cp_off <= stat.st_size:
                        fh.seek(cp_off)
                        self._committed_offset = cp_off
                except (OSError, ValueError, TypeError):
                    pass
        self.fh = fh
        self.ino = stat.st_ino
        if reset_reason:
            print(f"SUPERVISOR_LOG_RECOVERED label={self.label} reason={reset_reason}", flush=True)
        return True

    def poll_lines(self) -> list[str]:
        """Return newly completed UTF-8 lines, recovering transparently on truncation/rotation."""
        try:
            stat = self.path.stat()
        except FileNotFoundError:
            if self.fh is not None:
                self.close()
                print(f"SUPERVISOR_LOG_MISSING label={self.label}", flush=True)
            else:
                self._open_if_ready()
            return []

        if self.fh is None:
            if not self._open_if_ready():
                return []
            stat = self.path.stat()

        pos = self.fh.tell()
        if stat.st_ino != self.ino:
            self.close()
            self._open_if_ready(reset_reason="rotated")
            return []
        if stat.st_size < pos:
            self.close()
            self._open_if_ready(reset_reason="truncated")
            return []

        out: list[str] = []
        while True:
            chunk = self.fh.read(65536)
            if not chunk:
                break
            self.pending += chunk
            if len(self.pending) > 1024 * 1024:
                self.pending = b""
                break
            parts = self.pending.split(b"\n")
            self.pending = parts.pop()
            for raw_line in parts:
                if raw_line.startswith(b"\x00"):
                    continue
                out.append(raw_line.decode("utf-8", errors="replace").rstrip("\r"))
        return out


def _is_supervisor_pid_alive(pid: int) -> bool:
    if pid <= 0 or pid == os.getpid():
        return False
    if os.name == "nt":
        try:
            out = subprocess.run(
                ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=2,
                creationflags=subprocess.CREATE_NO_WINDOW,
            ).stdout
            return str(pid) in out and "python" in out.lower()
        except Exception:
            return False
    return False


def cleanup_stale_helpers(pid_file: Path = PID_FILE_DEFAULT) -> bool:
    """Terminate stale supervisor, log_bridge, or orphaned audio_worker processes from previous runs.

    Returns False if a healthy live supervisor is already running under pid_file.
    """
    cur_pid = os.getpid()
    pids_to_kill: set[int] = set()

    if pid_file.is_file():
        try:
            old_pid = int(pid_file.read_text(encoding="utf-8").strip())
            if _is_supervisor_pid_alive(old_pid):
                return False
            if old_pid and old_pid != cur_pid:
                pids_to_kill.add(old_pid)
        except (OSError, ValueError):
            pass

    if os.name == "nt":
        ps_cmd = (
            "Get-CimInstance Win32_Process | Where-Object { "
            "($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and "
            "$_.ProcessId -ne " + str(cur_pid) + " -and "
            "$_.CommandLine -match 'journal_supervisor\\.py|log_bridge\\.py|audio_worker\\.py' "
            "} | ForEach-Object { $_.ProcessId }"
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
                ln = ln.strip()
                if ln.isdigit() and int(ln) != cur_pid:
                    pids_to_kill.add(int(ln))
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
    return True


def spawn_worker(worker_path: Path, validate_fn=None):
    popen_kw: dict = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.PIPE,
        "stderr": sys.stderr,
        "text": True,
        "encoding": "utf-8",
    }
    if os.name == "nt":
        popen_kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    worker = subprocess.Popen(
        [sys.executable, "-X", "utf8", str(worker_path)],
        **popen_kw,
    )
    from journal_store import VOICE_LANG_FOLDERS  # local import to avoid cycle
    vp_status = get_voice_pack_status()
    preload_langs = [VOICE_LANG_FOLDERS[c] for c, info in vp_status.items() if info.get("installed") and c in VOICE_LANG_FOLDERS]
    if not preload_langs:
        preload_langs = ["czech", "english"]
    for language in preload_langs:
        started = time.perf_counter()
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
    return worker


_VP_CACHE: dict[str, tuple[float, dict]] = {}


def _cached_voice_pack_status(game_dir: Path, ttl: float = 30.0) -> dict:
    key = str(game_dir)
    now = time.monotonic()
    hit = _VP_CACHE.get(key)
    if hit and (now - hit[0]) < ttl:
        return hit[1]
    vp = get_voice_pack_status(game_dir)
    _VP_CACHE[key] = (now, vp)
    return vp


def _ensure_sfw_flush_asi(game_dir: Path | None) -> None:
    """Ensure lj_sfw_flush.asi is deployed next to KCD2_SoundFramework.asi when ASI loader is present."""
    if not game_dir:
        return
    src = ROOT / "native_sfw_flush" / "lj_sfw_flush.asi"
    if not src.is_file():
        return
    bin_dir = game_dir / "Bin" / "Win64MasterMasterSteamPGO"
    if not (bin_dir / "KCD2_SoundFramework.asi").is_file():
        return
    dst = bin_dir / "lj_sfw_flush.asi"
    try:
        src_bytes = src.read_bytes()
        if not dst.is_file() or dst.read_bytes() != src_bytes:
            import shutil
            shutil.copy2(src, dst)
    except OSError:
        pass


def sync_game_lua_state(
    db: JournalDatabase,
    game_dir: Path | None,
    dl_lang: str = "none",
    pct: float = 0.0,
    gib_txt: str = "",
) -> bool:
    """Write lj_dl_status.lua and lj_live_events.lua directly from SQLite state for instant Desktop <-> Game sync."""
    if not game_dir or not (game_dir / "Localization").is_dir():
        return False
    try:
        from journal_store import get_active_game_voice_lang

        def _lua_q(val: object) -> str:
            s = str(val or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ")
            return f'"{s}"'

        vp = _cached_voice_pack_status(game_dir)
        inst_csv = ",".join(sorted(k for k, v in vp.items() if v.get("installed")))
        active_voice = get_active_game_voice_lang(game_dir)
        c = db.get_active_context()
        p_id = str(c.get("profile_id") or "default")
        pt_id = str(c.get("playthrough_id") or "pt_default_1")
        h_gen = int(c.get("history_generation") or 1)
        p_name = str(c.get("profile_name") or "Default").replace("\\", "\\\\").replace('"', '\\"')
        ev_list = db.get_events(p_id, pt_id)
        p_cnt = len(ev_list)
        amb_on = 1 if load_capture_settings(db.db_path.parent).get("record_ambient") else 0
        seq_to_group: dict[int, dict] = {}
        try:
            for g in db.get_conversation_groups(p_id, pt_id):
                for s in g.get("event_sequences") or []:
                    seq_to_group[int(s)] = g
        except Exception:
            seq_to_group = {}

        status_body = (
            f'LJ_DL_STATUS = {{ lang = "{dl_lang}", pct = {pct:.1f}, '
            f'gib = "{gib_txt}", installed = "{inst_csv}", active = "{active_voice}", '
            f'profile_id = "{p_id}", playthrough_id = "{pt_id}", history_generation = {h_gen}, '
            f'profile_name = "{p_name}", profile_count = {p_cnt}, ambient_on = {amb_on} }}\n'
        )
        for rel in ("Data/Scripts/lj_dl_status.lua", "Mods/lj_uiprobe/Data/Scripts/lj_dl_status.lua"):
            target = game_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_text(status_body, encoding="utf-8")
            os.replace(tmp, target)

        from urllib.parse import quote as _url_quote
        profs_str = "\x1e".join(
            f"{p['profile_id']}\x1f{p['name']}\x1f{p.get('event_count', 0)}\x1f{p.get('vocab_count', 0)}"
            for p in db.list_profiles()
        )
        lv_body = (
            f"lang={_url_quote(dl_lang)}&pct={pct:.1f}&gib={_url_quote(gib_txt)}"
            f"&installed={_url_quote(inst_csv)}&active={_url_quote(active_voice)}"
            f"&profile_id={_url_quote(p_id)}&playthrough_id={_url_quote(pt_id)}"
            f"&history_generation={h_gen}&profile_name={_url_quote(str(c.get('profile_name') or 'Default'))}"
            f"&profile_count={p_cnt}&ambient_on={amb_on}&profiles={_url_quote(profs_str)}"
        )
        for rel in (
            "Data/lj_dl_status.txt",
            "Data/Libs/UI/lj_dl_status.txt",
            "Mods/lj_uiprobe/Data/lj_dl_status.txt",
            "Mods/lj_uiprobe/Data/Libs/UI/lj_dl_status.txt",
        ):
            target = game_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_text(lv_body, encoding="utf-8")
            os.replace(tmp, target)

        convs = [e for e in ev_list if e.get("source_kind") in ("conversation", "quick_interaction", "player_choice")][ -125:]
        recent = ev_list[-250:]
        by_uid: dict[int, dict] = {}
        for ev in convs + recent:
            seq = int(ev.get("sequence_in_profile") or ev.get("sequence_in_log") or 0)
            if seq > 0:
                by_uid[seq] = ev
        rows = []
        for seq in sorted(by_uid):
            ev = by_uid[seq]
            grp = seq_to_group.get(seq) or {}
            tr = ev.get("translations") or {}
            def _t(xml_name: str) -> str:
                vals = tr.get(xml_name) or []
                return vals[0] if isinstance(vals, list) and vals else str(vals or "")
            rows.append(
                "  { "
                f"seq = {seq}, "
                f"time = {_lua_q(ev.get('world_datetime', ''))}, "
                f"game_time = {_lua_q(ev.get('game_time', 'Игра: сессия'))}, "
                f"speaker_ru = {_lua_q(ev.get('speaker_ru', ''))}, "
                f"speaker_en = {_lua_q(ev.get('speaker_en', ''))}, "
                f"speaker_cs = {_lua_q(ev.get('speaker_cs', ''))}, "
                f"speaker_pl = {_lua_q(ev.get('speaker_pl', ''))}, "
                f"role = {_lua_q(ev.get('role', 'npc'))}, "
                f"source_kind = {_lua_q(ev.get('source_kind', 'conversation'))}, "
                f"interaction_type = {_lua_q(ev.get('interaction_type', ''))}, "
                f"conv_gid = {_lua_q(grp.get('conversation_group_id', ''))}, "
                f"conv_title = {_lua_q(grp.get('title', ''))}, "
                f"conv_kind = {_lua_q(grp.get('group_kind', ''))}, "
                f"confidence = {_lua_q(ev.get('grouping_confidence', 'inferred'))}, "
                f"key = {_lua_q(ev.get('text_key', ''))}, "
                f"cs_dur_ms = {int(ev.get('cs_dur_ms') or 0)}, "
                f"en_dur_ms = {int(ev.get('en_dur_ms') or 0)}, "
                f"ru = {_lua_q(_t('Russian'))}, "
                f"cs = {_lua_q(_t('Czech'))}, "
                f"en = {_lua_q(_t('English'))}, "
                f"pl = {_lua_q(_t('Polish'))}, "
                f"fr = {_lua_q(_t('French'))}, "
                f"de = {_lua_q(_t('German'))}, "
                f"ja = {_lua_q(_t('Japanese'))}, "
                f"es = {_lua_q(_t('Spanish'))}"
                " }"
            )
        events_body = "LJ_LIVE_EVENTS = {\n" + ",\n".join(rows) + "\n}\n"
        for rel in ("Data/Scripts/lj_live_events.lua", "Mods/lj_uiprobe/Data/Scripts/lj_live_events.lua"):
            target = game_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_text(events_body, encoding="utf-8")
            os.replace(tmp, target)

        from xml.sax.saxutils import quoteattr as _xml_qa
        xml_rows = []
        for seq in sorted(by_uid):
            ev = by_uid[seq]
            grp = seq_to_group.get(seq) or {}
            tr = ev.get("translations") or {}
            def _tx(xml_name: str) -> str:
                vals = tr.get(xml_name) or []
                return vals[0] if isinstance(vals, list) and vals else str(vals or "")
            xml_rows.append(
                f"  <ev seq={_xml_qa(str(seq))} "
                f"time={_xml_qa(str(ev.get('world_datetime', '')))} "
                f"game_time={_xml_qa(str(ev.get('game_time', 'Игра: сессия')))} "
                f"spk_ru={_xml_qa(str(ev.get('speaker_ru', '')))} "
                f"spk_en={_xml_qa(str(ev.get('speaker_en', '')))} "
                f"spk_cs={_xml_qa(str(ev.get('speaker_cs', '')))} "
                f"spk_pl={_xml_qa(str(ev.get('speaker_pl', '')))} "
                f"role={_xml_qa(str(ev.get('role', 'npc')))} "
                f"src={_xml_qa(str(ev.get('source_kind', 'conversation')))} "
                f"itype={_xml_qa(str(ev.get('interaction_type', '')))} "
                f"conv_gid={_xml_qa(str(grp.get('conversation_group_id', '')))} "
                f"conv_title={_xml_qa(str(grp.get('title', '')))} "
                f"conv_kind={_xml_qa(str(grp.get('group_kind', '')))} "
                f"conf={_xml_qa(str(ev.get('grouping_confidence', 'inferred')))} "
                f"key={_xml_qa(str(ev.get('text_key', '')))} "
                f"cs_dur={_xml_qa(str(int(ev.get('cs_dur_ms') or 0)))} "
                f"en_dur={_xml_qa(str(int(ev.get('en_dur_ms') or 0)))} "
                f"ru={_xml_qa(_tx('Russian'))} "
                f"cs={_xml_qa(_tx('Czech'))} "
                f"en={_xml_qa(_tx('English'))} "
                f"pl={_xml_qa(_tx('Polish'))} "
                f"fr={_xml_qa(_tx('French'))} "
                f"de={_xml_qa(_tx('German'))} "
                f"ja={_xml_qa(_tx('Japanese'))} "
                f"es={_xml_qa(_tx('Spanish'))} />"
            )
        xml_body = (
            f'<?xml version="1.0" encoding="utf-8"?>\n'
            f'<events profile_id={_xml_qa(p_id)} playthrough_id={_xml_qa(pt_id)} history_generation={_xml_qa(str(h_gen))}>\n'
            + "\n".join(xml_rows)
            + "\n</events>\n"
        )
        for rel in (
            "Data/lj_live_events.xml",
            "Data/Libs/UI/lj_live_events.xml",
            "Mods/lj_uiprobe/Data/lj_live_events.xml",
            "Mods/lj_uiprobe/Data/Libs/UI/lj_live_events.xml",
        ):
            target = game_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".tmp")
            tmp.write_text(xml_body, encoding="utf-8")
            os.replace(tmp, target)
        return True
    except OSError:
        return False


def run_supervisor(
    kcd_log: Path = KCD_LOG_DEFAULT,
    sfw_log: Path = SFW_LOG_DEFAULT,
    worker_path: Path = WORKER_DEFAULT,
    history_path: Path = HISTORY_PATH,
    pid_file: Path = PID_FILE_DEFAULT,
    poll: float = 0.1,
    cleanup_stale: bool = True,
    stop_event=None,
) -> None:
    if cleanup_stale:
        if not cleanup_stale_helpers(pid_file):
            print("SUPERVISOR_ALREADY_RUNNING", flush=True)
            return
    else:
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(str(os.getpid()), encoding="utf-8")

    store = JournalStore(history_path=history_path)
    db_path = (
        get_default_data_dir() / "journal.db"
        if history_path.resolve() == HISTORY_PATH.resolve()
        else history_path.parent / "journal.db"
    )
    db = JournalDatabase(db_path)
    db.migrate_legacy_storage(history_path, history_path.parent / "vocabulary.json")
    last_ctx = db.get_active_context()

    sfw_cp_path = history_path.parent / "sfw_checkpoint.json"
    kcd_tailer = ResilientLogTailer(kcd_log, label="kcd.log", start_at_eof=True)
    sfw_tailer = ResilientLogTailer(
        sfw_log,
        label="KCD2_SoundFramework.log",
        start_at_eof=False,
        checkpoint_path=sfw_cp_path,
    )

    worker = spawn_worker(worker_path)
    kcd_tailer.poll_lines()
    print("SUPERVISOR_READY (resilient lifecycle active; Ctrl+C to stop)", flush=True)
    request_id = 0
    last_depot_scan = 0.0
    last_status_line = ""
    game_dir = kcd_log.parent if kcd_log.parent.is_dir() else GAME_DEFAULT
    _ensure_sfw_flush_asi(game_dir)

    def _write_game_dl_status(dl_lang: str, pct: float, gib_txt: str, ctx: dict | None = None) -> None:
        nonlocal last_status_line
        try:
            from journal_store import get_active_game_voice_lang
            vp = _cached_voice_pack_status(game_dir)
            inst_csv = ",".join(sorted(k for k, v in vp.items() if v.get("installed")))
            active_voice = get_active_game_voice_lang(game_dir)
            c = ctx or db.get_active_context()
            p_id = str(c.get("profile_id") or "default")
            pt_id = str(c.get("playthrough_id") or "pt_default_1")
            h_gen = int(c.get("history_generation") or 1)
            p_name = str(c.get("profile_name") or "Default").replace("\\", "\\\\").replace('"', '\\"')
            p_cnt = len(db.get_events(p_id, pt_id))
            amb_on = 1 if load_capture_settings(db_path.parent).get("record_ambient") else 0
            line = f"lang={dl_lang}|pct={pct:.1f}|gib={gib_txt}|installed={inst_csv}|active={active_voice}|pid={p_id}|ptid={pt_id}|gen={h_gen}|pcnt={p_cnt}|amb={amb_on}"
            if line == last_status_line:
                return
            last_status_line = line
            if (game_dir / "Localization").is_dir():
                lua_body = (
                    f'LJ_DL_STATUS = {{ lang = "{dl_lang}", pct = {pct:.1f}, '
                    f'gib = "{gib_txt}", installed = "{inst_csv}", active = "{active_voice}", '
                    f'profile_id = "{p_id}", playthrough_id = "{pt_id}", history_generation = {h_gen}, '
                    f'profile_name = "{p_name}", profile_count = {p_cnt}, ambient_on = {amb_on} }}\n'
                )
                for rel in (
                    "Data/Scripts/lj_dl_status.lua",
                    "Mods/lj_uiprobe/Data/Scripts/lj_dl_status.lua",
                ):
                    target = game_dir / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    tmp = target.with_suffix(".tmp")
                    tmp.write_text(lua_body, encoding="utf-8")
                    os.replace(tmp, target)
        except OSError:
            pass

    def _lua_q(val: object) -> str:
        s = str(val or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ")
        return f'"{s}"'

    _dur_cache: dict[tuple[str, str], int] = {}
    _pak_index_cache: dict[str, dict[str, tuple[Path, str]]] = {}

    def _get_lang_pak_index(lang_folder: str) -> dict[str, tuple[Path, str]]:
        if lang_folder in _pak_index_cache:
            return _pak_index_cache[lang_folder]
        idx_map: dict[str, tuple[Path, str]] = {}
        try:
            import zipfile as _zipfile
            loc_dir = game_dir / "Localization"
            if loc_dir.is_dir():
                paks = sorted(loc_dir.glob(f"{lang_folder}-part*.pak"))
                ipl = loc_dir / f"IPL_{lang_folder}.pak"
                if ipl.is_file():
                    paks.append(ipl)
                for pak_p in paks:
                    with _zipfile.ZipFile(pak_p) as zf:
                        for name in zf.namelist():
                            cf = name.casefold()
                            if cf not in idx_map:
                                idx_map[cf] = (pak_p, name)
        except Exception:
            pass
        _pak_index_cache[lang_folder] = idx_map
        return idx_map

    def _probe_voice_dur_ms(voice_path: str, lang_folder: str) -> int:
        vp = str(voice_path or "").strip()
        if not vp:
            return 0
        ck = (vp, lang_folder)
        if ck in _dur_cache:
            return _dur_cache[ck]
        dur_ms = 0
        try:
            import io as _io
            import zipfile as _zipfile
            import soundfile as _sf

            rel = vp.replace("\\", "/")
            idx = rel.lower().find("localization/")
            if idx >= 0:
                rel = rel[idx + len("localization/"):]
            if not rel.lower().endswith(".ogg"):
                rel = f"{rel}.ogg"
            cf = rel.casefold()
            hit = _get_lang_pak_index(lang_folder).get(cf)
            if hit is not None:
                pak_p, orig_name = hit
                with _zipfile.ZipFile(pak_p) as zf:
                    info = _sf.info(_io.BytesIO(zf.read(orig_name)))
                    dur_ms = max(200, int(round(info.duration * 1000)))
        except Exception:
            dur_ms = 0
        _dur_cache[ck] = dur_ms
        return dur_ms

    def _write_live_events_lua(ev_list: list[dict]) -> None:
        try:
            if not (game_dir / "Localization").is_dir():
                return
            convs = [e for e in ev_list if e.get("source_kind") == "conversation"][-125:]
            recent = ev_list[-250:]
            by_uid: dict[int, dict] = {}
            for ev in convs + recent:
                seq = int(ev.get("sequence_in_profile") or ev.get("sequence_in_log") or 0)
                if seq > 0:
                    by_uid[seq] = ev
            rows = []
            for seq in sorted(by_uid):
                ev = by_uid[seq]
                tr = ev.get("translations") or {}
                vp = str(ev.get("voice_path") or "")
                cs_dur = int(ev.get("cs_dur_ms") or 0) or _dur_cache.get((vp, "czech"), 0)
                en_dur = int(ev.get("en_dur_ms") or 0) or _dur_cache.get((vp, "english"), 0)
                def _t(xml_name: str) -> str:
                    vals = tr.get(xml_name) or []
                    return vals[0] if isinstance(vals, list) and vals else str(vals or "")
                rows.append(
                    "  { "
                    f"seq = {seq}, "
                    f"time = {_lua_q(ev.get('world_datetime', ''))}, "
                    f"game_time = {_lua_q(ev.get('game_time', 'Игра: сессия'))}, "
                    f"speaker_ru = {_lua_q(ev.get('speaker_ru', ''))}, "
                    f"speaker_en = {_lua_q(ev.get('speaker_en', ''))}, "
                    f"speaker_cs = {_lua_q(ev.get('speaker_cs', ''))}, "
                    f"speaker_pl = {_lua_q(ev.get('speaker_pl', ''))}, "
                    f"role = {_lua_q(ev.get('role', 'npc'))}, "
                    f"source_kind = {_lua_q(ev.get('source_kind', 'conversation'))}, "
                    f"confidence = {_lua_q(ev.get('grouping_confidence', 'inferred'))}, "
                    f"key = {_lua_q(ev.get('text_key', ''))}, "
                    f"cs_dur_ms = {cs_dur}, "
                    f"en_dur_ms = {en_dur}, "
                    f"ru = {_lua_q(_t('Russian'))}, "
                    f"cs = {_lua_q(_t('Czech'))}, "
                    f"en = {_lua_q(_t('English'))}, "
                    f"pl = {_lua_q(_t('Polish'))}, "
                    f"fr = {_lua_q(_t('French'))}, "
                    f"de = {_lua_q(_t('German'))}, "
                    f"ja = {_lua_q(_t('Japanese'))}, "
                    f"es = {_lua_q(_t('Spanish'))}"
                    " }"
                )
            body = "LJ_LIVE_EVENTS = {\n" + ",\n".join(rows) + "\n}\n"
            for rel in ("Data/Scripts/lj_live_events.lua", "Mods/lj_uiprobe/Data/Scripts/lj_live_events.lua"):
                target = game_dir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                tmp = target.with_suffix(".tmp")
                tmp.write_text(body, encoding="utf-8")
                os.replace(tmp, target)
            sync_game_lua_state(db, game_dir)
        except OSError:
            pass

    active_records_path = db_path.parent / "active_records.jsonl"

    def _write_active_records_jsonl(ev_list: list[dict], ctx: dict) -> Path:
        import json as _json
        lines = []
        for ev in ev_list:
            seq_p = int(ev.get("sequence_in_profile") or ev.get("sequence_in_log") or 0)
            row = {
                "sequence_in_log": seq_p,
                "sequence_in_profile": seq_p,
                "event_uid": ev.get("event_uid", ""),
                "profile_id": ev.get("profile_id") or ctx.get("profile_id", ""),
                "playthrough_id": ev.get("playthrough_id") or ctx.get("playthrough_id", ""),
                "voice_path": ev.get("voice_path", ""),
                "text_key": ev.get("text_key", ""),
                "translations": ev.get("translations") or {},
                "voice_candidates": {},
            }
            lines.append(_json.dumps(row, ensure_ascii=False))
        tmp = active_records_path.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        for _attempt in range(4):
            try:
                os.replace(tmp, active_records_path)
                break
            except OSError:
                time.sleep(0.02)
        return active_records_path

    initial_events = db.get_events(last_ctx["profile_id"], last_ctx["playthrough_id"])
    _write_active_records_jsonl(initial_events, last_ctx)
    _write_game_dl_status("none", 0.0, "", ctx=last_ctx)
    _write_live_events_lua(initial_events)

    try:
        while True:
            if stop_event is not None and stop_event.is_set():
                break

            now_m = time.monotonic()
            if now_m - last_depot_scan >= 1.5:
                last_depot_scan = now_m
                cur_ctx = db.get_active_context()
                if (
                    cur_ctx["profile_id"],
                    cur_ctx["playthrough_id"],
                    cur_ctx.get("history_generation", 1),
                ) != (
                    last_ctx["profile_id"],
                    last_ctx["playthrough_id"],
                    last_ctx.get("history_generation", 1),
                ):
                    last_ctx = cur_ctx
                    prof_events = db.get_events(cur_ctx["profile_id"], cur_ctx["playthrough_id"])
                    _write_active_records_jsonl(prof_events, cur_ctx)
                    _write_live_events_lua(prof_events)
                    _write_game_dl_status("none", 0.0, "", ctx=cur_ctx)
                    print(
                        f"SUPERVISOR_PROFILE_SWITCHED profile={cur_ctx['profile_id']} playthrough={cur_ctx['playthrough_id']} gen={cur_ctx.get('history_generation', 1)}",
                        flush=True,
                    )
                ready_depots = detect_ready_steam_depots(game_dir=game_dir)
                dps = get_depot_download_progress(game_dir=game_dir)
                if dps:
                    dp = dps[0]
                    filled = int(dp["pct"] // 5)
                    bar = "#" * filled + "-" * (20 - filled)
                    gib_txt = f"{dp['gib']}/{dp['expected_gib']} GiB"
                    _write_game_dl_status(dp["lang"], dp["pct"], gib_txt)
                    print(
                        f"STEAM_DOWNLOAD [{bar}] {dp['pct']}% ({gib_txt}) lang={dp['lang']}",
                        flush=True,
                    )
                elif ready_depots:
                    _write_game_dl_status("none", 100.0, "")
                else:
                    _write_game_dl_status("none", 0.0, "")

            if worker.poll() is not None:
                print(f"SUPERVISOR_WORKER_EXITED code={worker.returncode}; restarting", flush=True)
                worker = spawn_worker(worker_path)

            # 1. Ingest live SpeakLog events: durable SQLite commit BEFORE history/checkpoint
            t_read0 = time.perf_counter()
            sfw_lines = sfw_tailer.poll_lines()
            t_read_ms = (time.perf_counter() - t_read0) * 1000.0
            if sfw_lines:
                import sqlite3 as _sqlite3
                import uuid as _uuid

                cur_ctx = db.get_active_context()
                cfg = load_capture_settings(db_path.parent)
                amb_keys = None
                if cfg["record_ambient"] and cfg["dedup_ambient"]:
                    amb_keys = {
                        str(e.get("text_key") or "")
                        for e in db.get_events(cur_ctx["profile_id"], cur_ctx["playthrough_id"])
                        if (e.get("role") == "ambient" or e.get("source_kind") == "ambient_npc") and e.get("text_key")
                    }
                t_parse0 = time.perf_counter()
                added = store.ingest_speaklog_lines(
                    sfw_lines,
                    record_ambient=cfg["record_ambient"],
                    dedup_ambient=cfg["dedup_ambient"],
                    existing_ambient_keys=amb_keys,
                    persist_history=False,
                )
                t_parse_ms = (time.perf_counter() - t_parse0) * 1000.0
                if added:
                    t_db0 = time.perf_counter()
                    db_ok = True
                    try:
                        for ev in added:
                            if not ev.get("event_uid"):
                                ev["event_uid"] = f"ev_{_uuid.uuid4().hex[:12]}"
                            try:
                                db.append_event(ev, profile_id=cur_ctx["profile_id"], playthrough_id=cur_ctx["playthrough_id"])
                            except _sqlite3.IntegrityError:
                                db.quarantine_event(ev, cur_ctx["profile_id"], cur_ctx["playthrough_id"], "target_profile_missing")
                    except _sqlite3.Error:
                        db_ok = False
                    t_db_ms = (time.perf_counter() - t_db0) * 1000.0

                    if not db_ok:
                        store.rollback_ingested(added)
                    else:
                        last_ctx = cur_ctx
                        store.commit_ingested(added)
                        sfw_tailer.save_checkpoint()
                        t_exp0 = time.perf_counter()
                        prof_events = db.get_events(cur_ctx["profile_id"], cur_ctx["playthrough_id"])
                        _write_active_records_jsonl(prof_events, cur_ctx)
                        _write_live_events_lua(prof_events)
                        _write_game_dl_status("none", 0.0, "", ctx=cur_ctx)
                        t_exp_ms = (time.perf_counter() - t_exp0) * 1000.0
                        print(
                            f"SUPERVISOR_INGESTED_SPEAKLOG count={len(added)} total_history={len(store.events)} "
                            f"profile={cur_ctx['profile_id']} profile_events={len(prof_events)} "
                            f"read_ms={t_read_ms:.1f} parse_ms={t_parse_ms:.1f} db_ms={t_db_ms:.1f} export_ms={t_exp_ms:.1f}",
                            flush=True,
                        )

            # 2. Dispatch UI / audio / clipboard / vocabulary markers from kcd.log
            kcd_lines = kcd_tailer.poll_lines()
            for line_text in kcd_lines:
                request_id = log_bridge.dispatch_bridge_line(
                    line_text, worker, request_id, records_path=active_records_path
                )
            if kcd_lines:
                cur_ctx = db.get_active_context()
                if (
                    cur_ctx["profile_id"],
                    cur_ctx["playthrough_id"],
                    cur_ctx.get("history_generation", 1),
                ) != (
                    last_ctx["profile_id"],
                    last_ctx["playthrough_id"],
                    last_ctx.get("history_generation", 1),
                ):
                    last_ctx = cur_ctx
                    prof_events = db.get_events(cur_ctx["profile_id"], cur_ctx["playthrough_id"])
                    _write_active_records_jsonl(prof_events, cur_ctx)
                    _write_live_events_lua(prof_events)
                    _write_game_dl_status("none", 0.0, "", ctx=cur_ctx)

            time.sleep(poll)
    finally:
        kcd_tailer.close()
        sfw_tailer.close()
        if worker.poll() is None:
            try:
                log_bridge.command(worker, {"command": "quit"})
                worker.wait(timeout=5)
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
                worker.terminate()
                worker.wait(timeout=5)
        for pipe in (worker.stdin, worker.stdout):
            if pipe is not None:
                try:
                    pipe.close()
                except OSError:
                    pass
        try:
            if pid_file.is_file() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink()
        except OSError:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kcd-log", type=Path, default=KCD_LOG_DEFAULT)
    parser.add_argument("--sfw-log", type=Path, default=SFW_LOG_DEFAULT)
    parser.add_argument("--worker", type=Path, default=WORKER_DEFAULT)
    parser.add_argument("--history", type=Path, default=HISTORY_PATH)
    parser.add_argument("--poll", type=float, default=0.1)
    args = parser.parse_args()
    try:
        run_supervisor(
            kcd_log=args.kcd_log,
            sfw_log=args.sfw_log,
            worker_path=args.worker,
            history_path=args.history,
            poll=args.poll,
        )
    except KeyboardInterrupt:
        print("\nSUPERVISOR_STOPPED", flush=True)
    except Exception:
        import traceback
        traceback.print_exc()
        if sys.stderr is not None:
            sys.stderr.flush()
        raise


if __name__ == "__main__":
    main()
