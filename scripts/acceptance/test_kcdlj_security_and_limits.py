"""Reusable .kcdlj security & boundary tests (oversized, zip bomb, corrupt, unsafe paths, ENOSPC)."""
from __future__ import annotations

import errno
import json
import os
import sys
import tempfile
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import profile_db  # noqa: E402


def run() -> dict:
    os.environ["KCDLJ_STRICT_TEST_ISOLATION"] = "1"
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        game = work / "game"
        (game / "Localization").mkdir(parents=True)
        db = profile_db.JournalDatabase(work / "test.db")
        pid = db.get_active_context()["profile_id"]
        db.append_event({"event_uid": "u1", "text_key": "k1", "speaker_ru": "Henry", "translations": {"Russian": ["Тест"]}})

        # 1. Corrupt non-zip
        corrupt = work / "corrupt.kcdlj"
        corrupt.write_bytes(b"corrupt")
        r_corrupt = db.import_profile_kcdlj(corrupt, mode="new", game_dir=game)
        assert r_corrupt["ok"] is False

        # 2. Unsafe path traversal entry in zip
        unsafe = work / "unsafe.kcdlj"
        with zipfile.ZipFile(unsafe, "w") as z:
            z.writestr("../evil.txt", "pwned")
            z.writestr("manifest.json", json.dumps({"format": "kcdlj_profile", "schema_version": 1}))
            z.writestr("events.json", "[]")
            z.writestr("vocabulary.json", "[]")
        r_unsafe = db.import_profile_kcdlj(unsafe, mode="new", game_dir=game)
        assert not (work / "evil.txt").exists()

        # 3. Incompatible schema
        incompat = work / "incompat.kcdlj"
        with zipfile.ZipFile(incompat, "w") as z:
            z.writestr("manifest.json", json.dumps({"format": "kcdlj_profile", "schema_version": 999}))
            z.writestr("events.json", "[]")
            z.writestr("vocabulary.json", "[]")
        r_incompat = db.import_profile_kcdlj(incompat, mode="new", game_dir=game)
        assert r_incompat["ok"] is False

        # 4. Single entry zip-bomb (> 128 MiB uncompressed)
        bomb_entry = work / "bomb_entry.kcdlj"
        with zipfile.ZipFile(bomb_entry, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", "{}")
            z.writestr("events.json", b" " * (130 * 1024 * 1024))
            z.writestr("vocabulary.json", "[]")
        r_bomb_entry = db.import_profile_kcdlj(bomb_entry, mode="new", game_dir=game)
        assert r_bomb_entry == {"ok": False, "reason": "entry_too_large:events.json"}, r_bomb_entry

        # 5. Combined archive zip-bomb (> 256 MiB total uncompressed)
        bomb_total = work / "bomb_total.kcdlj"
        with zipfile.ZipFile(bomb_total, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", b" " * (2 * 1024 * 1024))
            z.writestr("events.json", b" " * (128 * 1024 * 1024))
            z.writestr("vocabulary.json", b" " * (128 * 1024 * 1024))
        r_bomb_total = db.import_profile_kcdlj(bomb_total, mode="new", game_dir=game)
        assert r_bomb_total == {"ok": False, "reason": "archive_uncompressed_too_large"}, r_bomb_total

        # 6. Out-of-disk-space (ENOSPC) during export must preserve existing target file
        target_kcdlj = work / "existing.kcdlj"
        db.export_profile_kcdlj(pid, target_kcdlj)
        orig_bytes = target_kcdlj.read_bytes()
        enospc_caught = False
        with patch("zipfile.ZipFile.writestr", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            try:
                db.export_profile_kcdlj(pid, target_kcdlj)
            except OSError as exc:
                enospc_caught = (exc.errno == errno.ENOSPC)
        assert enospc_caught and target_kcdlj.read_bytes() == orig_bytes

        return {
            "corrupt": r_corrupt,
            "unsafe_traversal_no_write": not (work / "evil.txt").exists(),
            "incompat": r_incompat,
            "bomb_entry": r_bomb_entry,
            "bomb_total": r_bomb_total,
            "enospc_preserved_existing": enospc_caught,
        }


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
