#!/usr/bin/env python3
"""Copy an already downloaded KCD2 voice set into a private verified cache.

No download, game mounting, cleanup, or overwriting is performed.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from pathlib import Path

from voice_packs import LANGUAGES

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / 'local_voice_cache'
CHUNK = 1024 * 1024
PROGRESS_STEP = 100 * 1024 * 1024


def digest(path, progress=False):
    result = hashlib.sha256()
    checked = 0
    next_update = PROGRESS_STEP
    total = path.stat().st_size
    with path.open('rb') as f:
        for block in iter(lambda: f.read(CHUNK), b''):
            result.update(block)
            checked += len(block)
            if progress and (checked >= next_update or checked == total):
                print(f'\rChecking {checked / (1024 ** 2):.2f} / {total / (1024 ** 2):.2f} MiB',
                      end='', flush=True)
                next_update = (checked // PROGRESS_STEP + 1) * PROGRESS_STEP
    if progress:
        print()
    return result.hexdigest()


def retain(language, source, cache):
    source = source.resolve(strict=True)
    cache = cache.resolve()
    if source == cache or source in cache.parents or cache in source.parents:
        raise ValueError('Source and cache must be separate directories')
    sources = [source / name for name in LANGUAGES[language]]
    for path in sources:
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'Missing or symbolic-link source: {path}')
        with zipfile.ZipFile(path) as archive:
            if not archive.infolist():
                raise ValueError(f'Empty archive: {path}')
    cache.mkdir(parents=True, exist_ok=True)
    destdir = cache / language
    if destdir.is_symlink():
        raise ValueError(f'Cache language directory is a symbolic link: {destdir}')
    destdir.mkdir(exist_ok=True)
    # Preflight every target before copying any file. Existing copies are never overwritten.
    manifest_path = destdir / 'manifest.json'
    if manifest_path.exists() or manifest_path.is_symlink():
        raise FileExistsError(f'Refusing to overwrite existing manifest: {manifest_path}')
    required = 0
    for path in sources:
        target = destdir / path.name
        if target.exists() or target.is_symlink():
            raise FileExistsError(f'Refusing to overwrite existing target: {target}')
        required += path.stat().st_size
    if shutil.disk_usage(destdir).free < required:
        raise OSError(f'Insufficient free space; at least {required} bytes required')
    records = []
    copied = 0
    next_update = PROGRESS_STEP
    print(f'Copying {required / (1024 ** 3):.2f} GiB into private cache:', flush=True)
    for path in sources:
        target = destdir / path.name
        # A private temporary file in the destination directory avoids partial final files.
        fd, tmp_name = tempfile.mkstemp(prefix='.voice-copy-', suffix='.part', dir=destdir)
        tmp = Path(tmp_name)
        try:
            with path.open('rb') as src, os.fdopen(fd, 'wb') as dst:
                h = hashlib.sha256()
                while block := src.read(CHUNK):
                    h.update(block)
                    dst.write(block)
                    copied += len(block)
                    if copied >= next_update or copied == required:
                        print(f'\rCopied {copied / (1024 ** 2):.2f} / {required / (1024 ** 2):.2f} MiB '
                              f'({100 * copied / required:.1f}%)', end='', flush=True)
                        next_update = (copied // PROGRESS_STEP + 1) * PROGRESS_STEP
                dst.flush()
                os.fsync(dst.fileno())
            source_hash = h.hexdigest()
            print()
            if digest(tmp, progress=True) != source_hash:
                raise OSError(f'Copy verification failed: {path}')
            # Exclusive creation prevents replacing any file even if it appeared meanwhile.
            os.link(tmp, target)
            records.append({'name': path.name, 'bytes': target.stat().st_size,
                            'sha256': source_hash})
        finally:
            tmp.unlink(missing_ok=True)
    print('\nCopies verified with SHA-256.', flush=True)
    manifest = {'schema': 1, 'language': language, 'source': str(source),
                'created_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'files': records,
                'note': 'Copy hashes do not authenticate origin or game build; never distribute game assets.'}
    with manifest_path.open('x', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
        f.write('\n')
    return manifest_path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('language', choices=sorted(LANGUAGES))
    parser.add_argument('--source', type=Path, required=True,
                        help='Directory containing the actual language PAK files')
    parser.add_argument('--cache', type=Path, default=CACHE)
    args = parser.parse_args()
    try:
        result = retain(args.language, args.source, args.cache)
        print(f'Private cache manifest: {result}')
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        print(f'Failed: {exc}. Completed files, if any, were left intact.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
