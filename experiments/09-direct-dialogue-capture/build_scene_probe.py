#!/usr/bin/env python3
"""Build a standalone diagnostic Lua mod into a new staging directory."""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo


SOURCE = Path(__file__).with_name("scene_probe.lua")
ENTRY = "Scripts/Mods/lj_direct_scene.lua"
MOD_ID = "lj_direct_scene"
MANIFEST = """<?xml version="1.0" encoding="utf-8"?>
<kcd_mod>
  <info>
    <name>Language Journal Dialogue State Probe</name>
    <modid>lj_direct_scene</modid>
    <description>Manual read-only observation of player dialogue state.</description>
    <author>Language Journal</author>
    <version>0.1.0</version>
  </info>
</kcd_mod>
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("staging", type=Path, help="New staging directory")
    args = parser.parse_args()
    args.staging.mkdir(parents=True, exist_ok=False)
    mod = args.staging / MOD_ID
    data = mod / "Data"
    data.mkdir(parents=True)
    (mod / "mod.manifest").write_text(MANIFEST, encoding="utf-8")
    pak = data / f"{MOD_ID}.pak"
    payload = SOURCE.read_bytes()
    with ZipFile(pak, "x") as archive:
        archive.writestr(ZipInfo(ENTRY, (2026, 1, 1, 0, 0, 0)), payload, ZIP_STORED)
    with ZipFile(pak) as archive:
        if archive.namelist() != [ENTRY] or archive.read(ENTRY) != payload:
            raise RuntimeError("Probe PAK does not match its Lua source")
    print(f"{pak.resolve()} SHA-256={sha256(pak.read_bytes()).hexdigest()}")


if __name__ == "__main__":
    main()
