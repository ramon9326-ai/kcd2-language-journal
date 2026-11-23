#!/usr/bin/env python3
"""Build the two-button built-in UI journal vertical-slice PAK."""
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "source_v03" / "Scripts" / "Mods" / "lj_uiprobe.lua"
OUTPUT = ROOT / "lj_uiprobe_core_slice_v03.pak"
PAK_ENTRY = "Scripts/Mods/lj_uiprobe.lua"


def main() -> None:
    payload = SOURCE.read_bytes()
    entry = ZipInfo(PAK_ENTRY, (2026, 1, 1, 0, 0, 0))
    entry.compress_type = ZIP_STORED
    with ZipFile(OUTPUT, "w") as archive:
        archive.writestr(entry, payload)
    with ZipFile(OUTPUT) as archive:
        if archive.namelist() != [PAK_ENTRY]:
            raise RuntimeError(f"Unexpected PAK entries: {archive.namelist()!r}")
        if archive.read(PAK_ENTRY) != payload:
            raise RuntimeError("PAK source round-trip mismatch")
        if archive.getinfo(PAK_ENTRY).extra:
            raise RuntimeError("Unexpected ZIP extra fields in PAK")
    print(f"Built {OUTPUT}")


if __name__ == "__main__":
    main()
