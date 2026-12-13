#!/usr/bin/env python3
"""Decode a captured KCD2 voice from its installed PAK and play it in memory.

Diagnostic only: no game hooks, no audio files written, no journal interface.
Windows playback uses winsound synchronously in this separate process.
"""
import argparse
import io
import json
import math
import sys
import wave
import zipfile
from pathlib import Path

import soundfile as sf

import os

ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = ROOT / 'tools'
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))
DEFAULT_RECORDS = ROOT / 'logs' / 'capture_first_enriched.jsonl'
_ENV_GAME = os.environ.get('KCD2_GAME_DIR', '').strip()


def _resolve_game_loc() -> Path:
    if os.environ.get('KCDLJ_STRICT_TEST_ISOLATION') == '1':
        from profile_db import locate_kcd2_game_dir
        return locate_kcd2_game_dir() / 'Localization'
    if _ENV_GAME:
        return Path(_ENV_GAME) / 'Localization'
    try:
        from profile_db import locate_kcd2_game_dir
        gd = locate_kcd2_game_dir()
        if gd is not None:
            return gd / 'Localization'
    except Exception:
        pass
    from journal_constants import GAME_DEFAULT
    return GAME_DEFAULT / 'Localization'


GAME_LOC = _resolve_game_loc()
CACHE = ROOT / 'local_voice_cache' / 'czech'
MAX_ENCODED = 32 * 1024 * 1024
MAX_SECONDS = 120
SUPPORTED_VOICE_LANGUAGES = ('czech', 'english', 'french', 'german', 'japanese', 'spanish')
_PAK_NAMELIST_CACHE: dict[str, dict[str, str]] = {}
_DISK_INDEX_CACHE_DIR: Path | None = None


def _load_pak_names_map(pak_path: Path, cache_dir: Path | None = None) -> tuple[dict[str, str], bool]:
    """Return {casefold_name: orig_name} for a voice PAK, using RAM cache and optional disk TOC cache."""
    key = str(pak_path.resolve())
    cached = _PAK_NAMELIST_CACHE.get(key)
    if cached is not None:
        return cached, False

    toc_file: Path | None = None
    st = None
    if cache_dir is not None:
        try:
            st = pak_path.stat()
            toc_file = Path(cache_dir) / f'{pak_path.name}.toc.json'
            if toc_file.is_file():
                raw = json.loads(toc_file.read_text(encoding='utf-8'))
                if (
                    isinstance(raw, dict)
                    and raw.get('size') == st.st_size
                    and raw.get('mtime_ns') == st.st_mtime_ns
                    and isinstance(raw.get('names'), dict)
                ):
                    _PAK_NAMELIST_CACHE[key] = raw['names']
                    return raw['names'], True
        except (OSError, ValueError, TypeError):
            pass

    try:
        with zipfile.ZipFile(pak_path) as pak:
            names_map = {n.casefold(): n for n in pak.namelist()}
    except (zipfile.BadZipFile, OSError):
        return {}, False
    _PAK_NAMELIST_CACHE[key] = names_map

    if toc_file is not None and st is not None:
        try:
            toc_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = toc_file.with_suffix('.tmp')
            tmp.write_text(
                json.dumps(
                    {'size': st.st_size, 'mtime_ns': st.st_mtime_ns, 'names': names_map},
                    ensure_ascii=False,
                ),
                encoding='utf-8',
            )
            os.replace(tmp, toc_file)
        except OSError:
            pass
    return names_map, False


def warmup_pak_index(languages=None, loc_dir: Path | None = None, cache_dir: Path | None = None) -> dict:
    """Pre-populate in-memory PAK TOC cache (and optional disk TOC cache) for installed voice PAKs."""
    loc = Path(loc_dir) if loc_dir else GAME_LOC
    if not loc.is_dir():
        return {'paks': 0, 'entries': 0, 'from_disk': 0}
    langs = list(languages) if languages else list(SUPPORTED_VOICE_LANGUAGES)
    paks_loaded = 0
    entries = 0
    from_disk = 0
    for lang in langs:
        paks = sorted(loc.glob(f'{lang}-part*.pak'))
        ipl = loc / f'IPL_{lang}.pak'
        if ipl.is_file():
            paks.append(ipl)
        for pak_path in paks:
            names_map, hit_disk = _load_pak_names_map(pak_path, cache_dir=cache_dir)
            paks_loaded += 1
            entries += len(names_map)
            if hit_disk:
                from_disk += 1
    return {'paks': paks_loaded, 'entries': entries, 'from_disk': from_disk}


