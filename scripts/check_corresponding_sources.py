#!/usr/bin/env python3
"""Verify the distributed corresponding-source ZIP against the actual application ZIP."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import zipfile


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def files(z: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    result: dict[str, zipfile.ZipInfo] = {}
    seen: set[str] = set()
    for entry in z.infolist():
        if entry.is_dir():
            continue
        name = entry.filename
        parts = PurePosixPath(name).parts
        if not parts or name.startswith('/') or '\\' in name or any(p in ('', '.', '..') for p in parts):
            raise ValueError(f'Unsafe archive entry: {name}')
        key = name.casefold()
        if key in seen:
            raise ValueError(f'Duplicate archive entry: {name}')
        seen.add(key)
        result[name] = entry
    return result


def one(items: dict[str, zipfile.ZipInfo], suffix: str) -> str:
    hits = [name for name in items if name.endswith(suffix)]
    if len(hits) != 1:
        raise ValueError(f'Expected exactly one {suffix}, found {len(hits)}')
    return hits[0]


def check(app_path: Path, source_path: Path) -> None:
    with zipfile.ZipFile(app_path) as app, zipfile.ZipFile(source_path) as source:
        app_files, source_files = files(app), files(source)
        sum_path = one(source_files, '/SHA256SUMS.txt') if len([n for n in source_files if n.endswith('/SHA256SUMS.txt')]) == 1 else next(
            n for n in source_files if n.count('/') == 1 and n.endswith('/SHA256SUMS.txt'))
        prefix = sum_path[:-len('SHA256SUMS.txt')]
        records: dict[str, str] = {}
        for line in source.read(sum_path).decode('utf-8-sig').splitlines():
            match = re.fullmatch(r'([0-9a-fA-F]{64})\s{2}(.+)', line.strip())
            if not match:
                raise ValueError('Malformed sources SHA256SUMS entry')
            digest, relative = match.groups()
            name = prefix + relative
            if name in records or name not in source_files:
                raise ValueError(f'Missing or duplicate sources checksum entry: {relative}')
            records[name] = digest.lower()
        if set(records) != set(source_files) - {sum_path}:
            raise ValueError('Sources ZIP contents and checksum manifest differ')
        for name, expected in records.items():
            if sha(source.read(name)) != expected:
                raise ValueError(f'Sources checksum mismatch: {name}')
        guide = app.read(one(app_files, '/licenses/CORRESPONDING_SOURCES.md')).decode('utf-8-sig')
        source_guide = source.read(prefix + 'CORRESPONDING_SOURCES.md').decode('utf-8-sig')
        if source_guide != guide:
            raise ValueError('Source archive guide differs from the application guide')
        if source_path.name not in guide:
            raise ValueError('Application guide names a different corresponding-source archive')
        expected_archives = dict(re.findall(r'\|\s*`([^`]+\.(?:tar\.gz|tar\.xz))`\s*\|\s*`([0-9a-f]{64})`', guide))
        if len(expected_archives) != 8:
            raise ValueError(f'Expected eight pinned upstream source archives, found {len(expected_archives)}')
        for basename, expected in expected_archives.items():
            hits = [name for name in source_files if name.rsplit('/', 1)[-1] == basename]
            if len(hits) != 1 or sha(source.read(hits[0])) != expected:
                raise ValueError(f'Upstream archive missing or mismatched: {basename}')
        binary = app.read(one(app_files, '/_internal/_soundfile_data/libsndfile_x64.dll'))
        sbom = json.loads(app.read(one(app_files, '/licenses/SBOM.json')))
        matches = [c for c in sbom['components'] if c.get('name') == 'libsndfile']
        if len(matches) != 1 or sha(binary) not in [h['content'].lower() for h in matches[0].get('hashes', [])]:
            raise ValueError('Bundled libsndfile checksum does not match SBOM')
        source_sbom = json.loads(source.read(one(source_files, '/licenses/SBOM.json')))
        source_matches = [c for c in source_sbom['components'] if c.get('name') == 'libsndfile']
        if len(source_matches) != 1 or sha(binary) not in [h['content'].lower() for h in source_matches[0].get('hashes', [])]:
            raise ValueError('Sources SBOM does not describe the bundled libsndfile')
        print(f'CORRESPONDING_SOURCES_OK: {len(records)} files, {len(expected_archives)} upstream archives, libsndfile SHA-256 {sha(binary)}')


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('app_zip', type=Path)
    parser.add_argument('source_zip', type=Path)
    args = parser.parse_args()
    check(args.app_zip, args.source_zip)


if __name__ == '__main__':
    main()
