#!/usr/bin/env python3
"""Inspect KCD2 voice packs and prepare a Steam-owned Czech depot download.

Read-only: never changes game archives, launches Steam, or copies voice files
unless --open-steam-console is explicitly passed.
"""
import argparse
import json
import os
import zipfile
from pathlib import Path

GAME_DEFAULT = Path(r'D:\SteamLibrary\steamapps\common\KingdomComeDeliverance2')
STEAM_DEFAULT = Path(r'C:\Program Files (x86)\Steam')
LANGUAGES = {
    'czech': ['czech-part0.pak', 'czech-part1.pak', 'czech-part2.pak',
              'czech-part3.pak', 'czech-part4.pak', 'IPL_czech.pak'],
    'english': ['english-part0.pak', 'english-part1.pak', 'english-part2.pak',
                'english-part3.pak', 'IPL_english.pak'],
}


def inspect(path):
    if not path.is_file():
        return {'present': False}
    result = {'present': True, 'bytes': path.stat().st_size, 'zip_readable': False}
    try:
        with zipfile.ZipFile(path) as archive:
            result['zip_readable'] = True
            result['entries'] = len(archive.infolist())
    except (OSError, zipfile.BadZipFile) as exc:
        result['error'] = str(exc)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--game', type=Path, default=GAME_DEFAULT)
    parser.add_argument('--steam', type=Path, default=STEAM_DEFAULT)
    parser.add_argument('--depot', type=Path, help='Steam-reported Czech depot output directory')
    parser.add_argument('--open-steam-console', action='store_true',
                        help='Open Steam console; user must enter the displayed Steam command')
    args = parser.parse_args()
    depot = args.depot or args.steam / 'steamapps' / 'content' / 'app_1771300' / 'depot_1771305'
    result = {'game': str(args.game), 'steam_depot_candidate': str(depot),
              'steam_command': 'download_depot 1771300 1771305', 'languages': {}}
    for language, files in LANGUAGES.items():
        result['languages'][language] = {
            filename: {'game': inspect(args.game / 'Localization' / filename),
                       'steam_depot': inspect(depot / 'Localization' / filename) if language == 'czech' else None}
            for filename in files
        }
    result['note'] = ('ZIP central directory inspection only; no audio decoding, checksum validation, '
                      'game mounting or guarantee that depot build matches installed game.')
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.open_steam_console:
        if os.name != 'nt':
            parser.error('--open-steam-console requires Windows')
        os.startfile('steam://open/console')
        print('Steam console requested. Enter the displayed download_depot command in Steam.')


if __name__ == '__main__':
    main()
