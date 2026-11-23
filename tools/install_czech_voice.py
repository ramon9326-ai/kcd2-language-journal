#!/usr/bin/env python3
"""Install already-downloaded Czech KCD2 depot files without overwriting anything."""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from retain_voice_packs import CHUNK, PROGRESS_STEP, digest
from voice_packs import GAME_DEFAULT, LANGUAGES

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / 'local_voice_cache' / 'czech'
DEPOT = Path(r'C:\Program Files (x86)\Steam\steamapps\content\app_1771300\depot_1771305')
FACIALS = ['Facials_czech-part0.pak', 'Facials_czech-part1.pak', 'Facials_czech-part2.pak']
SUPPORTED_BUILD = '23914554'  # The locally verified Steam depot manifest corresponds to this build.


def game_running():
    result = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq KingdomCome.exe', '/FO', 'CSV', '/NH'],
                            capture_output=True, text=True, check=True)
    return 'kingdomcome.exe' in result.stdout.lower()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--game', type=Path, default=GAME_DEFAULT)
    p.add_argument('--cache', type=Path, default=CACHE)
    p.add_argument('--depot', type=Path, default=DEPOT)
    p.add_argument('--journal', type=Path, default=ROOT / 'logs' / 'czech_install.jsonl')
    p.add_argument('--install', action='store_true', help='Actually copy the files; otherwise print a plan')
    a = p.parse_args()
    try:
        if game_running():
            raise RuntimeError('KCD2 is running. Close it before installation.')
        game = a.game.resolve(strict=True)
        if not (game / 'Bin').is_dir() or not (game / 'Localization').is_dir():
            raise RuntimeError('Not a recognizable KCD2 game directory.')
        appmanifest = game.parent.parent / 'appmanifest_1771300.acf'
        build_match = re.search(r'"buildid"\s+"(\d+)"', appmanifest.read_text(encoding='utf-8-sig'))
        if not build_match or build_match.group(1) != SUPPORTED_BUILD:
            raise RuntimeError(f'Game Steam build is unknown or differs from verified build {SUPPORTED_BUILD}.')
        manifest = json.loads((a.cache / 'manifest.json').read_text(encoding='utf-8'))
        if manifest.get('language') != 'czech':
            raise RuntimeError('Cache manifest is not Czech.')
        hashes = {x['name']: x for x in manifest['files']}
        if set(hashes) != set(LANGUAGES['czech']):
            raise RuntimeError('Cache manifest file set does not match expected Czech packs.')
        plan = [(a.cache / n, game / 'Localization' / n, hashes[n]['sha256']) for n in LANGUAGES['czech']]
        plan += [(a.depot / 'Data' / 'Facials' / n, game / 'Data' / 'Facials' / n, None) for n in FACIALS]
        total = 0
        for src, dst, expected in plan:
            if src.is_symlink() or not src.is_file():
                raise RuntimeError(f'Missing source or symbolic link: {src}')
            if not dst.parent.is_dir() or dst.parent.is_symlink():
                raise RuntimeError(f'Invalid target directory: {dst.parent}')
            if dst.exists() or dst.is_symlink():
                raise FileExistsError(f'Refusing to overwrite: {dst}')
            with zipfile.ZipFile(src) as archive:
                if not archive.infolist():
                    raise RuntimeError(f'Empty archive: {src}')
            if expected and src.stat().st_size != hashes[src.name]['bytes']:
                raise RuntimeError(f'Cache size differs from manifest: {src}')
            total += src.stat().st_size
        if shutil.disk_usage(game).free < total:
            raise RuntimeError(f'Insufficient free space: need at least {total} bytes.')
        print(f'Validated plan: {len(plan)} files; {total / 1024**3:.2f} GiB')
        for src, dst, _ in plan:
            print(f'{src} -> {dst}')
        if not a.install:
            print('Dry run only; use --install after review.')
            return 0
        if a.journal.exists():
            raise FileExistsError(f'Journal already exists; refuse to mix installations: {a.journal}')
        a.journal.parent.mkdir(parents=True, exist_ok=True)
        done = 0
        threshold = PROGRESS_STEP
        with a.journal.open('x', encoding='utf8', buffering=1) as journal:
            journal.write(json.dumps({'event': 'begin', 'game': str(game), 'count': len(plan),
                                      'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}) + '\n')
            os.fsync(journal.fileno())
            for src, dst, expected in plan:
                if game_running():
                    raise RuntimeError('Game started during installation; stopping before next file.')
                fd, name = tempfile.mkstemp(prefix='.lj-install-', suffix='.part', dir=dst.parent)
                temp = Path(name)
                try:
                    h = hashlib.sha256()
                    with src.open('rb') as source, os.fdopen(fd, 'wb') as out:
                        while block := source.read(CHUNK):
                            h.update(block); out.write(block); done += len(block)
                            if done >= threshold or done == total:
                                print(f'\rInstalled bytes: {done / 1024**2:.2f} / {total / 1024**2:.2f} MiB '
                                      f'({done * 100 / total:.1f}%)', end='', flush=True)
                                threshold = (done // PROGRESS_STEP + 1) * PROGRESS_STEP
                        out.flush(); os.fsync(out.fileno())
                    sha = h.hexdigest()
                    if expected and sha != expected:
                        raise RuntimeError(f'Cache source hash differs from manifest: {src}')
                    print(f'\nVerifying {dst.name}:', flush=True)
                    if digest(temp, progress=True) != sha:
                        raise RuntimeError(f'Copy verification failed: {dst}')
                    # Exclusive hard link finalizes the temp without replacing any existing target.
                    journal.write(json.dumps({'event': 'ready', 'path': str(dst), 'sha256': sha}) + '\n')
                    os.fsync(journal.fileno())
                    os.link(temp, dst)
                    journal.write(json.dumps({'event': 'installed', 'path': str(dst), 'sha256': sha,
                                              'bytes': dst.stat().st_size}) + '\n')
                    os.fsync(journal.fileno())
                finally:
                    temp.unlink(missing_ok=True)
            journal.write(json.dumps({'event': 'complete'}) + '\n')
            os.fsync(journal.fileno())
        print(f'Installation complete; journal: {a.journal}')
        return 0
    except (OSError, RuntimeError, ValueError, KeyError, zipfile.BadZipFile, subprocess.SubprocessError) as e:
        print(f'Installation stopped: {e}. Existing files were not overwritten; check journal.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
