#!/usr/bin/env python3
"""Build an uncompressed Lua probe PAK, without changing the game."""
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

root = Path(__file__).resolve().parent / 'ljbridgeprobe'
src = root / 'source' / 'Scripts' / 'Mods' / 'ljbridgeprobe.lua'
out = root / 'Data' / 'ljbridgeprobe.pak'
out.parent.mkdir(exist_ok=True)
entry = ZipInfo('Scripts/Mods/ljbridgeprobe.lua', (2026, 1, 1, 0, 0, 0))
entry.compress_type = ZIP_STORED
with ZipFile(out, 'w') as z:
    z.writestr(entry, src.read_bytes())
with ZipFile(out) as z:
    assert z.namelist() == [entry.filename] and z.read(entry.filename) == src.read_bytes()
print(f'Built and checked {out}')