def _find_voice_in_loc_paks(language, rel_path):
    paks = sorted(GAME_LOC.glob(f'{language}-part*.pak'))
    ipl = GAME_LOC / f'IPL_{language}.pak'
    if ipl.is_file():
        paks.append(ipl)
    cf = rel_path.casefold()
    for pak_path in paks:
        names_map, _ = _load_pak_names_map(pak_path, cache_dir=_DISK_INDEX_CACHE_DIR)
        if cf in names_map:
            return pak_path, names_map[cf]
    return None, None


def _find_voice_by_text_key(language, text_key):
    if not text_key:
        return None, None
    paks = sorted(GAME_LOC.glob(f'{language}-part*.pak'))
    ipl = GAME_LOC / f'IPL_{language}.pak'
    if ipl.is_file():
        paks.append(ipl)
    suffix_under = f'_{text_key.casefold()}.ogg'
    suffix_slash = f'/{text_key.casefold()}.ogg'
    for pak_path in paks:
        names_map, _ = _load_pak_names_map(pak_path, cache_dir=_DISK_INDEX_CACHE_DIR)
        for cf, orig in names_map.items():
            if cf.endswith(suffix_under) or cf.endswith(suffix_slash):
                return pak_path, orig
    return None, None


def read_entry(record_file, sequence, language, event_uid=None, allow_legacy_fallback=None):
    record_file = Path(record_file)
    if allow_legacy_fallback is None:
        allow_legacy_fallback = (
            event_uid is None
            and record_file.resolve() == DEFAULT_RECORDS.resolve()
        )

    def _find_in_file(path_obj):
        if not path_obj.is_file():
            return []
        with path_obj.open(encoding='utf8') as f:
            rows = [json.loads(line) for line in f if line.strip()]
        if event_uid:
            matched = [r for r in rows if r.get('event_uid') == event_uid]
            if matched and sequence is not None and int(sequence) > 0:
                for r in matched:
                    r_seq = r.get('sequence_in_profile', r.get('sequence_in_log'))
                    if r_seq is not None and int(r_seq) != int(sequence):
                        raise ValueError(
                            f'Event identity mismatch for uid={event_uid}: '
                            f'expected seq={sequence}, found seq={r_seq}'
                        )
            return matched
        return [
            r for r in rows
            if r.get('sequence_in_profile', r.get('sequence_in_log')) == sequence
            or r.get('sequence_in_log') == sequence
        ]

    found = _find_in_file(record_file)
    if not found and allow_legacy_fallback:
        hist_file = ROOT / 'storage' / 'journal_history.jsonl'
        if hist_file.resolve() != record_file.resolve():
            found = _find_in_file(hist_file)
    if len(found) != 1:
        ident = f'uid={event_uid}' if event_uid else f'sequence {sequence}'
        raise ValueError(f'Expected one record for {ident} in {record_file}; found {len(found)}')
    record = found[0]
    candidates = record.get('voice_candidates', {}).get(language, [])
    if len(candidates) == 1:
        candidate = candidates[0]
        archive = Path(candidate['archive']).resolve(strict=True)
        allowed = (GAME_LOC.resolve(), CACHE.resolve())
        if archive.parent not in allowed or archive.suffix.lower() != '.pak':
            raise ValueError('Voice archive is outside the known local game/cache directories')
        name = candidate['path']
    else:
        rel_path = None
        for fallback_lang in ('czech', 'english'):
            fc = record.get('voice_candidates', {}).get(fallback_lang, [])
            if fc and fc[0].get('path'):
                rel_path = fc[0]['path']
                break
        if not rel_path and record.get('voice_path'):
            vp = str(record['voice_path']).replace('\\', '/')
            if vp.lower().startswith('localization/'):
                vp = vp[len('localization/'):]
            rel_path = vp if vp.lower().endswith('.ogg') else f'{vp}.ogg'
        if rel_path:
            pak_path, real_name = _find_voice_in_loc_paks(language, rel_path)
            if pak_path is None and record.get('text_key'):
                pak_path, real_name = _find_voice_by_text_key(language, str(record['text_key']))
        else:
            pak_path, real_name = _find_voice_by_text_key(language, str(record.get('text_key') or ''))
            if pak_path is None:
                raise ValueError(f'No {language} voice candidate or relative voice path for sequence {sequence}')
        if pak_path is None:
            raise ValueError(f'Voice pack for {language} not installed or missing {rel_path}')
        archive = pak_path.resolve(strict=True)
        name = real_name
    if not name.casefold().endswith('.ogg') or not name.casefold().startswith('dialog/'):
        raise ValueError('Unexpected audio entry path')
    with zipfile.ZipFile(archive) as pak:
        matches = [entry for entry in pak.infolist() if entry.filename == name]
        if len(matches) != 1 or matches[0].file_size > MAX_ENCODED:
            raise ValueError('Voice entry missing, ambiguous or too large')
        encoded = pak.read(matches[0])
    return record, archive, name, encoded


