#!/usr/bin/env python3
"""Reject release files containing the builder's private local paths."""
from __future__ import annotations

import argparse
import io
import os
from pathlib import Path
import sys
import tarfile
import tempfile
import types
import zipfile


def markers(extra: list[str]) -> list[bytes]:
    paths = [os.environ.get('USERPROFILE', ''), *extra]
    result: set[bytes] = set()
    for raw in paths:
        value = raw.strip().rstrip('\\/')
        if len(value) < 5:
            continue
        for path in {value, value.replace('\\', '/')}:
            for codec in ('utf-8', 'utf-16le'):
                result.add(path.encode(codec).lower())
    return sorted(result, key=len, reverse=True)


def scan_zip(path: Path, private: list[bytes]) -> list[str]:
    findings: list[str] = []
    with zipfile.ZipFile(path) as outer:
        for entry in outer.infolist():
            if entry.is_dir():
                continue
            data = outer.read(entry)
            if any(marker in data.lower() for marker in private):
                findings.append(entry.filename)
            if entry.filename.lower().endswith('/kcd2languagejournaldesktop.exe'):
                # PYZ modules are compressed inside the executable, so scan code
                # filenames and string constants after reading the real archive.
                from PyInstaller.archive.readers import CArchiveReader
                with tempfile.TemporaryDirectory(prefix='kcdlj_privacy_') as directory:
                    exe = Path(directory) / 'desktop.exe'
                    exe.write_bytes(data)
                    pyz = CArchiveReader(str(exe)).open_embedded_archive('PYZ.pyz')
                    def contains_private(value: object) -> bool:
                        if isinstance(value, types.CodeType):
                            return contains_private(value.co_filename) or any(contains_private(x) for x in value.co_consts)
                        if isinstance(value, str):
                            encoded = (value.encode('utf-8', errors='replace').lower(), value.encode('utf-16le', errors='replace').lower())
                            return any(marker in text for marker in private for text in encoded)
                        if isinstance(value, bytes):
                            return any(marker in value.lower() for marker in private)
                        if isinstance(value, tuple):
                            return any(contains_private(x) for x in value)
                        return False
                    for module in pyz.toc:
                        if contains_private(pyz.extract(module)):
                            findings.append(entry.filename + '!PYZ:' + module)
            if entry.filename.lower().endswith('.zip'):
                with zipfile.ZipFile(io.BytesIO(data)) as inner:
                    for nested in inner.infolist():
                        if not nested.is_dir() and any(marker in inner.read(nested).lower() for marker in private):
                            findings.append(entry.filename + '!' + nested.filename)
            elif entry.filename.lower().endswith(('.tar.gz', '.tar.xz')):
                with tarfile.open(fileobj=io.BytesIO(data), mode='r:*') as inner:
                    for nested in inner:
                        if nested.isfile():
                            stream = inner.extractfile(nested)
                            if stream and any(marker in stream.read().lower() for marker in private):
                                findings.append(entry.filename + '!' + nested.name)
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--private-path', action='append', default=[])
    args = parser.parse_args()
    private = markers(args.private_path)
    if not private:
        parser.error('No private path supplied or available from USERPROFILE')
    matches = scan_zip(args.archive, private)
    if matches:
        for name in matches:
            print(f'Private local path found in: {name}', file=sys.stderr)
        return 1
    print(f'RELEASE_PRIVACY_PATH_SCAN_OK: {args.archive.name}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
