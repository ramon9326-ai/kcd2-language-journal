"""Reusable 100-cycle stress test for audio worker and overlay open/close."""
from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "desktop"))


def run_audio_100_cycles(exe: Path) -> dict:
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        game = work / "game"
        loc = game / "Localization"
        loc.mkdir(parents=True)
        data = work / "data"
        data.mkdir()
        records = work / "records.jsonl"
        rows = []
        for seq, lang in enumerate(("english", "czech"), 1):
            src_pak = Path(r"D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2\Localization") / f"{lang}-part0.pak"
            with zipfile.ZipFile(src_pak) as z:
                item = next(i for i in z.infolist() if i.filename.lower().endswith(".ogg") and 50000 < i.file_size < 500000)
                with zipfile.ZipFile(loc / f"{lang}-part0.pak", "w") as out:
                    out.writestr(item.filename, z.read(item))
                rows.append({"sequence_in_profile": seq, "voice_path": item.filename})
        records.write_text("".join(json.dumps(x) + "\n" for x in rows), encoding="utf8")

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

        t0 = time.perf_counter()
        try:
            for i in range(100):
                seq, lang = (1, "english") if i % 2 == 0 else (2, "czech")
                v = call({"command": "load", "sequence": seq, "language": lang, "records": str(records)})
                assert v.get("ok"), (i, v)
                v = call({"command": "seek_ratio", "ratio": (i % 5) * 0.15})
                assert v.get("ok"), (i, v)
                v = call({"command": "set_speed", "speed": 0.8 if i % 2 == 0 else 1.2})
                assert v.get("ok"), (i, v)
            q_res = call({"command": "quit"})
            p.wait(timeout=20)
            assert p.returncode == 0
            return {"cycles": 100, "elapsed_s": round(time.perf_counter() - t0, 2), "quit": q_res.get("state")}
        finally:
            if p.poll() is None:
                p.kill()
                p.wait(timeout=5)


def run_overlay_100_cycles() -> dict:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ["KCDLJ_STRICT_TEST_ISOLATION"] = "1"
    from PySide6.QtWidgets import QApplication
    import app as kcd_app

    qapp = QApplication.instance() or QApplication([])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as td:
        work = Path(td)
        game = work / "game"
        (game / "Localization").mkdir(parents=True)
        data = work / "data"
        data.mkdir()
        os.environ["KCDLJ_DATA_DIR"] = str(data)
        os.environ["KCD2_GAME_DIR"] = str(game)

        win = kcd_app.MainWindow(initial_mode="overlay", start_hidden=True)
        t0 = time.perf_counter()
        try:
            for _ in range(100):
                win.overlay.show_overlay(pause_from_user=True)
                qapp.processEvents()
                win.overlay.hide_overlay()
                qapp.processEvents()
            return {"cycles": 100, "elapsed_s": round(time.perf_counter() - t0, 2)}
        finally:
            win._shutdown()
            win.deleteLater()
            qapp.processEvents()
            if (data / "supervisor.pid").exists():
                spid = (data / "supervisor.pid").read_text().strip()
                (data / f"supervisor.stop.{spid}").touch()
                deadline = time.monotonic() + 10
                while (data / "supervisor.pid").exists() and time.monotonic() < deadline:
                    time.sleep(0.2)


if __name__ == "__main__":
    exe = ROOT / "desktop" / "dist_onedir" / "KCD2LanguageJournalDesktop" / "KCD2LanguageJournalDesktop.exe"
    print(json.dumps({
        "audio_100": run_audio_100_cycles(exe),
        "overlay_100": run_overlay_100_cycles(),
    }, indent=2))
