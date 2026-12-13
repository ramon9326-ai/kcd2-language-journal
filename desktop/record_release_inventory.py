"""Record the packaged executable and copy upstream notices from the build environment."""
from __future__ import annotations

import hashlib
import importlib.metadata as metadata
import json
import shutil
import sys
from pathlib import Path

import pefile
from PyInstaller.archive.readers import CArchiveReader

EXPECTED_CUSTOM_LIBSNDFILE_SHA256 = "debf66ff04203b1649c6a3c145d379b4a9dbab8720495050b76d786f84b8eac1"


def record_inventory(exe: Path, license_dir: Path) -> None:
    archive = CArchiveReader(str(exe))
    runtime = exe.parent / "_internal"
    files = sorted(
        str(path.relative_to(exe.parent)).replace("/", "\\")
        for path in runtime.rglob("*") if path.is_file()
    ) if runtime.is_dir() else sorted(archive.toc)
    python_modules = sorted(archive.open_embedded_archive("PYZ.pyz").toc)
    excluded = {".db", ".sqlite", ".jsonl", ".pak", ".ogg", ".obj"}
    forbidden = [
        name for name in files
        if Path(name).suffix.lower() in excluded
        or Path(name).name.lower() in {"dinput8.dll", "kcd2_soundframework.asi"}
    ]
    if forbidden:
        raise ValueError(f"Unexpected content in EXE: {forbidden}")

    license_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", license_dir / "CPython-LICENSE.txt")
    versions = {}
    for name in ("numpy", "soundfile", "cffi", "PyInstaller", "PySide6-Essentials",
                 "shiboken6", "PyYAML", "typing_extensions"):
        dist = metadata.distribution(name)
        versions[name] = dist.version
        for file in dist.files or []:
            top = file.parts[0].casefold()
            if (top.endswith(".dist-info") and
                (len(file.parts) > 2 and file.parts[1].casefold() == "licenses"
                 or file.name.upper() in {"LICENSE", "LICENSE.TXT", "COPYING"})):
                rel = file.parts[1:]
            elif name == "soundfile" and top in {"_soundfile_data", "licensing"} and file.suffix != ".dll":
                if file.name != "COPYING":
                    continue
                rel = (file.name,)
            else:
                continue
            dst = license_dir.joinpath(name, *rel)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dist.locate_file(file), dst)

    custom_sndfile_info = None
    if runtime.is_dir():
        sndfile_dll = runtime / "_soundfile_data" / "libsndfile_x64.dll"
        if not sndfile_dll.is_file():
            raise FileNotFoundError(f"Bundled libsndfile_x64.dll missing: {sndfile_dll}")
        sndfile_sha = hashlib.sha256(sndfile_dll.read_bytes()).hexdigest().lower()
        if sndfile_sha != EXPECTED_CUSTOM_LIBSNDFILE_SHA256:
            raise ValueError(
                f"Bundled libsndfile_x64.dll SHA-256 mismatch: expected {EXPECTED_CUSTOM_LIBSNDFILE_SHA256}, got {sndfile_sha}"
            )
        custom_sndfile_info = {
            "path": "_internal/_soundfile_data/libsndfile_x64.dll",
            "sha256": sndfile_sha,
            "size": sndfile_dll.stat().st_size,
            "components": ["libsndfile 1.2.2", "libogg 1.3.5", "libvorbis 1.3.7", "opus 1.5.2", "flac 1.4.3"],
            "mpeg_enabled": False,
        }

    with pefile.PE(str(exe), fast_load=True) as pe:
        signed = bool(pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size)
    inventory = {
        "python": sys.version.split()[0], "distributions": versions,
        "custom_libsndfile": custom_sndfile_info,
        "authenticode_table_present": signed, "archive_entries": files, "python_modules": python_modules,
    }
    (license_dir / "EXE_INVENTORY.json").write_text(
        json.dumps(inventory, indent=2) + "\n", encoding="utf-8",
    )


if __name__ == "__main__":
    record_inventory(Path(sys.argv[1]), Path(sys.argv[2]))
