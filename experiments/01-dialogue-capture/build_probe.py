#!/usr/bin/env python3
"""Build the reversible startup-only diagnostic into this experiment directory."""
from pathlib import Path
from zipfile import ZIP_STORED, ZipFile, ZipInfo

root = Path(__file__).resolve().parent
mod = root / 'kcd2_lj_probe'
source = mod / 'source' / 'Scripts' / 'Mods' / 'kcd_lj_probe.lua'
pak = mod / 'Data' / 'kcd2_lj_probe.pak'
pak.parent.mkdir(exist_ok=True)
info = ZipInfo('Scripts/Mods/kcd_lj_probe.lua', (2026, 1, 1, 0, 0, 0))
info.compress_type = ZIP_STORED
with ZipFile(pak, 'w') as archive:
    archive.writestr(info, source.read_bytes())
with ZipFile(pak) as archive:
    assert archive.namelist() == [info.filename]
    assert archive.read(info.filename) == source.read_bytes()
print(f'Built and verified archive contents: {pak}')
