#!/usr/bin/env python3
"""Prepare a minimal pinned Sound Framework diagnostic bundle; no game writes."""
import hashlib
import json
import struct
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOWNLOADS = ROOT / 'references' / 'downloads'
STAGE = Path(__file__).resolve().parent / 'soundframework_stage'
ARCHIVES = {
    'KCD2_SoundFramework_v1.4.0.zip': '65948c9281eb8ad1ac6466606f316d4fc3872ee7a234915d737f0e6b20317319',
    'Ultimate-ASI-Loader-NoPDB_x64.zip': 'aed4a9ed3fe76cbd5ae7e62a25eccafdd05e0b5b585ff1995e51455ff387a4fb',
}
FILES = {'KCD2_SoundFramework_v1.4.0.zip': ['KCD2_SoundFramework.asi', 'KCD2_SoundFramework.ini',
                                           'KCD2_SoundFramework_moods.ini'],
         'Ultimate-ASI-Loader-NoPDB_x64.zip': ['dinput8.dll']}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    if STAGE.exists():
        raise FileExistsError(f'Stage already exists: {STAGE}')
    extracted = {}
    for archive, expected in ARCHIVES.items():
        path = DOWNLOADS / archive
        raw = path.read_bytes()
        if sha(raw) != expected:
            raise ValueError(f'Wrong archive SHA-256: {path}')
        with zipfile.ZipFile(path) as z:
            for name in FILES[archive]:
                if z.namelist().count(name) != 1:
                    raise ValueError(f'Missing or duplicate archive entry: {name}')
                extracted[name] = z.read(name)
    ini = extracted['KCD2_SoundFramework.ini']
    if ini.count(b'SpeakLog=') != 1 or ini.count(b'Enabled=true') != 1:
        raise ValueError('Unexpected INI format')
    extracted['KCD2_SoundFramework.ini'] = ini.replace(b'SpeakLog=', b'SpeakLog=*').replace(b'Enabled=true', b'Enabled=false')
    for name in ('KCD2_SoundFramework.asi', 'dinput8.dll'):
        data = extracted[name]
        offset = struct.unpack_from('<I', data, 0x3c)[0]
        if data[:2] != b'MZ' or data[offset:offset+4] != b'PE\0\0' or struct.unpack_from('<H', data, offset+4)[0] != 0x8664:
            raise ValueError(f'Not an x64 PE: {name}')
    STAGE.mkdir()
    for name, data in extracted.items():
        (STAGE / name).write_bytes(data)
    manifest = {'soundframework': 'SoundFramework-v1.4.0', 'asi_loader': 'v10.0.4',
                'settings': {'SpeakLog': '*', 'LipSync.Enabled': False},
                'sha256': {name: sha(data) for name, data in extracted.items()}}
    (STAGE / 'bundle.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(manifest, indent=2))


if __name__ == '__main__':
    main()
