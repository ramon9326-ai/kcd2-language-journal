"""Run an isolated copy of the normal Supervisor capture path against a live log."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from observe import GAME_DEFAULT, PROJECT
from profile_db import JournalDatabase, save_capture_settings


def supervise(root, source):
    os.environ["KCDLJ_CAPTURE_TRACE_DIR"] = str(root)
    from journal_supervisor import run_supervisor

    run_supervisor(kcd_log=root / "game" / "kcd.log", sfw_log=source,
                   worker_path=PROJECT / "tests" / "fixtures" / "fake_audio_worker.py",
                   history_path=root / "history.jsonl", pid_file=root / "supervisor.pid",
                   cleanup_stale=False, isolated_capture=True)


def manage(root, source, seconds):
    root.mkdir(parents=True, exist_ok=False)
    game = root / "game"
    game.mkdir()
    (game / "kcd.log").touch()
    db = JournalDatabase(root / "journal.db")
    ctx = db.create_profile("P0 · тест захвата", select=True)
    (root / "profile.json").write_text(json.dumps(ctx, ensure_ascii=False), encoding="utf8")
    save_capture_settings({"record_ambient": True}, root)
    deadline = time.monotonic() + seconds
    with (root / "processes.jsonl").open("x", encoding="utf8") as phases, (
        root / "supervisor.log"
    ).open("ab") as log:
        def mark(kind, pid):
            row = {"kind": kind, "pid": pid, "observed_ns": time.perf_counter_ns()}
            phases.write(json.dumps(row) + "\n")
            phases.flush()
            print(kind, pid, flush=True)

        def start():
            child = subprocess.Popen(
                [sys.executable, "-X", "utf8", str(Path(__file__).resolve()),
                 "supervisor", "--root", str(root), "--source", str(source)],
                stdout=log, stderr=subprocess.STDOUT,
            )
            mark("start", child.pid)
            return child

        child = start()
        command = root / "control.txt"
        last = ""
        try:
            while time.monotonic() < deadline:
                if command.is_file():
                    new = command.read_text(encoding="utf-8-sig").strip()
                    if new != last:
                        last = new
                        action = new.split(":", 1)[0]
                        if action == "kill" and child.poll() is None:
                            child.kill()
                            child.wait(timeout=10)
                            mark("killed", child.pid)
                        elif action == "restart" and child.poll() is not None:
                            child = start()
                        elif action == "finish":
                            break
                time.sleep(0.1)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)
                mark("finished", child.pid)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("manage", "supervisor"))
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--source", type=Path,
                        default=GAME_DEFAULT / "Bin" / "Win64MasterMasterSteamPGO" / "KCD2_SoundFramework.log")
    parser.add_argument("--seconds", type=float, default=900)
    args = parser.parse_args()
    root = args.root.resolve()
    if (PROJECT / "logs").resolve() not in root.parents:
        parser.error("--root must be a new run directory under the project logs")
    if args.mode == "manage":
        manage(root, args.source.resolve(), args.seconds)
    else:
        if not (root / "profile.json").is_file():
            parser.error("Run manage to create the isolated test profile")
        supervise(root, args.source.resolve())


if __name__ == "__main__":
    main()