def decode(encoded, seek_seconds):
    if not math.isfinite(seek_seconds) or seek_seconds < 0:
        raise ValueError('Seek must be a nonnegative finite number')
    # Check the container before libsndfile sniffs the data. A .ogg filename
    # alone does not prevent a WAV or other format from reaching its parser.
    if encoded[:4] != b'OggS':
        raise ValueError('Voice data is not an Ogg container')
    with sf.SoundFile(io.BytesIO(encoded)) as audio:
        if audio.format != 'OGG' or audio.subtype != 'VORBIS':
            raise ValueError(f'Unexpected audio format: {audio.format}/{audio.subtype}')
        if audio.samplerate <= 0 or audio.channels not in (1, 2):
            raise ValueError('Unsupported sample rate or channel count')
        if audio.frames <= 0 or audio.frames > audio.samplerate * MAX_SECONDS:
            raise ValueError('Audio is empty or longer than the diagnostic limit')
        offset = int(seek_seconds * audio.samplerate)
        if offset >= audio.frames:
            raise ValueError('Seek is at or beyond the end of the recording')
        info = {'sample_rate': audio.samplerate, 'channels': audio.channels,
                'total_frames': audio.frames, 'duration_seconds': audio.frames / audio.samplerate,
                'seek_seconds': offset / audio.samplerate}
        audio.seek(offset)
        samples = audio.read(dtype='int16', always_2d=True)
    wav = io.BytesIO()
    with wave.open(wav, 'wb') as out:
        out.setnchannels(info['channels'])
        out.setsampwidth(2)
        out.setframerate(info['sample_rate'])
        out.writeframes(samples.astype('<i2', copy=False).tobytes())
    return info, wav.getvalue()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--records', type=Path, default=DEFAULT_RECORDS)
    p.add_argument('--sequence', type=int, default=1)
    p.add_argument('--language', choices=('czech', 'english'), required=True)
    p.add_argument('--seek', type=float, default=0.0, help='Start at this many seconds')
    p.add_argument('--inspect-only', action='store_true', help='Decode but do not play sound')
    args = p.parse_args()
    record, archive, name, encoded = read_entry(args.records, args.sequence, args.language)
    info, wav = decode(encoded, args.seek)
    print(json.dumps({'sequence': args.sequence, 'language': args.language,
                      'text_key': record.get('text_key'), 'archive': str(archive),
                      'entry': name, **info, 'wav_bytes_in_memory': len(wav)}, ensure_ascii=False), flush=True)
    if not args.inspect_only:
        import winsound
        print('Playing through Windows; this process waits until playback ends.', flush=True)
        winsound.PlaySound(wav, winsound.SND_MEMORY | winsound.SND_NODEFAULT)
        print('Windows playback call completed.', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, zipfile.BadZipFile, sf.LibsndfileError) as exc:
        print(f'Audio probe failed: {exc}', file=sys.stderr)
        sys.exit(1)
