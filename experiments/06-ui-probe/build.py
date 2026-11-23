#!/usr/bin/env python3
"""Build and verify the temporary native-UI probe PAK in the workspace."""
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent / "lj_uiprobe"
SOURCE = ROOT / "source" / "Scripts" / "Mods" / "lj_uiprobe.lua"
OUTPUT = ROOT / "Data" / "lj_uiprobe.pak"
PAK_ENTRY = "Scripts/Mods/lj_uiprobe.lua"


def main() -> None:
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    entry = ZipInfo(PAK_ENTRY, (2026, 1, 1, 0, 0, 0))
    entry.compress_type = ZIP_STORED
    payload = SOURCE.read_bytes()

    with ZipFile(OUTPUT, "w") as archive:
        archive.writestr(entry, payload)

    with ZipFile(OUTPUT) as archive:
        assert archive.namelist() == [PAK_ENTRY]
        assert archive.read(PAK_ENTRY) == payload
        assert archive.getinfo(PAK_ENTRY).extra == b""

    print(f"Built and verified {OUTPUT}")


if __name__ == "__main__":
    main()
