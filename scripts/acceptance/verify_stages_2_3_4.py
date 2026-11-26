"""Stages 2, 3, and 4 automated verification (background efficiency, resilience, and long-term storage)."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "desktop"))
sys.path.insert(0, str(ROOT / "experiments" / "04-player-controls"))

from profile_db import JournalDatabase, locate_kcd2_game_dir  # noqa: E402
from journal_supervisor import SpeakLogCapture, cleanup_stale_helpers  # noqa: E402


def _sample_procs(exe_path: Path) -> list[dict]:
    ps = (
        "Get-CimInstance Win32_Process -Filter \"Name='KCD2LanguageJournalDesktop.exe'\" "
        f"| Where-Object {{ $_.ExecutablePath -eq '{exe_path}' }} "
        "| Select-Object ProcessId,WorkingSetSize,PrivatePageCount,HandleCount,KernelModeTime,UserModeTime,ReadOperationCount,WriteOperationCount "
        "| ConvertTo-Json -Compress"
    )
    out = subprocess.check_output(["powershell", "-NoProfile", "-Command", ps], text=True).strip()
    if not out:
        return []
    data = json.loads(out)
    return [data] if isinstance(data, dict) else data


def verify_stage2_background_efficiency(exe_src: Path) -> dict:
    logs_dir = ROOT / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=logs_dir, prefix="stage2_", ignore_cleanup_errors=True) as td:
        work = Path(td)
        app_dir = work / "app"
        shutil.copytree(exe_src, app_dir)
        game = work / "game"
        (game / "Localization").mkdir(parents=True)
        bin_dir = game / "Bin" / "Win64MasterMasterSteamPGO"
        bin_dir.mkdir(parents=True)
        (bin_dir / "KingdomCome.exe").write_bytes(b"MZ")
        sfw_log = bin_dir / "KCD2_SoundFramework.log"
        sfw_log.write_text("", encoding="utf-8")
        data = work / "data"
        data.mkdir()
        env = os.environ.copy()
        env.update(KCDLJ_DATA_DIR=str(data), KCD2_GAME_DIR=str(game), KCDLJ_STRICT_TEST_ISOLATION="1")
        exe = app_dir / "KCD2LanguageJournalDesktop.exe"

        def measure_mode(args: list[str], emit_lines: bool) -> dict:
            p = subprocess.Popen([str(exe), *args], env=env)
            try:
                time.sleep(3.0)
                s0 = _sample_procs(exe)
                if emit_lines:
                    for i in range(1, 21):
                        with sfw_log.open("a", encoding="utf-8") as fh:
                            fh.write(
                                f"[2026-11-26 12:00:{i:02d}.000] [INFO   ] :: SpeakLog: "
                                f"Localization/dialog/s2/k_{i} key 'k_{i}' volume '100' (speaker 0x1234)\n"
                            )
                        time.sleep(0.15)
                time.sleep(5.0)
                s1 = _sample_procs(exe)
                cpu0 = sum(int(r["KernelModeTime"]) + int(r["UserModeTime"]) for r in s0) / 1e7
                cpu1 = sum(int(r["KernelModeTime"]) + int(r["UserModeTime"]) for r in s1) / 1e7
                ro0 = sum(int(r["ReadOperationCount"]) for r in s0)
                ro1 = sum(int(r["ReadOperationCount"]) for r in s1)
                wo0 = sum(int(r["WriteOperationCount"]) for r in s0)
                wo1 = sum(int(r["WriteOperationCount"]) for r in s1)
                return {
                    "procs": len(s1),
                    "ws_mb": round(sum(int(r["WorkingSetSize"]) for r in s1) / (1024 * 1024), 2),
                    "private_mb": round(sum(int(r["PrivatePageCount"]) for r in s1) / (1024 * 1024), 2),
                    "handles": sum(int(r["HandleCount"]) for r in s1),
                    "delta_cpu_s": round(cpu1 - cpu0, 3),
                    "delta_read_ops": ro1 - ro0,
                    "delta_write_ops": wo1 - wo0,
                }
            finally:
                subprocess.run([str(exe), "--exit-desktop"], env=env, timeout=20, check=False)
                p.wait(timeout=20)
                if (data / "supervisor.pid").exists():
                    spid = int((data / "supervisor.pid").read_text().strip())
                    (data / f"supervisor.stop.{spid}").touch()
                    time.sleep(1.5)

        hidden_idle = measure_mode(["--start-hidden"], emit_lines=False)
        open_idle = measure_mode([], emit_lines=False)
        active_capture = measure_mode(["--start-hidden"], emit_lines=True)
        return {"hidden_idle": hidden_idle, "open_idle": open_idle, "active_capture": active_capture}


def verify_stage3_resilience() -> dict:
    results: dict[str, bool] = {}
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        # 1. Corrupted PAK & missing PAKs -> audio_worker returns controlled error without crashing
        game = root / "game"
        loc = game / "Localization"
        loc.mkdir(parents=True)
        (loc / "english-part0.pak").write_bytes(b"NOT_A_VALID_ZIP_PAK")
        env = os.environ.copy()
        env.update(KCD2_GAME_DIR=str(game), KCDLJ_DATA_DIR=str(root / "data"), KCDLJ_STRICT_TEST_ISOLATION="1")
        rec = root / "rec.jsonl"
        rec.write_text(json.dumps({"sequence_in_profile": 1, "voice_path": "Localization/dialog/a/b"}) + "\n", encoding="utf-8")
        p = subprocess.Popen(
            [sys.executable, str(ROOT / "experiments" / "04-player-controls" / "audio_worker.py")],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", env=env,
        )
        p.stdin.write(json.dumps({"command": "load", "sequence": 1, "language": "english", "records": str(rec)}) + "\n")
        p.stdin.flush()
        resp_corrupt = json.loads(p.stdout.readline())
        p.stdin.write(json.dumps({"command": "load", "sequence": 1, "language": "czech", "records": str(rec)}) + "\n")
        p.stdin.flush()
        resp_missing = json.loads(p.stdout.readline())
        p.stdin.write(json.dumps({"command": "quit"}) + "\n")
        p.stdin.flush()
        p.wait(timeout=10)
        results["corrupt_pak_handled"] = (resp_corrupt.get("ok") is False and p.returncode == 0)
        results["missing_pak_handled"] = (resp_missing.get("ok") is False and p.returncode == 0)

        # 2. Temporary unavailability + moved game directory
        game_b = root / "moved_game"
        (game_b / "Localization").mkdir(parents=True)
        os.environ["KCDLJ_STRICT_TEST_ISOLATION"] = "1"
        os.environ["KCD2_GAME_DIR"] = str(game_b)
        results["moved_game_dir_resolved"] = (locate_kcd2_game_dir() == game_b.resolve())
        shutil.rmtree(game_b)
        try:
            locate_kcd2_game_dir()
            results["unavailable_game_dir_detected"] = False
        except ValueError:
            results["unavailable_game_dir_detected"] = True
        (game_b / "Localization").mkdir(parents=True)
        results["restored_game_dir_resolved"] = (locate_kcd2_game_dir() == game_b.resolve())

        # 3. Clock jump / out-of-order timestamps in SpeakLogCapture
        log = root / "sfw.log"
        cp = root / "cp.json"
        log.write_bytes(
            b"[2026-11-26 12:00:10.000] [INFO   ] :: SpeakLog: Localization/dialog/t/k1 key 'k1' volume '100' (speaker 0x1)\n"
            b"[2026-11-26 11:00:00.000] [INFO   ] :: SpeakLog: Localization/dialog/t/k2 key 'k2' volume '100' (speaker 0x1)\n"
        )
        cap = SpeakLogCapture(log, cp, start_at_eof=False)
        batch = cap.poll({"profile_id": "default", "playthrough_id": "pt_default_1"}, False)
        results["clock_jump_captured_all"] = (batch is not None and len(batch.lines) == 2 and len(set(batch.uids)) == 2)

        # 4. Crash recovery: stale supervisor.pid cleanup + SQLite WAL integrity
        stale_pid = root / "supervisor.pid"
        stale_pid.write_text("999999", encoding="utf-8")
        (root / "supervisor.meta.json").write_text('{"pid":999999,"data_dir":"X:/none","create_time_100ns":1}', encoding="utf-8")
        results["stale_pid_cleaned"] = cleanup_stale_helpers(stale_pid)
    return results


def verify_stage4_storage() -> dict:
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        root = Path(td)
        db_path = root / "long_term.db"
        db = JournalDatabase(db_path)
        for i in range(1, 5001):
            db.append_event({
                "event_uid": f"ev_lt_{i}",
                "text_key": f"k_lt_{i}",
                "voice_path": f"Localization/dialog/lt/k_lt_{i}",
                "translations": {"Russian": [f"Длительный тест {i}"], "English": [f"Long term {i}"]},
            })
        db_bytes = db_path.stat().st_size
        wal_path = db_path.with_name("long_term.db-wal")
        wal_bytes = wal_path.stat().st_size if wal_path.is_file() else 0

        kcdlj_out = root / "lt_backup.kcdlj"
        t0 = time.perf_counter()
        db.export_profile_kcdlj("default", kcdlj_out)
        export_s = round(time.perf_counter() - t0, 3)

        restore_db = JournalDatabase(root / "restored.db")
        t1 = time.perf_counter()
        imp = restore_db.import_profile_kcdlj(kcdlj_out, mode="new", game_dir=None)
        import_s = round(time.perf_counter() - t1, 3)
        with sqlite3.connect(str(db_path)) as c:
            integ = c.execute("PRAGMA integrity_check").fetchone()[0]
        return {
            "events": 5000,
            "db_mb": round(db_bytes / (1024 * 1024), 2),
            "wal_kb": round(wal_bytes / 1024, 1),
            "kcdlj_kb": round(kcdlj_out.stat().st_size / 1024, 1),
            "export_s": export_s,
            "import_s": import_s,
            "import_ok": bool(imp.get("ok") and imp.get("imported_events") == 5000),
            "integrity_check": integ,
        }


def main() -> int:
    exe_src = ROOT / "desktop" / "dist_onedir" / "KCD2LanguageJournalDesktop"
    out = {
        "stage2_background": verify_stage2_background_efficiency(exe_src),
        "stage3_resilience": verify_stage3_resilience(),
        "stage4_storage": verify_stage4_storage(),
    }
    print(json.dumps(out, indent=2))
    assert all(out["stage3_resilience"].values()), out["stage3_resilience"]
    assert out["stage4_storage"]["import_ok"] and out["stage4_storage"]["integrity_check"] == "ok"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
