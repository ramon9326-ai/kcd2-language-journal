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
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
TOOLS_DIR = ROOT / "tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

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
from speaklog_capture import SpeakLogCapture  # noqa: E402
from capture_trace import TRACE_DIR, emit as trace_capture  # noqa: E402

KCD_LOG_DEFAULT = GAME_DEFAULT / "kcd.log"
PID_FILE_DEFAULT = STORAGE_DIR / "supervisor.pid"
WORKER_DEFAULT = TOOLS_DIR / "audio_worker.py"
SUPERVISOR_LOG_DEFAULT = STORAGE_DIR / "supervisor.log"


def _ensure_stdio_for_pythonw(log_path: Path | None = None) -> None:
    """When launched via pythonw.exe or --windowed EXE, redirect None stdout/stderr to supervisor.log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    target_log = log_path
    if target_log is None:
        for i, arg in enumerate(sys.argv[1:], start=1):
            if arg == "--data-dir" and i + 1 < len(sys.argv):
                target_log = Path(sys.argv[i + 1]) / "supervisor.log"
                break
            if arg.startswith("--data-dir="):
                target_log = Path(arg.split("=", 1)[1]) / "supervisor.log"
                break
    if target_log is None:
        target_log = SUPERVISOR_LOG_DEFAULT
    target_log.parent.mkdir(parents=True, exist_ok=True)
    log_fh = open(target_log, "a", encoding="utf-8", buffering=1)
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


def _safe_atomic_write_text(target: Path, content: str, *, retries: int = 6) -> bool:
    """Atomically write text using a unique temp file and retry on transient Windows locks."""
    import uuid as _uuid

    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.{os.getpid()}.{_uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_text(content, encoding="utf-8")
        for attempt in range(retries):
            try:
                os.replace(tmp, target)
                return True
            except OSError as exc:
                if attempt + 1 >= retries:
                    print(f"SUPERVISOR_WRITE_WARN path={target} err={exc}", flush=True)
                    return False
                time.sleep(0.02 * (attempt + 1))
    except OSError as exc:
        print(f"SUPERVISOR_WRITE_WARN path={target} err={exc}", flush=True)
        return False
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass
    return False


def _deterministic_event_uid(prefix: str, profile_id: str, playthrough_id: str, raw_line: str) -> str:
    """Derive a stable event_uid so crashed/retried batches deduplicate cleanly via INSERT OR IGNORE."""
    digest = hashlib.sha1(f"{profile_id}|{playthrough_id}|{raw_line}".encode("utf-8")).hexdigest()[:12]
    return f"{prefix}_{digest}"


def flush_event_batch(
    db,
    events: list[dict],
    ctx: dict,
    *,
    link_choices: bool = False,
    label: str = "sfw",
) -> tuple[list[dict], list[dict]]:
    """Commit a batch of events to SQLite, returning (done_events, remaining_on_transient_error)."""
    import sqlite3 as _sqlite3
    import uuid as _uuid

    done: list[dict] = []
    prefix = "ch" if label == "choice" else "ev"
    for idx, ev in enumerate(events):
        if not ev.get("event_uid"):
            raw = str(ev.get("raw") or "")
            if raw:
                ev["event_uid"] = _deterministic_event_uid(prefix, ctx["profile_id"], ctx["playthrough_id"], raw)
            else:
                ev["event_uid"] = f"{prefix}_{_uuid.uuid4().hex[:12]}"
        try:
            receipt = db.append_event(
                ev,
                profile_id=ctx["profile_id"],
                playthrough_id=ctx["playthrough_id"],
                session_id=ctx["session_id"],
            )
            inserted = not isinstance(receipt, dict) or receipt.get("inserted", True)
            if label == "sfw" and TRACE_DIR:
                trace_capture("supervisor", [{
                    "kind": "sqlite_commit" if inserted else "sqlite_replay",
                    "event_uid": ev["event_uid"], "observed_ns": time.perf_counter_ns(),
                }])
            if inserted and link_choices and ev.get("source_kind") == "conversation":
                db.link_pending_choice_to_event(ev["event_uid"], ctx["profile_id"], ctx["playthrough_id"])
            done.append(ev)
        except _sqlite3.IntegrityError:
            db.quarantine_event(ev, ctx["profile_id"], ctx["playthrough_id"], "target_profile_missing")
            done.append(ev)
        except _sqlite3.Error as exc:
            print(
                f"SUPERVISOR_DB_RETRY_DEFERRED label={label} remaining={len(events) - idx} err={exc}",
                flush=True,
            )
            return done, list(events[idx:])
    return done, []


def ingest_voice_batch(cursor, store, db, context, record_ambient, target_langs):
    """Read/stage one batch, then advance the cursor after its durable commit."""
    batch = cursor.poll(context, record_ambient)
    if batch is None:
        return None
    if TRACE_DIR:
        trace_capture("supervisor", [
            {"kind": "supervisor_read", "event_uid": uid, "observed_ns": batch.read_ns,
             "offset": offset, "raw": raw, "session_id": batch.context["session_id"]}
            for uid, offset, raw in zip(batch.uids, batch.offsets, batch.lines) if "SpeakLog:" in raw
        ])
    parse_started = time.perf_counter()
    added = store.ingest_speaklog_lines(
        batch.lines, record_ambient=batch.record_ambient, persist_history=False,
        target_langs=target_langs(batch.context["profile_id"]), capture_uids=batch.uids,
    )
    parse_ms = (time.perf_counter() - parse_started) * 1000
    db_started = time.perf_counter()
    try:
        done, remaining = flush_event_batch(db, added, batch.context, link_choices=True, label="sfw")
    except Exception:
        store.rollback_ingested(added)
        raise
    # Roll back staged, uncommitted rows before append_history can write a
    # complete mirror during its first write.
    store.rollback_ingested(remaining)
    try:
        store.commit_ingested(done)
    except OSError:
        store.rollback_ingested(done)
        store._partial_history = True
        raise
    if not remaining:
        cursor.acknowledge()
    db_ms = (time.perf_counter() - db_started) * 1000
    return done, batch.context, batch.read_ms, parse_ms, db_ms


def ingest_missed_subtitle_fallbacks(
    pending_subs: list[dict],
    store: JournalStore,
    db: JournalDatabase,
    target_langs_fn,
    *,
    now_mono: float | None = None,
    delay_seconds: float = 1.5,
) -> int:
    """Persist NPC/hero subtitle lines missed by SpeakLog after a short grace window."""
    if not pending_subs or not store.game_dir:
        return 0
    now = time.monotonic() if now_mono is None else now_mono
    loc_dir = store.game_dir / "Localization"
    if not loc_dir.is_dir():
        return 0
    added = 0
    still_pending: list[dict] = []
    for item in pending_subs:
        if (now - float(item["mono"])) < delay_seconds:
            still_pending.append(item)
            continue
        ctx = item["ctx"]
        key = item["key"]
        is_pl = bool(item["is_player"])
        spk_resolved = item["spk_resolved"]
        if is_pl:
            # Hero lines are normally captured by SpeakLog; only fallback if really absent
            pass
        # Check if SpeakLog already captured this same key within 15s (never drop real repeats minutes later)
        recent = db.get_events(ctx["profile_id"], ctx["playthrough_id"])[-20:]
        ts_raw = str(item.get("ts") or "")
        world_dt = ts_raw[:19]
        item_dt = None
        try:
            from datetime import datetime as _dt
            item_dt = _dt.strptime(ts_raw[:19], "%Y-%m-%d %H:%M:%S")
            world_dt = item_dt.strftime("%d.%m.%Y %H:%M:%S")
        except ValueError:
            item_dt = None

        def _parse_ev_dt(ev_row: dict):
            try:
                from datetime import datetime as _dt
                return _dt.strptime(str(ev_row.get("world_datetime") or "")[:19], "%d.%m.%Y %H:%M:%S")
            except ValueError:
                return None

        dup_recent = False
        for e in recent:
            if str(e.get("text_key") or "").strip().lower() != key.lower():
                continue
            edt = _parse_ev_dt(e)
            if item_dt is None or edt is None or abs((item_dt - edt).total_seconds()) <= 15.0:
                dup_recent = True
                break
        if dup_recent:
            continue
        langs = target_langs_fn(ctx["profile_id"]) or ("Russian", "Czech", "English")
        translations: dict[str, list[str]] = {}
        for lang in langs:
            idx = store._get_xml_dialog_index(loc_dir, lang)
            vals = idx.get(key)
            if vals:
                translations[lang] = list(vals[:1])
        if not translations:
            continue
        k_low = key.lower()
        is_callout = (not is_pl) and k_low.startswith(("jimb_", "pozd_jimbo_"))
        is_dialogue = k_low.startswith(("ph_j_", "jind_event_pra_", "rozh_")) or "_pra_" in k_low or "_rozh_" in k_low
        if not is_dialogue and not is_callout:
            # Only fallback-capture when an active dialogue/choice happened recently (<= 20s)
            has_recent_dlg = False
            for e in recent[-6:]:
                if e.get("source_kind") not in ("player_choice", "conversation"):
                    continue
                edt = _parse_ev_dt(e)
                if item_dt is None or edt is None or abs((item_dt - edt).total_seconds()) <= 20.0:
                    has_recent_dlg = True
                    break
            if not has_recent_dlg:
                continue
        if isinstance(spk_resolved, dict):
            ru_n = spk_resolved.get("ru") or "NPC"
            en_n = spk_resolved.get("en") or ru_n
            cs_n = spk_resolved.get("cs") or en_n
            pl_n = spk_resolved.get("pl") or en_n
        else:
            ru_n = en_n = cs_n = pl_n = str(spk_resolved or "NPC")
        import hashlib as _hs
        uid = "sub_" + _hs.sha1(f"{ts_raw}|{key}|{en_n}".encode("utf-8", errors="ignore")).hexdigest()[:24]
        ev = {
            "event_uid": uid,
            "world_datetime": world_dt,
            "game_time": "Субтитры (резерв)",
            "voice_path": "",
            "text_key": key,
            "role": "protagonist" if is_pl else "npc",
            "source_kind": "quick_interaction" if is_callout else "conversation",
            "interaction_type": "quick_interaction" if is_callout else "dialogue_speech",
            "grouping_confidence": "inferred",
            "scene_group": "pranyr" if ("_pra_" in k_low or k_low.startswith("ph_j_")) else "world",
            "speaker_id": "hero:henry" if is_pl else f"npc:{en_n.strip().casefold()}",
            "speaker_ru": "Генри (Герой)" if is_pl else f"NPC ({ru_n})",
            "speaker_en": "Henry (Protagonist)" if is_pl else f"NPC ({en_n})",
            "speaker_cs": "Jindřich (Hrdina)" if is_pl else f"NPC ({cs_n})",
            "speaker_pl": "Henryk (Bohater)" if is_pl else f"NPC ({pl_n})",
            "speaker_confidence": "confirmed",
            "speaker_origin": "subtitle_fallback",
            "translations": translations,
        }
        try:
            if db.append_event(ev, profile_id=ctx["profile_id"], playthrough_id=ctx["playthrough_id"], session_id=ctx.get("session_id")):
                added += 1
        except Exception:
            # Retain on transient DB errors (e.g. sqlite3.OperationalError: locked) for next tick retry
            still_pending.append(item)
    pending_subs[:] = still_pending
    return added


def ingest_choice_batch(cursor, store, db, context, target_langs):
    """Read/stage one dialogue-choice batch with generation+offset UIDs, then acknowledge after durable commit."""
    batch = cursor.poll(context, False)
    if batch is None:
        return None
    parsed_choices: list[dict] = []
    for cl, uid in zip(batch.lines, batch.uids):
        try:
            payload = json.loads(cl)
        except (ValueError, TypeError) as exc:
            print(f"SUPERVISOR_CHOICE_INVALID uid={uid} reason=invalid_json err={exc}", flush=True)
            db.quarantine_event({"event_uid": uid, "source_kind": "player_choice", "raw": cl},
                                batch.context["profile_id"], batch.context["playthrough_id"], "invalid_choice_json")
            continue
        if not isinstance(payload, dict):
            print(f"SUPERVISOR_CHOICE_INVALID uid={uid} reason=non_dict_payload", flush=True)
            db.quarantine_event({"event_uid": uid, "source_kind": "player_choice", "raw": cl},
                                batch.context["profile_id"], batch.context["playthrough_id"], "invalid_choice_payload")
            continue
        opts = payload.get("options")
        if not isinstance(opts, list) or not opts:
            print(f"SUPERVISOR_CHOICE_INVALID uid={uid} reason=empty_options", flush=True)
            db.quarantine_event({"event_uid": uid, "source_kind": "player_choice", "raw": cl, "payload": payload},
                                batch.context["profile_id"], batch.context["playthrough_id"], "invalid_choice_options")
            continue
        raw_idx = payload.get("selected_idx")
        if raw_idx is None:
            sel_idx = 0
        elif isinstance(raw_idx, bool) or not isinstance(raw_idx, int):
            print(f"SUPERVISOR_CHOICE_INVALID uid={uid} reason=non_int_selected_idx val={raw_idx!r}", flush=True)
            db.quarantine_event({"event_uid": uid, "source_kind": "player_choice", "raw": cl, "payload": payload},
                                batch.context["profile_id"], batch.context["playthrough_id"], "invalid_choice_selected_idx")
            continue
        else:
            sel_idx = raw_idx
        if not (0 <= sel_idx < len(opts)):
            print(f"SUPERVISOR_CHOICE_INVALID uid={uid} reason=selected_idx_out_of_range idx={sel_idx} n={len(opts)}", flush=True)
            db.quarantine_event({"event_uid": uid, "source_kind": "player_choice", "raw": cl, "payload": payload},
                                batch.context["profile_id"], batch.context["playthrough_id"], "invalid_choice_selected_idx")
            continue
        ts_raw = str(payload.get("ts") or "")
        world_dt = ts_raw[:19]
        try:
            from datetime import datetime as _dt
            world_dt = _dt.strptime(ts_raw[:19], "%Y-%m-%d %H:%M:%S").strftime("%d.%m.%Y %H:%M:%S")
        except ValueError:
            pass
        tkey, sel_tr, resolved_opts = store.resolve_choice_options(
            [str(o) for o in opts],
            sel_idx,
            game_lang_xml=None,
            target_langs=target_langs(batch.context["profile_id"]),
        )
        ch_status = str(payload.get("status") or "").strip().lower()
        is_confirmed = payload.get("confirmed") is True or ch_status == "confirmed"
        if ch_status == "cancelled":
            ch_conf = "cancelled"
        elif is_confirmed:
            ch_conf = "confirmed"
        else:
            ch_conf = "uncertain"
        parsed_choices.append({
            "event_uid": uid,
            "world_datetime": world_dt,
            "game_time": "Выбор диалога",
            "voice_path": "",
            "text_key": tkey,
            "role": "protagonist",
            "source_kind": "player_choice",
            "interaction_type": "player_choice",
            "grouping_confidence": ch_conf,
            "scene_group": "world",
            "speaker_ru": "Генри (Выбор)",
            "speaker_en": "Henry (Choice)",
            "speaker_cs": "Jindřich (Volba)",
            "speaker_pl": "Henryk (Wybór)",
            "speaker_id": "hero:henry",
            "speaker_confidence": "confirmed",
            "speaker_origin": "ui_dialog_choice",
            "translations": sel_tr,
            "choice_options": resolved_opts,
            "raw": cl,
        })
    done, remaining = flush_event_batch(db, parsed_choices, batch.context, link_choices=False, label="choice")
    if not remaining:
        cursor.acknowledge()
    return done, remaining, batch.context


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
        return {"pid": int(pid), "exe": "", "create_time_100ns": 0}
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


def _resolve_component_file(name: str, dev_rel: Path) -> Path | None:
    exe_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else ROOT
    for cand in (
        exe_dir / "game_components" / name,
        ROOT / "game_components" / name,
        ROOT / dev_rel,
    ):
        if cand.is_file():
            return cand
    return None


def _ensure_sfw_flush_asi(game_dir: Path | None) -> None:
    """Ensure lj_sfw_flush.asi is deployed next to KCD2_SoundFramework.asi when ASI loader is present."""
    if not game_dir:
        return
    src = _resolve_component_file("lj_sfw_flush.asi", Path("native_sfw_flush") / "lj_sfw_flush.asi")
    if src is None:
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


def sync_ui_mode_marker(game_dir: Path | None, ui_mode: str) -> None:
    """Publish LJ_UI_MODE Lua marker so Scaleform Home binding yields cleanly to Desktop Overlay."""
    if not game_dir or not (Path(game_dir) / "Localization").is_dir():
        return
    norm = "classic_scaleform" if str(ui_mode).strip().lower() == "classic_scaleform" else "desktop_overlay"
    body = f'LJ_UI_MODE = "{norm}"\n'
    for rel in ("Data/Scripts/lj_ui_mode.lua", "Mods/lj_uiprobe/Data/Scripts/lj_ui_mode.lua"):
        _write_if_changed(Path(game_dir) / rel, body)


_GAME_SYNC_WRITE_LOCK = threading.Lock()
_GAME_SYNC_HASHES: dict[str, tuple[str, int, int]] = {}


def _write_if_changed(target: Path, content: str) -> bool:
    """Atomically write target when content or on-disk metadata changed; returns False on write failure."""
    target = Path(target)
    key = str(target)
    digest = hashlib.sha1(content.encode("utf-8")).hexdigest()
    with _GAME_SYNC_WRITE_LOCK:
        cached = _GAME_SYNC_HASHES.get(key)
        if cached is not None and cached[0] == digest:
            try:
                st = target.stat()
                if (st.st_mtime_ns, st.st_size) == (cached[1], cached[2]):
                    return True
            except OSError:
                pass
        if not _safe_atomic_write_text(target, content):
            _GAME_SYNC_HASHES.pop(key, None)
            return False
        try:
            st = target.stat()
            _GAME_SYNC_HASHES[key] = (digest, st.st_mtime_ns, st.st_size)
        except OSError:
            _GAME_SYNC_HASHES.pop(key, None)
        return True


class GameSyncScheduler:
    """Coalescing background publisher with bounded exponential backoff retry on failure."""

    def __init__(self, sync_fn, *, initial_backoff: float = 0.1, max_backoff: float = 2.0) -> None:
        self._sync_fn = sync_fn
        self._initial_backoff = initial_backoff
        self._max_backoff = max_backoff
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._stop = threading.Event()
        self._pending = False
        self.failures = 0
        self.consecutive_failures = 0
        self.successes = 0
        self.last_error: str | None = None
        self._thread = threading.Thread(target=self._run, name="kcdlj-game-sync", daemon=True)
        self._thread.start()

    def schedule(self) -> None:
        with self._lock:
            self._pending = True
        self._event.set()

    def _run(self) -> None:
        while not self._stop.is_set():
            self._event.wait(timeout=0.5)
            self._event.clear()
            while not self._stop.is_set():
                with self._lock:
                    if not self._pending:
                        break
                    self._pending = False
                ok = False
                err_msg: str | None = None
                try:
                    ok = bool(self._sync_fn())
                except Exception as exc:
                    err_msg = str(exc)
                    ok = False
                if ok:
                    self.successes += 1
                    self.consecutive_failures = 0
                    self.last_error = None
                else:
                    self.failures += 1
                    self.consecutive_failures += 1
                    self.last_error = err_msg or "sync_game_lua_state_returned_false"
                    print(
                        f"SUPERVISOR_GAME_SYNC_RETRY attempt={self.consecutive_failures} err={self.last_error}",
                        flush=True,
                    )
                    with self._lock:
                        self._pending = True
                    delay = min(
                        self._max_backoff,
                        self._initial_backoff * (2 ** min(self.consecutive_failures - 1, 5)),
                    )
                    self._stop.wait(delay)

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        self._event.set()
        self._thread.join(timeout=timeout)


def sync_game_lua_state(
    db: JournalDatabase,
    game_dir: Path | None,
    dl_lang: str = "none",
    pct: float = 0.0,
    gib_txt: str = "",
    *,
    ev_list: list[dict] | None = None,
    ctx: dict | None = None,
    groups: list[dict] | None = None,
    profiles: list[dict] | None = None,
) -> bool:
    """Write lj_dl_status.lua and lj_live_events.lua directly from SQLite state for instant Desktop <-> Game sync."""
    if not game_dir or not (game_dir / "Localization").is_dir():
        return False
    try:
        cap_cfg = load_capture_settings(db.db_path.parent)
        if str(cap_cfg.get("ui_mode") or "desktop_overlay").strip().lower() == "desktop_overlay":
            return True
        from journal_store import get_active_game_voice_lang

        def _lua_q(val: object) -> str:
            s = str(val or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ")
            return f'"{s}"'

        vp = _cached_voice_pack_status(game_dir)
        inst_csv = ",".join(sorted(k for k, v in vp.items() if v.get("installed")))
        active_voice = get_active_game_voice_lang(game_dir)
        c = ctx if ctx is not None else db.get_active_context()
        p_id = str(c.get("profile_id") or "default")
        pt_id = str(c.get("playthrough_id") or "pt_default_1")
        h_gen = int(c.get("history_generation") or 1)
        p_name = str(c.get("profile_name") or "Default").replace("\\", "\\\\").replace('"', '\\"')
        ev_list = ev_list if ev_list is not None else db.get_events(p_id, pt_id)
        p_cnt = len(ev_list)
        amb_on = 1 if load_capture_settings(db.db_path.parent).get("record_ambient") else 0
        seq_to_group: dict[int, dict] = {}
        try:
            grp_list = groups if groups is not None else db.get_conversation_groups(p_id, pt_id)
            for g in grp_list:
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
        ok = True
        for rel in ("Data/Scripts/lj_dl_status.lua", "Mods/lj_uiprobe/Data/Scripts/lj_dl_status.lua"):
            ok = _write_if_changed(game_dir / rel, status_body) and ok

        from urllib.parse import quote as _url_quote
        prof_list = profiles if profiles is not None else db.list_profiles()
        profs_str = "\x1e".join(
            f"{p['profile_id']}\x1f{p['name']}\x1f{p.get('event_count', 0)}\x1f{p.get('vocab_count', 0)}"
            for p in prof_list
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
            ok = _write_if_changed(game_dir / rel, lv_body) and ok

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
            ok = _write_if_changed(game_dir / rel, events_body) and ok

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
            ok = _write_if_changed(game_dir / rel, xml_body) and ok
        return ok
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
    isolated_capture: bool = False,
) -> None:
    if cleanup_stale:
        if not cleanup_stale_helpers(pid_file):
            print("SUPERVISOR_ALREADY_RUNNING", flush=True)
            return
    else:
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(str(os.getpid()), encoding="utf-8")
        _write_supervisor_meta(pid_file)

    resolved_gd = kcd_log.parent if kcd_log.parent.is_dir() else GAME_DEFAULT
    store = JournalStore(
        history_path=history_path,
        vocab_path=history_path.parent / "vocabulary.json",
        game_dir=resolved_gd,
    )
    db_path = (
        get_default_data_dir() / "journal.db"
        if history_path.resolve() == HISTORY_PATH.resolve()
        else history_path.parent / "journal.db"
    )
    db = JournalDatabase(db_path)
    legacy_vocab = history_path.parent / "vocabulary.json"
    if history_path.is_file() or legacy_vocab.is_file():
        db.migrate_legacy_storage(history_path, legacy_vocab)
    last_ctx = db.get_active_context()

    sfw_cp_path = history_path.parent / "sfw_checkpoint.json"
    kcd_tailer = ResilientLogTailer(kcd_log, label="kcd.log", start_at_eof=True)
    sfw_tailer = SpeakLogCapture(sfw_log, sfw_cp_path, start_at_eof=isolated_capture)

    hb_path = history_path.parent / "supervisor.heartbeat"

    def _touch_heartbeat() -> None:
        try:
            hb_path.write_text(f"{time.time():.3f}\n", encoding="utf-8")
        except OSError:
            pass

    store._heartbeat_cb = _touch_heartbeat
    _touch_heartbeat()
    def _is_desktop_overlay_mode() -> bool:
        return str(load_capture_settings(db_path.parent).get("ui_mode") or "desktop_overlay").strip().lower() == "desktop_overlay"

    last_ui_mode = "desktop_overlay" if _is_desktop_overlay_mode() else "classic_scaleform"
    worker = None if last_ui_mode == "desktop_overlay" else spawn_worker(worker_path, game_dir=resolved_gd, hb_path=hb_path)
    kcd_tailer.poll_lines()
    print("SUPERVISOR_READY (resilient lifecycle active; Ctrl+C to stop)", flush=True)
    request_id = 0
    last_depot_scan = 0.0
    last_heartbeat = 0.0
    last_status_line = ""
    game_dir = kcd_log.parent if kcd_log.parent.is_dir() else GAME_DEFAULT
    sync_ui_mode_marker(game_dir, last_ui_mode)
    if not isolated_capture:
        _ensure_sfw_flush_asi(game_dir)
    def _ensure_journal_bridge_asi() -> None:
        try:
            src_bridge = _resolve_component_file("KCD2_JournalBridge.asi", Path("tools") / "native_bridge" / "KCD2_JournalBridge.asi")
            dst_bridge = game_dir / "Bin" / "Win64MasterMasterSteamPGO" / "KCD2_JournalBridge.asi"
            if src_bridge is not None and src_bridge.is_file() and dst_bridge.parent.is_dir():
                if not dst_bridge.is_file() or src_bridge.stat().st_size != dst_bridge.stat().st_size or src_bridge.stat().st_mtime > dst_bridge.stat().st_mtime:
                    import shutil as _shutil
                    _shutil.copy2(src_bridge, dst_bridge)
        except OSError:
            pass

    if not isolated_capture and not getattr(sys, "frozen", False):
        _ensure_journal_bridge_asi()

    choice_log = game_dir / "Mods" / "lj_uiprobe" / "lj_dialog_choices.jsonl"
    choice_cp_path = history_path.parent / "choice_checkpoint.json"
    choice_tailer = SpeakLogCapture(
        choice_log,
        choice_cp_path,
        start_at_eof=False,
        uid_prefix="ch",
    )
    sub_log = game_dir / "Mods" / "lj_uiprobe" / "lj_subtitles.jsonl"
    sub_cp_path = history_path.parent / "subtitle_checkpoint.json"
    sub_tailer = ResilientLogTailer(
        sub_log,
        label="lj_subtitles.jsonl",
        start_at_eof=False,
        checkpoint_path=sub_cp_path,
    )
    recent_subtitles: list[tuple[str, str, bool]] = []
    pending_sub_lines: list[str] = []
    pending_sub_fallbacks: list[dict] = []

    def _write_game_dl_status(dl_lang: str, pct: float, gib_txt: str, ctx: dict | None = None) -> None:
        nonlocal last_status_line
        if _is_desktop_overlay_mode():
            return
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
                    _write_if_changed(game_dir / rel, lua_body)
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

    active_records_path = db_path.parent / "active_records.jsonl"

    def _write_active_records_jsonl(ev_list: list[dict], ctx: dict) -> Path:
        import json as _json
        lines = []
        seen_uids: set[str] = set()
        for ev in ev_list:
            seq_p = int(ev.get("sequence_in_profile") or ev.get("sequence_in_log") or 0)
            uid = str(ev.get("event_uid") or "")
            if uid:
                seen_uids.add(uid)
            row = {
                "sequence_in_log": seq_p,
                "sequence_in_profile": seq_p,
                "event_uid": uid,
                "profile_id": ev.get("profile_id") or ctx.get("profile_id", ""),
                "playthrough_id": ev.get("playthrough_id") or ctx.get("playthrough_id", ""),
                "voice_path": ev.get("voice_path", ""),
                "text_key": ev.get("text_key", ""),
                "translations": ev.get("translations") or {},
                "voice_candidates": {},
            }
            lines.append(_json.dumps(row, ensure_ascii=False))
        try:
            for card in db.get_vocabulary(ctx.get("profile_id")):
                uid = str(card.get("event_uid") or "")
                if not uid or uid in seen_uids:
                    continue
                seen_uids.add(uid)
                seq_p = int(card.get("sequence_in_profile") or 0)
                lines.append(_json.dumps({
                    "sequence_in_log": seq_p,
                    "sequence_in_profile": seq_p,
                    "event_uid": uid,
                    "profile_id": card.get("profile_id") or ctx.get("profile_id", ""),
                    "playthrough_id": ctx.get("playthrough_id", ""),
                    "voice_path": card.get("voice_path", ""),
                    "text_key": card.get("text_key", ""),
                    "translations": card.get("translations") or {},
                    "voice_candidates": {},
                }, ensure_ascii=False))
        except Exception:
            pass
        _safe_atomic_write_text(
            active_records_path,
            "\n".join(lines) + ("\n" if lines else ""),
        )
        return active_records_path

    def _active_xml_langs(pid: str) -> tuple[str, ...]:
        from journal_store import ALL_16_LANGS

        code_to_xml = {c: xml for c, _, xml, _, _ in ALL_16_LANGS}
        langs: list[str] = ["Russian", "Czech", "English"]
        try:
            for p in db.list_profiles(include_archived=True):
                if p.get("profile_id") == pid:
                    for fld in ("primary_lang", "lane1_lang", "lane2_lang", "ui_lang"):
                        xml = code_to_xml.get(str(p.get(fld) or "").lower())
                        if xml and xml not in langs:
                            langs.append(xml)
                    break
        except Exception:
            pass
        return tuple(langs)

    _sync_thread_db: dict[int, JournalDatabase] = {}

    def _run_game_sync() -> bool:
        tid = threading.get_ident()
        sync_db = _sync_thread_db.get(tid)
        if sync_db is None:
            sync_db = JournalDatabase(db_path)
            _sync_thread_db[tid] = sync_db
        return sync_game_lua_state(sync_db, game_dir)

    _game_sync_scheduler = GameSyncScheduler(_run_game_sync)

    def _schedule_game_sync() -> None:
        _game_sync_scheduler.schedule()

    initial_events = db.get_events(last_ctx["profile_id"], last_ctx["playthrough_id"])
    _write_active_records_jsonl(initial_events, last_ctx)
    _schedule_game_sync()

    stop_request = pid_file.with_name(f"supervisor.stop.{os.getpid()}")
    try:
        while True:
            if stop_request.exists() or (stop_event is not None and stop_event.is_set()):
                break

            now_m = time.monotonic()
            if now_m - last_heartbeat >= 1.0:
                last_heartbeat = now_m
                try:
                    hb_path.write_text(f"{time.time():.3f}\n", encoding="utf-8")
                except OSError:
                    pass
            if now_m - last_depot_scan >= 1.5:
                last_depot_scan = now_m
                if not isolated_capture and not getattr(sys, "frozen", False):
                    _ensure_journal_bridge_asi()
                try:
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
                        _schedule_game_sync()
                        print(
                            f"SUPERVISOR_PROFILE_SWITCHED profile={cur_ctx['profile_id']} playthrough={cur_ctx['playthrough_id']} gen={cur_ctx.get('history_generation', 1)}",
                            flush=True,
                        )
                except sqlite3.Error as exc:
                    print(f"SUPERVISOR_DB_RETRY_DEFERRED label=context err={exc}", flush=True)
                try:
                    ready_depots = [] if isolated_capture else detect_ready_steam_depots(game_dir=game_dir)
                    dps = [] if isolated_capture else get_depot_download_progress(game_dir=game_dir)
                except OSError:
                    ready_depots = []
                    dps = []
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

            cur_ui_mode = "desktop_overlay" if _is_desktop_overlay_mode() else "classic_scaleform"
            if cur_ui_mode != last_ui_mode:
                last_ui_mode = cur_ui_mode
                sync_ui_mode_marker(game_dir, cur_ui_mode)
                if cur_ui_mode == "classic_scaleform":
                    with _GAME_SYNC_WRITE_LOCK:
                        _GAME_SYNC_HASHES.clear()
                    last_status_line = ""
                    cur_ctx_sw = db.get_active_context()
                    prof_events_sw = db.get_events(cur_ctx_sw["profile_id"], cur_ctx_sw["playthrough_id"])
                    _write_active_records_jsonl(prof_events_sw, cur_ctx_sw)
                    _write_game_dl_status("none", 0.0, "", ctx=cur_ctx_sw)
                    _schedule_game_sync()

            if cur_ui_mode == "classic_scaleform":
                if worker is None or worker.poll() is not None:
                    if worker is not None:
                        print(f"SUPERVISOR_WORKER_EXITED code={worker.returncode}; restarting", flush=True)
                    worker = spawn_worker(worker_path, game_dir=game_dir, hb_path=hb_path)
            elif worker is not None:
                if worker.poll() is None:
                    try:
                        log_bridge.command(worker, {"command": "quit"})
                        worker.wait(timeout=3)
                    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
                        worker.terminate()
                worker = None

            # 1. Commit a bounded SpeakLog batch in its original capture context.
            voice = None
            try:
                cur_ctx = db.get_active_context()
                cfg = load_capture_settings(db_path.parent)
                voice = ingest_voice_batch(
                    sfw_tailer, store, db, cur_ctx, cfg["record_ambient"], _active_xml_langs,
                )
            except (OSError, sqlite3.Error) as exc:
                print(f"SUPERVISOR_SPEAKLOG_RETRY error={exc}", flush=True)
            if voice is not None:
                done, last_flushed_ctx, t_read_ms, t_parse_ms, t_db_ms = voice
                if done and (last_flushed_ctx["profile_id"], last_flushed_ctx["playthrough_id"]) == (
                    cur_ctx["profile_id"], cur_ctx["playthrough_id"]
                ):
                    try:
                        for spk_n, sub_t, is_pl in recent_subtitles[-20:]:
                            db.apply_subtitle_speaker(
                                spk_n,
                                sub_t,
                                is_player=is_pl,
                                profile_id=last_flushed_ctx["profile_id"],
                                playthrough_id=last_flushed_ctx["playthrough_id"],
                            )
                        t_exp0 = time.perf_counter()
                        prof_events = db.get_events(last_flushed_ctx["profile_id"], last_flushed_ctx["playthrough_id"])
                        _write_active_records_jsonl(prof_events, last_flushed_ctx)
                        _schedule_game_sync()
                        t_exp_ms = (time.perf_counter() - t_exp0) * 1000.0
                        print(
                            f"SUPERVISOR_INGESTED_SPEAKLOG count={len(done)} total_history={len(store.events)} "
                            f"profile={last_flushed_ctx['profile_id']} profile_events={len(prof_events)} "
                            f"read_ms={t_read_ms:.1f} parse_ms={t_parse_ms:.1f} db_ms={t_db_ms:.1f} export_ms={t_exp_ms:.1f}",
                            flush=True,
                        )
                    except sqlite3.Error as exc:
                        print(f"SUPERVISOR_DB_RETRY_DEFERRED label=speaklog_export err={exc}", flush=True)

            # 1b. Ingest player dialogue choice events from lj_dialog_choices.jsonl
            choice_res = None
            try:
                cur_ctx = db.get_active_context()
                choice_res = ingest_choice_batch(
                    choice_tailer, store, db, cur_ctx, _active_xml_langs,
                )
            except (OSError, sqlite3.Error) as exc:
                print(f"SUPERVISOR_CHOICE_RETRY error={exc}", flush=True)
            if choice_res is not None:
                c_done, _c_rem, last_choice_ctx = choice_res
                if c_done and last_choice_ctx is not None:
                    try:
                        last_ctx = last_choice_ctx
                        prof_events = db.get_events(last_choice_ctx["profile_id"], last_choice_ctx["playthrough_id"])
                        _write_active_records_jsonl(prof_events, last_choice_ctx)
                        _schedule_game_sync()
                    except sqlite3.Error as exc:
                        print(f"SUPERVISOR_DB_RETRY_DEFERRED label=choice_export err={exc}", flush=True)

            # 1c. Ingest real NPC speaker names from SetSubtitles (lj_subtitles.jsonl)
            new_sub_lines = sub_tailer.poll_lines()
            if new_sub_lines:
                pending_sub_lines.extend(new_sub_lines)
            if pending_sub_lines:
                import json as _json
                processed_idx = 0
                try:
                    cur_ctx = db.get_active_context()
                    sub_updated = 0
                    for sl in pending_sub_lines:
                        try:
                            sp_obj = _json.loads(sl)
                        except ValueError:
                            processed_idx += 1
                            continue
                        if not isinstance(sp_obj, dict):
                            processed_idx += 1
                            continue
                        spk_n = str(sp_obj.get("speaker") or "").strip()
                        sub_t = str(sp_obj.get("text") or "").strip()
                        is_pl = bool(sp_obj.get("is_player", False))
                        if spk_n and sub_t:
                            spk_resolved = store.resolve_soul_speaker_names(spk_n) or spk_n
                            upd = db.apply_subtitle_speaker(
                                spk_resolved, sub_t, is_player=is_pl,
                                profile_id=cur_ctx["profile_id"],
                                playthrough_id=cur_ctx["playthrough_id"],
                            )
                            recent_subtitles.append((spk_resolved, sub_t, is_pl))
                            if len(recent_subtitles) > 40:
                                recent_subtitles.pop(0)
                            sub_updated += upd
                            clean_key = sub_t.lstrip("@").strip()
                            if upd == 0 and clean_key and "_" in clean_key and " " not in clean_key and bool(load_capture_settings(db.db_path.parent).get("subtitle_fallback_enabled", False)):
                                pending_sub_fallbacks.append({
                                    "mono": time.monotonic(),
                                    "ts": str(sp_obj.get("ts") or ""),
                                    "key": clean_key,
                                    "is_player": is_pl,
                                    "spk_resolved": spk_resolved,
                                    "ctx": dict(cur_ctx),
                                })
                            elif upd > 0 and clean_key:
                                pending_sub_fallbacks[:] = [
                                    p for p in pending_sub_fallbacks
                                    if p["key"].lower() != clean_key.lower()
                                ]
                        processed_idx += 1
                    pending_sub_lines = pending_sub_lines[processed_idx:]
                    sub_tailer.save_checkpoint()
                    if sub_updated:
                        last_ctx = cur_ctx
                        prof_events = db.get_events(cur_ctx["profile_id"], cur_ctx["playthrough_id"])
                        _write_active_records_jsonl(prof_events, cur_ctx)
                        _schedule_game_sync()
                except sqlite3.Error as exc:
                    if processed_idx > 0:
                        pending_sub_lines = pending_sub_lines[processed_idx:]
                    print(f"SUPERVISOR_DB_RETRY_DEFERRED label=subtitle remaining={len(pending_sub_lines)} err={exc}", flush=True)

            if pending_sub_fallbacks:
                try:
                    fb_added = ingest_missed_subtitle_fallbacks(
                        pending_sub_fallbacks, store, db, _active_xml_langs,
                    )
                    if fb_added:
                        cur_ctx = db.get_active_context()
                        last_ctx = cur_ctx
                        prof_events = db.get_events(cur_ctx["profile_id"], cur_ctx["playthrough_id"])
                        _write_active_records_jsonl(prof_events, cur_ctx)
                        _schedule_game_sync()
                except sqlite3.Error as exc:
                    print(f"SUPERVISOR_DB_RETRY_DEFERRED label=subtitle_fallback err={exc}", flush=True)
                    _schedule_game_sync()

            # 2. Dispatch UI / audio / clipboard / vocabulary markers from kcd.log
            kcd_lines = kcd_tailer.poll_lines()
            if worker is not None:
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
                    _schedule_game_sync()

            time.sleep(poll)
    finally:
        stop_request.unlink(missing_ok=True)
        _game_sync_scheduler.stop(timeout=2.0)
        kcd_tailer.close()
        if worker is not None and worker.poll() is None:
            try:
                log_bridge.command(worker, {"command": "quit"})
                worker.wait(timeout=5)
            except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired):
                worker.terminate()
                worker.wait(timeout=5)
        if worker is not None:
            for pipe in (worker.stdin, worker.stdout):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass
        try:
            if pid_file.is_file() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink()
                meta_p = pid_file.with_name("supervisor.meta.json")
                if meta_p.is_file():
                    meta_p.unlink()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> None:
    from journal_store import get_runtime_storage_dir
    from profile_db import locate_kcd2_game_dir
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--supervisor", action="store_true", help="Ignored wrapper flag when invoked via frozen EXE")
    parser.add_argument("--data-dir", type=Path, default=None)
    parser.add_argument("--game-dir", type=Path, default=None)
    parser.add_argument("--kcd-log", type=Path, default=None)
    parser.add_argument("--sfw-log", type=Path, default=None)
    parser.add_argument("--worker", type=Path, default=WORKER_DEFAULT)
    parser.add_argument("--history", type=Path, default=None)
    parser.add_argument("--poll", type=float, default=0.1)
    args = parser.parse_args(argv)
    if args.data_dir is not None:
        os.environ["KCDLJ_DATA_DIR"] = str(args.data_dir)
    runtime_dir = args.data_dir or get_runtime_storage_dir()
    history_path = args.history or (runtime_dir / "journal_history.jsonl")
    pid_file = runtime_dir / "supervisor.pid"
    resolved_game = locate_kcd2_game_dir(args.game_dir) or (args.game_dir if args.game_dir else GAME_DEFAULT)
    kcd_log = args.kcd_log or (resolved_game / "kcd.log")
    sfw_log = args.sfw_log or (resolved_game / "Bin" / "Win64MasterMasterSteamPGO" / "KCD2_SoundFramework.log")
    if os.environ.get("KCDLJ_STRICT_TEST_ISOLATION") == "1":
        root = resolved_game.resolve()
        for path in (kcd_log, sfw_log):
            if not path.resolve().is_relative_to(root):
                raise ValueError(f"Strict test isolation forbids game log outside {root}: {path}")
    try:
        run_supervisor(
            kcd_log=kcd_log,
            sfw_log=sfw_log,
            worker_path=args.worker,
            history_path=history_path,
            pid_file=pid_file,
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
