#!/usr/bin/env python3
"""Inspect stock localization and voice archive metadata without extracting assets."""
import argparse
import json
import sys
import zipfile
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET


def find_text(archive, key):
    matches = []
    with zipfile.ZipFile(archive) as pak:
        with pak.open('text_ui_dialog.xml') as source:
            for _, row in ET.iterparse(source, events=('end',)):
                if row.tag != 'Row':
                    continue
                cells = row.findall('Cell')
                if len(cells) >= 2 and ''.join(cells[0].itertext()) == key:
                    matches.append(''.join(cells[-1].itertext()))
                row.clear()
    return matches


def find_audio(localization, key):
    matches = []
    for pak_path in sorted(localization.glob('*.pak')):
        if pak_path.name.lower().endswith('_xml.pak'):
            continue
        with zipfile.ZipFile(pak_path) as pak:
            for entry in pak.infolist():
                if PurePosixPath(entry.filename).stem == key and entry.filename.lower().endswith('.ogg'):
                    matches.append({'directory': str(localization), 'archive': pak_path.name, 'path': entry.filename,
                                    'size_bytes': entry.file_size})
    return matches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('key', help='Exact localization/voice key, case-sensitive')
    parser.add_argument('--game', type=Path, default=Path(r'D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2'))
    parser.add_argument('--audio-dir', type=Path, action='append', default=[],
                        help='Additional directory with voice PAKs, e.g. a Steam depot Localization directory')
    args = parser.parse_args()
    loc = args.game / 'Localization'
    if not loc.is_dir():
        parser.error(f'Localization directory not found: {loc}')
    result = {'key': args.key, 'game': str(args.game), 'texts': {}, 'audio_candidates': []}
    for language in ('Russian', 'Czech', 'English'):
        path = loc / f'{language}_xml.pak'
        result['texts'][language] = find_text(path, args.key) if path.is_file() else None
    for directory in [loc, *args.audio_dir]:
        if not directory.is_dir():
            parser.error(f'Audio directory not found: {directory}')
        result['audio_candidates'].extend(find_audio(directory, args.key))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    try:
        main()
    except (OSError, zipfile.BadZipFile, ET.ParseError) as exc:
        print(f'Inspection failed: {exc}', file=sys.stderr)
        sys.exit(1)
