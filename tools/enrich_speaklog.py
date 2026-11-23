#!/usr/bin/env python3
"""Resolve recorded SpeakLog keys and voice paths against local game PAKs."""
import argparse
import json
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from voice_packs import GAME_DEFAULT


def translations(path, keys):
    result = {}
    with zipfile.ZipFile(path) as pak, pak.open('text_ui_dialog.xml') as source:
        for _, row in ET.iterparse(source, events=('end',)):
            if row.tag == 'Row':
                cells = row.findall('Cell')
                if len(cells) >= 2:
                    key = ''.join(cells[0].itertext())
                    if key in keys:
                        result.setdefault(key, []).append(''.join(cells[-1].itertext()))
                row.clear()
    return result


def audio_index(loc, paths, language):
    result = {}
    paks = sorted(loc.glob(f'{language}-part*.pak')) + sorted(loc.glob(f'IPL_{language}.pak'))
    for pakpath in paks:
        with zipfile.ZipFile(pakpath) as pak:
            for entry in pak.infolist():
                if entry.filename.casefold() in paths:
                    result.setdefault(entry.filename.casefold(), []).append({
                        'archive': str(pakpath), 'path': entry.filename, 'size_bytes': entry.file_size})
    return result


def normalize_path(path):
    if not path:
        return None
    value = path.replace('\\', '/').removeprefix('Localization/').removeprefix('localization/')
    if not value.lower().endswith('.ogg'):
        value += '.ogg'
    return value.casefold()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('records', type=Path)
    p.add_argument('--game', type=Path, default=GAME_DEFAULT)
    p.add_argument('--output', type=Path, required=True, help='New UTF-8 JSONL file; never overwrites')
    args = p.parse_args()
    with args.records.open(encoding='utf8') as f:
        events = [json.loads(line) for line in f if line.strip()]
    keys = {e['text_key'] for e in events if e.get('text_key')}
    paths = {path for e in events if (path := normalize_path(e.get('voice_path')))}
    loc = args.game / 'Localization'
    texts = {lang: translations(loc / f'{lang}_xml.pak', keys) for lang in ('Russian', 'Czech', 'English')}
    voices = {lang: audio_index(loc, paths, lang) for lang in ('czech', 'english')}
    with args.output.open('x', encoding='utf8', newline='\n') as f:
        for event in events:
            key = event.get('text_key')
            path = normalize_path(event.get('voice_path'))
            event['translations'] = {lang: texts[lang].get(key, []) for lang in texts}
            event['voice_candidates'] = {lang: voices[lang].get(path, []) for lang in voices}
            print(json.dumps(event, ensure_ascii=False), file=f)
    both = sum(all(e.get('voice_path') and voices[l].get(normalize_path(e['voice_path']))
                   for l in voices) for e in events)
    print(f'Events: {len(events)}; both exact voice paths found: {both}.', file=sys.stderr)


if __name__ == '__main__':
    main()
