#!/usr/bin/env python3
"""Install the prepared, pinned diagnostic bundle without replacing game files."""
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STAGE = Path(__file__).resolve().parent / 'soundframework_stage'
GAME = Path(r'D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2')
TARGET = GAME / 'Bin' / 'Win64MasterMasterSteamPGO'
JOURNAL = ROOT / 'logs' / 'soundframework_install.jsonl'
EXPECTED = {'KCD2_SoundFramework.asi', 'KCD2_SoundFramework.ini',
            'KCD2_SoundFramework_moods.ini', 'dinput8.dll'}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def main():
    proc = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq KingdomCome.exe', '/FO', 'CSV', '/NH'],
                          capture_output=True, text=True, check=True)
    if 'kingdomcome.exe' in proc.stdout.lower():
        raise RuntimeError('Close KCD2 before installing')
    if not (TARGET / 'WHGame.dll').is_file():
        raise RuntimeError('Game binary directory not found')
    manifest = json.loads((STAGE / 'bundle.json').read_text(encoding='utf8'))
    if set(manifest['sha256']) != EXPECTED:
        raise RuntimeError('Unexpected staged bundle')
    bundle = {}
    for name in sorted(EXPECTED):
        src, dst = STAGE / name, TARGET / name
        if dst.exists() or dst.is_symlink():
            raise FileExistsError(f'Refusing to overwrite {dst}')
        data = src.read_bytes()
        if digest(data) != manifest['sha256'][name]:
            raise RuntimeError(f'Stage checksum mismatch: {name}')
        bundle[name] = data
    if JOURNAL.exists():
        raise FileExistsError(f'Existing journal: {JOURNAL}')
    JOURNAL.parent.mkdir(exist_ok=True)
    with JOURNAL.open('x', encoding='utf8', buffering=1) as log:
        for name, data in bundle.items():
            dst = TARGET / name
            log.write(json.dumps({'event': 'ready', 'path': str(dst), 'sha256': digest(data)}) + '\n')
            os.fsync(log.fileno())
            with dst.open('xb') as file:
                file.write(data); file.flush(); os.fsync(file.fileno())
            if digest(dst.read_bytes()) != digest(data):
                raise RuntimeError(f'Installed file checksum mismatch: {dst}')
            log.write(json.dumps({'event': 'installed', 'path': str(dst), 'sha256': digest(data)}) + '\n')
            os.fsync(log.fileno())
        log.write('{"event":"complete"}\n'); os.fsync(log.fileno())
    print(f'Installed {len(bundle)} verified files; journal: {JOURNAL}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, KeyError, ValueError, subprocess.SubprocessError) as exc:
        print(f'Installation stopped: {exc}. Inspect journal before retrying.', file=sys.stderr)
        sys.exit(1)
