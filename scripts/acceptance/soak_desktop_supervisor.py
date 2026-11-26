"""Reusable long-running soak test for Desktop + Supervisor with SpeakLog, search, profile switch, audio, and SQLite verification."""
from __future__ import annotations

import argparse
import json
import os
import queue
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import profile_db  # noqa: E402


def sample_processes(exe_path: Path) -> list[dict]:
    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name='KCD2LanguageJournalDesktop.exe'\" "
        f"| Where-Object {{ $_.ExecutablePath -eq '{exe_path}' }} "
        "| Select-Object ProcessId,ParentProcessId,WorkingSetSize,PrivatePageCount,HandleCount,ThreadCount,KernelModeTime,UserModeTime,ReadOperationCount,WriteOperationCount "
        "| ConvertTo-Json -Compress"
    )
    out = subprocess.check_output(["powershell", "-NoProfile", "-Command", ps], text=True).strip()
    if not out:
        return []
    data = json.loads(out)
    return [data] if isinstance(data, dict) else data


def run_audio_probe(exe: Path, game: Path, data: Path, records: Path) -> bool:
    env = os.environ.copy()
    env.update(KCD2_GAME_DIR=str(game), KCDLJ_DATA_DIR=str(data), KCDLJ_STRICT_TEST_ISOLATION="1")
    p = subprocess.Popen(
        [str(exe), "--audio-worker"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf8",
        env=env,
    )
    q: queue.Queue[str] = queue.Queue()
    threading.Thread(target=lambda: [q.put(l) for l in p.stdout], daemon=True).start()

    def call(cmd: dict) -> dict:
        p.stdin.write(json.dumps(cmd) + "\n")
        p.stdin.flush()
        return json.loads(q.get(timeout=30))

    try:
        v1 = call({"command": "load", "sequence": 1, "language": "english", "records": str(records)})
        v2 = call({"command": "seek_ratio", "ratio": 0.25})
        v3 = call({"command": "set_speed", "speed": 1.1})
        v4 = call({"command": "quit"})
        p.wait(timeout=20)
        return bool(v1.get("ok") and v2.get("ok") and v3.get("ok") and v4.get("state") == "closed" and p.returncode == 0)
    finally:
        if p.poll() is None:
            p.kill()
            p.wait(timeout=5)


def run_ui_profile_and_search_check(
    db_path: Path,
    game: Path,
    default_pid: str,
    alt_pid: str,
    search_key: str,
    expected_alt_count: int,
) -> dict:
    """Run a real Desktop UI search, profile switch, and playback readiness check in an isolated subprocess."""
    snap_db = db_path.parent / "ui_check_snap.db"
    with sqlite3.connect(str(db_path)) as src_conn, sqlite3.connect(str(snap_db)) as dst_conn:
        src_conn.backup(dst_conn)
    script = (
        "import json, os, sys; "
        f"sys.path.insert(0, {repr(str(ROOT / 'tools'))}); "
        f"sys.path.insert(0, {repr(str(ROOT / 'desktop'))}); "
        "os.environ['QT_QPA_PLATFORM'] = 'offscreen'; "
        "os.environ['KCDLJ_STRICT_TEST_ISOLATION'] = '1'; "
        "from PySide6.QtWidgets import QApplication; "
        "import app as desktop_app; "
        "desktop_app.MainWindow._ensure_supervisor_running = lambda self: None; "
        "qt = QApplication.instance() or QApplication([]); "
        f"win = desktop_app.MainWindow(db_path={repr(str(snap_db))}, game_dir={repr(str(game))}, migrate_legacy=False); "
        f"win.global_search_edit.setText({repr(search_key)}); "
        "win._apply_global_search(); "
        "matched_count = len(win.filtered_events); "
        f"win.db.select_profile({repr(alt_pid)}); "
        "win.refresh_all(full=False); "
        "alt_ui_count = len(win.events); "
        f"win.db.select_profile({repr(default_pid)}); "
        "win.refresh_all(full=False); "
        "def_ui_count = len(win.events); "
        "win.close(); qt.processEvents(); "
        "print(json.dumps({'matched_count': matched_count, 'alt_ui_count': alt_ui_count, 'def_ui_count': def_ui_count}))"
    )
    env = os.environ.copy()
    env.update(KCD2_GAME_DIR=str(game), KCDLJ_DATA_DIR=str(db_path.parent / "ui_check_data"), KCDLJ_STRICT_TEST_ISOLATION="1")
    try:
        out = subprocess.check_output([sys.executable, "-X", "utf8", "-c", script], env=env, text=True, timeout=45).strip()
        res = json.loads(out.splitlines()[-1])
        res["ok"] = res.get("alt_ui_count") == expected_alt_count and res.get("def_ui_count", 0) >= 1 and res.get("matched_count", 0) >= 1
        return res
    finally:
        for p in (snap_db, snap_db.with_suffix(".db-wal"), snap_db.with_suffix(".db-shm")):
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass


def run_soak(exe_src: Path, duration_s: int = 7200, interval_s: int = 300) -> dict:
    logs_dir = ROOT / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=logs_dir, prefix="soak_", ignore_cleanup_errors=True) as td:
        work = Path(td)
        app_dir = work / "app"
        shutil.copytree(exe_src, app_dir)
        game = work / "game"
        loc = game / "Localization"
        loc.mkdir(parents=True)
        bin_dir = game / "Bin" / "Win64MasterMasterSteamPGO"
        bin_dir.mkdir(parents=True)
        (bin_dir / "KingdomCome.exe").write_bytes(b"MZ")
        sfw_log = bin_dir / "KCD2_SoundFramework.log"
        sfw_log.write_text("", encoding="utf-8")

        # Seed minimal English_xml.pak + 1 real OGG in english-part0.pak (read-only copy)
        with zipfile.ZipFile(loc / "English_xml.pak", "w") as z:
            z.writestr("text_ui_dialog.xml", "<Table><Row><Cell>soak_k</Cell><Cell>Soak</Cell></Row></Table>")
        records = work / "audio_records.jsonl"
        src_pak = Path(r"D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Localization\english-part0.pak")
        audio_ready = False
        if src_pak.is_file():
            with zipfile.ZipFile(src_pak) as z:
                item = next(i for i in z.infolist() if i.filename.lower().endswith(".ogg") and 50000 < i.file_size < 500000)
                with zipfile.ZipFile(loc / "english-part0.pak", "w") as out:
                    out.writestr(item.filename, z.read(item))
                records.write_text(json.dumps({"sequence_in_profile": 1, "voice_path": item.filename}) + "\n", encoding="utf-8")
                audio_ready = True

        data = work / "data"
        data.mkdir()
        (data / "steam_launch_state.json").write_text('{"version":1,"profiles":{"777":{"configured":true}}}', encoding="utf-8")

        env = os.environ.copy()
        env.update(KCDLJ_DATA_DIR=str(data), KCD2_GAME_DIR=str(game), KCDLJ_STRICT_TEST_ISOLATION="1")
        exe = app_dir / "KCD2LanguageJournalDesktop.exe"
        proc = None
        for _attempt in range(5):
            try:
                proc = subprocess.Popen([str(exe), "--start-hidden"], env=env)
                break
            except PermissionError:
                if _attempt == 4:
                    raise
                time.sleep(1.0)
        samples = []
        sent_keys: list[str] = []
        audio_checks = 0
        search_checks = 0
        profile_checks = 0
        try:
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and not (data / "supervisor.heartbeat").exists():
                time.sleep(0.25)
            if not (data / "supervisor.heartbeat").exists():
                raise RuntimeError("Supervisor heartbeat did not appear")
            # Allow supervisor tailer to settle at EOF before emitting lines
            time.sleep(1.5)

            db = profile_db.JournalDatabase(data / "journal.db")
            default_pid = db.get_active_context()["profile_id"]
            alt_pid = db.create_profile("SoakAltProfile")["profile_id"]
            db.select_profile(alt_pid)
            db.append_event({
                "event_uid": "ev_alt_soak_keep_1",
                "text_key": "alt_soak_k_000001",
                "voice_path": "Localization/dialog/soak/alt_soak_k_000001",
                "translations": {"English": ["Alt profile preserved line"]},
            })
            db.select_profile(default_pid)

            start = time.monotonic()
            next_sample = start
            line_seq = 0
            ui_search_checks = 0
            ui_profile_switch_checks = 0
            alt_profile_preserved = True
            while time.monotonic() - start < duration_s:
                line_seq += 1
                key = f"soak_k_{line_seq:06d}"
                sent_keys.append(key)
                with sfw_log.open("a", encoding="utf-8") as fh:
                    fh.write(
                        f"[2026-11-25 12:{(line_seq // 60) % 60:02d}:{line_seq % 60:02d}.000] "
                        f"[INFO   ] :: SpeakLog: Localization/dialog/soak/{key} key '{key}' volume '100' (speaker 0x1234)\n"
                    )
                now = time.monotonic()
                if now >= next_sample:
                    # Periodic real UI search, profile switch, event preservation, and audio check
                    evs = db.get_events(profile_id=default_pid)
                    _ = [e for e in evs if key in str(e.get("text_key") or "")]
                    search_checks += 1
                    alt_evs = db.get_events(profile_id=alt_pid)
                    if len(alt_evs) != 1:
                        alt_profile_preserved = False
                    profile_checks += 1
                    if evs:
                        ui_res = run_ui_profile_and_search_check(
                            data / "journal.db", game, default_pid, alt_pid, key, expected_alt_count=1
                        )
                        if not ui_res.get("ok"):
                            raise RuntimeError(f"UI search/profile switch check failed: {ui_res}")
                        ui_search_checks += 1
                        ui_profile_switch_checks += 1
                    if audio_ready:
                        if not run_audio_probe(exe, game, data / "audio_probe_tmp", records):
                            raise RuntimeError("Audio probe failed during soak")
                        audio_checks += 1

                    rows = sample_processes(exe)
                    samples.append({
                        "elapsed_s": round(now - start, 1),
                        "lines_sent": line_seq,
                        "sqlite_events": len(evs),
                        "procs": len(rows),
                        "ws_mb": round(sum(int(r["WorkingSetSize"]) for r in rows) / (1024 * 1024), 2),
                        "private_mb": round(sum(int(r["PrivatePageCount"]) for r in rows) / (1024 * 1024), 2),
                        "handles": sum(int(r["HandleCount"]) for r in rows),
                        "threads": sum(int(r["ThreadCount"]) for r in rows),
                        "cpu_s": round(sum(int(r["KernelModeTime"]) + int(r["UserModeTime"]) for r in rows) / 1e7, 2),
                        "read_ops": sum(int(r["ReadOperationCount"]) for r in rows),
                        "write_ops": sum(int(r["WriteOperationCount"]) for r in rows),
                    })
                    next_sample = now + interval_s
                time.sleep(1.0)

            # Wait up to 15s for final SpeakLog flush before shutdown
            flush_end = time.monotonic() + 15
            while time.monotonic() < flush_end:
                if len(db.get_events(profile_id=default_pid)) >= len(sent_keys):
                    break
                time.sleep(0.5)

            exit_rc = subprocess.run([str(exe), "--exit-desktop"], env=env, timeout=30).returncode
            proc.wait(timeout=30)
            sup_stopped = False
            if (data / "supervisor.pid").exists():
                spid = int((data / "supervisor.pid").read_text().strip())
                (data / f"supervisor.stop.{spid}").touch()
                s_end = time.monotonic() + 20
                while (data / "supervisor.pid").exists() and time.monotonic() < s_end:
                    time.sleep(0.2)
                sup_stopped = not (data / "supervisor.pid").exists()

            # Verify SQLite integrity: sent count vs unique records, no duplicates, strict order
            with sqlite3.connect(str(data / "journal.db")) as conn:
                db_rows = conn.execute(
                    "SELECT event_uid, sequence_in_profile, text_key FROM events WHERE profile_id=? ORDER BY sequence_in_profile",
                    (default_pid,),
                ).fetchall()
            uids = [r[0] for r in db_rows]
            seqs = [r[1] for r in db_rows]
            keys = [r[2] for r in db_rows]
            order_ok = (seqs == list(range(1, len(seqs) + 1))) and (keys == sent_keys)
            no_dups = (len(uids) == len(set(uids))) and (len(keys) == len(set(keys)))

            return {
                "status": "OK" if (len(db_rows) == len(sent_keys) and order_ok and no_dups and alt_profile_preserved and proc.returncode == 0 and exit_rc == 0 and sup_stopped) else "MISMATCH",
                "duration_s": duration_s,
                "lines_sent": len(sent_keys),
                "sqlite_unique_events": len(set(uids)),
                "sqlite_total_rows": len(db_rows),
                "order_ok": order_ok,
                "no_duplicates": no_dups,
                "alt_profile_preserved": alt_profile_preserved,
                "search_checks": search_checks,
                "profile_checks": profile_checks,
                "ui_search_checks": ui_search_checks,
                "ui_profile_switch_checks": ui_profile_switch_checks,
                "audio_checks": audio_checks,
                "desktop_exit": proc.returncode,
                "ipc_exit": exit_rc,
                "supervisor_stopped": sup_stopped,
                "samples": samples,
            }
        finally:
            if (data / "supervisor.pid").exists():
                try:
                    spid = int((data / "supervisor.pid").read_text().strip())
                    (data / f"supervisor.stop.{spid}").touch()
                except Exception:
                    pass
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--duration", type=int, default=7200, help="Soak duration in seconds (default 7200 = 2h).")
    parser.add_argument("--interval", type=int, default=300, help="Sampling & check interval in seconds.")
    args = parser.parse_args()
    exe_src = ROOT / "desktop" / "dist_onedir" / "KCD2LanguageJournalDesktop"
    res = run_soak(exe_src, duration_s=args.duration, interval_s=args.interval)
    print(json.dumps(res, indent=2))
    return 0 if res["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())
