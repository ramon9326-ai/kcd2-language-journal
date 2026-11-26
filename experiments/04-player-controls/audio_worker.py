#!/usr/bin/env python3
"""Experimental local JSONL-controlled Windows voice player; stdin/stdout only."""
from array import array
import ctypes as c
import io
import json
import math
import sys
import wave
import zipfile
from collections import OrderedDict
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None

import audio_probe

DWORD = c.c_uint32
UINT = c.c_uint32
HANDLE = c.c_void_p
PTR = c.c_size_t


class WaveFormat(c.Structure):
    _fields_ = [('format_tag', c.c_uint16), ('channels', c.c_uint16), ('sample_rate', DWORD),
                ('avg_bytes', DWORD), ('block_align', c.c_uint16), ('bits', c.c_uint16), ('extra', c.c_uint16)]


class WaveHeader(c.Structure):
    _fields_ = [('data', c.c_void_p), ('length', DWORD), ('recorded', DWORD), ('user', PTR),
                ('flags', DWORD), ('loops', DWORD), ('next', c.c_void_p), ('reserved', PTR)]


class TimeValue(c.Union):
    _fields_ = [('ms', DWORD), ('sample', DWORD), ('byte', DWORD), ('padding', c.c_ubyte * 8)]


class MMTime(c.Structure):
    _fields_ = [('type', UINT), ('value', TimeValue)]


def winmm():
    lib = c.WinDLL('winmm')
    signatures = {
        'waveOutOpen': [c.POINTER(HANDLE), UINT, c.POINTER(WaveFormat), PTR, PTR, DWORD],
        'waveOutPrepareHeader': [HANDLE, c.POINTER(WaveHeader), UINT],
        'waveOutWrite': [HANDLE, c.POINTER(WaveHeader), UINT],
        'waveOutUnprepareHeader': [HANDLE, c.POINTER(WaveHeader), UINT],
        'waveOutGetPosition': [HANDLE, c.POINTER(MMTime), UINT],
        'waveOutPause': [HANDLE], 'waveOutRestart': [HANDLE], 'waveOutReset': [HANDLE], 'waveOutClose': [HANDLE],
    }
    for name, args in signatures.items():
        fn = getattr(lib, name)
        fn.argtypes, fn.restype = args, UINT
    return lib


class Player:
    def __init__(self):
        self.lib = winmm()
        self.handle = HANDLE()
        self.header = None
        self.prepared = False
        self.buffer = None
        self.pcm = None
        self.raw_pcm = None
        self.speed = 1.0
        self.rate = self.channels = self.total = self.cursor = 0
        self.state = 'empty'
        self.meta = None
        self.clip_cache = OrderedDict()
        self.max_cached_clips = 24
        self.max_cache_bytes = 128 * 1024 * 1024
        self.clip_cache_bytes = 0
        self.ab_start_s = 0.0
        self.ab_end_s = 0.0
        self.ab_loop = False
        self.loop_all = False

    def call(self, name, *args):
        result = getattr(self.lib, name)(*args)
        if result:
            raise OSError(f'{name} failed (MMRESULT {result})')

    def reset_stream(self):
        if self.handle.value and (self.prepared or self.header):
            self.call('waveOutReset', self.handle)
            if self.prepared:
                self.call('waveOutUnprepareHeader', self.handle, c.byref(self.header), c.sizeof(self.header))
                self.prepared = False
        self.header = self.buffer = None

    def close_device(self):
        if self.handle.value:
            self.reset_stream()
            self.call('waveOutClose', self.handle)
            self.handle = HANDLE()
        else:
            self.header = self.buffer = None
            self.prepared = False

    def _apply_speed(
        self, raw_pcm: bytes, channels: int, speed: float, sample_rate: int = 48000
    ) -> tuple[bytes, int]:
        """Pitch-preserving OLA/WSOLA time-stretch (20 ms triangular 50%-overlap grains)."""
        if abs(speed - 1.0) < 0.01 or not raw_pcm:
            return raw_pcm, len(raw_pcm) // (max(1, channels) * 2)
        ch = max(1, channels)
        total_in = len(raw_pcm) // (ch * 2)
        if total_in <= 128:
            return raw_pcm, total_in

        win = max(64, int(round(max(8000, sample_rate) * 0.020)) & ~1)
        half = win // 2
        hop_syn = half
        hop_ana = max(1, int(round(hop_syn * speed)))

        if np is not None and total_in > win:
            src = np.frombuffer(raw_pcm[: total_in * ch * 2], dtype='<i2').reshape(total_in, ch).astype(np.float32)
            n_grains = max(1, (total_in - win) // hop_ana + 1)
            total_out = max(win, (n_grains - 1) * hop_syn + win)
            acc = np.zeros((total_out, ch), dtype=np.float32)
            norm = np.zeros(total_out, dtype=np.float32)
            idx_half = np.arange(half, dtype=np.float32)
            tri = np.concatenate([2.0 * idx_half / win, 2.0 * (win - np.arange(half, win, dtype=np.float32)) / win])
            tri_col = tri[:, None]

            search_rad = min(hop_syn // 2, max(0, int(round(sample_rate * 0.004))))
            offs = np.arange(-search_rad, search_rad + 1, 8, dtype=np.int32) if search_rad > 0 else np.zeros(1, dtype=np.int32)
            mono = src[:, 0]
            prev_ana = 0
            for g in range(n_grains):
                nom_ana = g * hop_ana
                ana_pos = nom_ana
                if g > 0 and search_rad > 0 and nom_ana + win + search_rad < total_in:
                    target_pos = prev_ana + hop_syn
                    if target_pos + win < total_in:
                        tgt = mono[target_pos : target_pos + half : 8]
                        best_corr = -1e18
                        best_off = 0
                        for off_val in offs:
                            cand = nom_ana + int(off_val)
                            if cand < 0 or cand + win > total_in:
                                continue
                            corr = float(np.dot(mono[cand : cand + half : 8], tgt))
                            if corr > best_corr:
                                best_corr = corr
                                best_off = int(off_val)
                        ana_pos = max(0, min(total_in - win, nom_ana + best_off))

                syn_pos = g * hop_syn
                acc[syn_pos : syn_pos + win] += src[ana_pos : ana_pos + win] * tri_col
                norm[syn_pos : syn_pos + win] += tri
                prev_ana = ana_pos

            denom = np.where(norm > 1e-6, norm, 1.0)[:, None]
            out_arr = np.clip(np.rint(acc / denom), -32768, 32767).astype('<i2')
            return out_arr.tobytes(), int(total_out)

        src = array('h')
        src.frombytes(raw_pcm[: total_in * ch * 2])

        if total_in <= win:
            total_out = max(1, int(round(total_in / speed)))
            out_arr = array('h', [0] * (total_out * ch))
            for i in range(total_out):
                si = min(total_in - 1, int(i * speed))
                for c_idx in range(ch):
                    out_arr[i * ch + c_idx] = src[si * ch + c_idx]
            return out_arr.tobytes(), total_out

        n_grains = max(1, (total_in - win) // hop_ana + 1)
        total_out = max(win, (n_grains - 1) * hop_syn + win)
        acc = [0.0] * (total_out * ch)
        norm = [0.0] * total_out

        tri = [
            (2.0 * i / win) if i < half else (2.0 * (win - i) / win)
            for i in range(win)
        ]

        search_rad = min(hop_syn // 2, max(0, int(round(sample_rate * 0.004))))
        prev_ana = 0
        for g in range(n_grains):
            nom_ana = g * hop_ana
            ana_pos = nom_ana
            if g > 0 and search_rad > 0 and nom_ana + win + search_rad < total_in:
                target_pos = prev_ana + hop_syn
                if target_pos + win < total_in:
                    best_corr = -1e18
                    best_off = 0
                    for off in range(-search_rad, search_rad + 1, 8):
                        cand = nom_ana + off
                        if cand < 0 or cand + win > total_in:
                            continue
                        corr = 0.0
                        for k in range(0, half, 8):
                            corr += src[(cand + k) * ch] * src[(target_pos + k) * ch]
                        if corr > best_corr:
                            best_corr = corr
                            best_off = off
                    ana_pos = max(0, min(total_in - win, nom_ana + best_off))

            syn_pos = g * hop_syn
            base_in = ana_pos * ch
            base_out = syn_pos * ch
            for i in range(win):
                w = tri[i]
                norm[syn_pos + i] += w
                si = base_in + i * ch
                oi = base_out + i * ch
                for c_idx in range(ch):
                    acc[oi + c_idx] += src[si + c_idx] * w
            prev_ana = ana_pos

        out_arr = array('h', [0] * (total_out * ch))
        for i in range(total_out):
            w_sum = norm[i] if norm[i] > 1e-6 else 1.0
            base = i * ch
            for c_idx in range(ch):
                val = int(round(acc[base + c_idx] / w_sum))
                if val > 32767:
                    val = 32767
                elif val < -32768:
                    val = -32768
                out_arr[base + c_idx] = val
        return out_arr.tobytes(), total_out

    def set_speed(self, speed: float):
        speed = max(0.5, min(2.0, float(speed)))
        cur_pos = self.position() if self.raw_pcm is not None else 0
        old_ratio = (cur_pos / self.total) if self.total > 0 else 0.0
        old_state = self.state
        self.speed = speed
        if self.raw_pcm is not None:
            self.reset_stream()
            self.pcm, self.total = self._apply_speed(self.raw_pcm, self.channels, self.speed, self.rate or 48000)
            if old_state == 'ended':
                self.cursor = 0
                self.state = 'ready'
            else:
                self.cursor = min(max(0, int(old_ratio * self.total)), max(0, self.total - 1))
                if old_state == 'playing':
                    self.state = 'ready'
                    self.open_and_play(paused=False)
                elif old_state == 'paused':
                    self.state = 'ready'
                    self.open_and_play(paused=True)
        return self.status()

    @staticmethod
    def _records_cache_key(records, sequence, language, event_uid=None, context_key=None):
        rec_p = Path(records)
        records_path = str(rec_p.resolve())
        file_sig = None
        if rec_p.is_file():
            st = rec_p.stat()
            file_sig = (st.st_mtime_ns, st.st_size)
        return (records_path, context_key or file_sig, event_uid or int(sequence), language)

    def _get_or_decode_clip(self, sequence, language, records, event_uid=None, context_key=None):
        cache_key = self._records_cache_key(records, sequence, language, event_uid=event_uid, context_key=context_key)
        clip = self.clip_cache.get(cache_key)
        if clip is not None:
            self.clip_cache.move_to_end(cache_key)
            return clip, True
        if event_uid is not None:
            record, archive, entry, encoded = audio_probe.read_entry(
                Path(records), int(sequence), language, event_uid=event_uid
            )
        else:
            record, archive, entry, encoded = audio_probe.read_entry(Path(records), int(sequence), language)
        info, wav = audio_probe.decode(encoded, 0.0)
        with wave.open(io.BytesIO(wav), 'rb') as source:
            pcm = source.readframes(source.getnframes())
        clip = {
            'pcm': pcm,
            'rate': info['sample_rate'],
            'channels': info['channels'],
            'total': info['total_frames'],
            'meta': {
                'sequence': int(sequence),
                'event_uid': record.get('event_uid') or event_uid or '',
                'profile_id': record.get('profile_id', ''),
                'playthrough_id': record.get('playthrough_id', ''),
                'language': language,
                'text_key': record.get('text_key'),
                'entry': entry,
                'archive': str(archive),
            },
        }
        if self.max_cache_bytes > 0:
            self.clip_cache[cache_key] = clip
            self.clip_cache_bytes += len(pcm)
            while (
                len(self.clip_cache) > self.max_cached_clips
                or self.clip_cache_bytes > self.max_cache_bytes
            ):
                _k, evicted = self.clip_cache.popitem(last=False)
                self.clip_cache_bytes = max(0, self.clip_cache_bytes - len(evicted['pcm']))
        return clip, False

    def preload(self, sequence, language, records, event_uid=None, context_key=None):
        if language not in audio_probe.SUPPORTED_VOICE_LANGUAGES:
            raise ValueError(f'Unsupported voice language: {language}')
        clip, cached = self._get_or_decode_clip(sequence, language, records, event_uid=event_uid, context_key=context_key)
        return {'state': self.state, 'preloaded': True, 'cached': cached, 'recording': clip['meta']}

    def load(self, sequence, language, records, event_uid=None, context_key=None):
        if language not in audio_probe.SUPPORTED_VOICE_LANGUAGES:
            raise ValueError(f'Unsupported voice language: {language}')
        # Stop the previous clip before any work. New clips can be loaded from
        # cache immediately, and archive IO never overlaps the previous voice.
        self.close_device()
        cache_key = self._records_cache_key(records, sequence, language, event_uid=event_uid, context_key=context_key)
        if cache_key not in self.clip_cache:
            self.state = 'loading'
            try:
                clip, _ = self._get_or_decode_clip(sequence, language, records, event_uid=event_uid, context_key=context_key)
            except Exception:
                self.state = 'ready' if self.pcm is not None else 'empty'
                raise
        else:
            clip, _ = self._get_or_decode_clip(sequence, language, records, event_uid=event_uid, context_key=context_key)
        self.raw_pcm = clip['pcm']
        self.rate, self.channels = clip['rate'], clip['channels']
        self.pcm, self.total = self._apply_speed(self.raw_pcm, self.channels, getattr(self, 'speed', 1.0), self.rate)
        self.cursor, self.state = 0, 'ready'
        self.meta = clip['meta']
        return self.status()

    def load_playlist(self, sequences, language, records):
        if language not in audio_probe.SUPPORTED_VOICE_LANGUAGES:
            raise ValueError(f'Unsupported voice language: {language}')
        self.close_device()
        self.state = 'loading'
        pcm_parts = []
        rate = channels = None
        total_frames = 0
        try:
            for idx, seq in enumerate(sequences):
                record, archive, entry, encoded = audio_probe.read_entry(Path(records), int(seq), language)
                info, wav = audio_probe.decode(encoded, 0.0)
                with wave.open(io.BytesIO(wav), 'rb') as source:
                    part_pcm = source.readframes(source.getnframes())
                if rate is None:
                    rate = info['sample_rate']
                    channels = info['channels']
                pcm_parts.append(part_pcm)
                total_frames += info['total_frames']
                if idx + 1 < len(sequences):
                    gap_frames = int(rate * 0.35)
                    pcm_parts.append(b'\x00' * (gap_frames * channels * 2))
                    total_frames += gap_frames
        except Exception:
            self.state = 'ready' if self.pcm is not None else 'empty'
            raise
        self.raw_pcm = b''.join(pcm_parts)
        self.rate, self.channels = rate or 48000, channels or 1
        self.pcm, self.total = self._apply_speed(self.raw_pcm, self.channels, getattr(self, 'speed', 1.0), self.rate)
        self.cursor, self.state = 0, 'ready'
        self.meta = {'sequence': list(sequences), 'language': language,
                     'text_key': 'playlist_multi', 'entry': f'{len(sequences)} clips', 'archive': f'{language}-part0.pak'}
        return self.status()

    def open_and_play(self, paused=False):
        if self.pcm is None:
            raise ValueError('No recording loaded')
        if self.state == 'ended' or self.cursor >= self.total:
            if getattr(self, 'ab_loop', False) and getattr(self, 'ab_end_s', 0.0) > getattr(self, 'ab_start_s', 0.0) and self.rate > 0:
                self.cursor = min(max(0, int(self.ab_start_s * self.rate)), max(0, self.total - 1))
            else:
                self.cursor = 0
        self.close_device()
        if self.cursor >= self.total:
            self.cursor = 0
        align = self.channels * 2
        fmt = WaveFormat(1, self.channels, self.rate, self.rate * align, align, 16, 0)
        try:
            self.call('waveOutOpen', c.byref(self.handle), 0xffffffff, c.byref(fmt), 0, 0, 0)
            data = self.pcm[self.cursor * align:]
            self.buffer = c.create_string_buffer(data)
            self.header = WaveHeader(c.cast(self.buffer, c.c_void_p), len(data), 0, 0, 0, 0, None, 0)
            self.call('waveOutPrepareHeader', self.handle, c.byref(self.header), c.sizeof(self.header))
            self.prepared = True
            if paused:
                self.call('waveOutPause', self.handle)
            self.call('waveOutWrite', self.handle, c.byref(self.header), c.sizeof(self.header))
            self.state = 'paused' if paused else 'playing'
        except Exception:
            self.close_device()
            self.state = 'ready'
            raise

    def position(self):
        if not self.handle.value or not self.header:
            return self.cursor
        if self.header and self.header.flags & 1:
            self.state = 'ended'
            return self.total
        current = MMTime(); current.type = 2  # TIME_SAMPLES; driver can select another unit.
        self.call('waveOutGetPosition', self.handle, c.byref(current), c.sizeof(current))
        if current.type == 2:
            played = current.value.sample
        elif current.type == 1:
            played = current.value.ms * self.rate // 1000
        elif current.type == 4:
            played = current.value.byte // (self.channels * 2)
        else:
            raise OSError(f'Unsupported waveOut position unit {current.type}')
        return min(self.total, self.cursor + played)

    def status(self):
        was_playing = self.state == 'playing'
        position = self.position()
        ab_loop = getattr(self, 'ab_loop', False)
        ab_start_s = getattr(self, 'ab_start_s', 0.0)
        ab_end_s = getattr(self, 'ab_end_s', 0.0)
        if (
            was_playing
            and ab_loop
            and self.rate > 0
            and ab_end_s > ab_start_s
            and (self.state == 'ended' or (position / self.rate) >= ab_end_s)
        ):
            self.reset_stream()
            self.cursor = min(max(0, int(ab_start_s * self.rate)), max(0, self.total - 1))
            self.state = 'ready'
            self.open_and_play(paused=False)
            position = self.position()
        elif was_playing and getattr(self, 'loop_all', False) and self.state == 'ended' and self.total > 0:
            self.reset_stream()
            self.cursor = 0
            self.state = 'ready'
            self.open_and_play(paused=False)
            position = self.position()
        return {
            'state': self.state,
            'position_seconds': position / self.rate if self.rate else 0,
            'duration_seconds': self.total / self.rate if self.rate else 0,
            'recording': self.meta,
            'cache_bytes': getattr(self, 'clip_cache_bytes', 0),
            'cache_limit_bytes': getattr(self, 'max_cache_bytes', 128 * 1024 * 1024),
            'cache_clips': len(getattr(self, 'clip_cache', ())),
            'ab_start_s': ab_start_s,
            'ab_end_s': ab_end_s,
            'ab_loop': ab_loop,
        }

    def command(self, request):
        cmd = request.get('command')
        if cmd == 'preload':
            return self.preload(
                request['sequence'],
                request['language'],
                request.get('records', str(audio_probe.DEFAULT_RECORDS)),
                event_uid=request.get('event_uid'),
                context_key=request.get('context_key'),
            )
        if cmd == 'load':
            return self.load(
                request['sequence'],
                request['language'],
                request.get('records', str(audio_probe.DEFAULT_RECORDS)),
                event_uid=request.get('event_uid'),
                context_key=request.get('context_key'),
            )
        if cmd == 'load_playlist':
            return self.load_playlist(request['sequences'], request['language'], request.get('records', str(audio_probe.DEFAULT_RECORDS)))
        if cmd == 'play':
            self.open_and_play()
        elif cmd == 'pause':
            if self.state != 'playing' or self.position() >= self.total:
                raise ValueError('Recording is not playing')
            self.call('waveOutPause', self.handle); self.state = 'paused'
        elif cmd == 'resume':
            if self.state != 'paused':
                raise ValueError('Recording is not paused')
            self.call('waveOutRestart', self.handle); self.state = 'playing'
        elif cmd == 'stop':
            self.close_device(); self.cursor = 0; self.state = 'ready' if self.pcm is not None else 'empty'
        elif cmd == 'seek':
            if self.pcm is None:
                raise ValueError('No recording loaded')
            seconds = float(request['seconds'])
            if not math.isfinite(seconds) or seconds < 0 or seconds >= self.total / self.rate:
                raise ValueError('Seek is outside the recording')
            old = self.state
            self.reset_stream(); self.cursor = int(seconds * self.rate)
            self.state = 'ready'
            if old in ('playing', 'paused'):
                self.open_and_play(paused=old == 'paused')
        elif cmd == 'seek_ratio':
            if self.pcm is None:
                raise ValueError('No recording loaded')
            ratio = max(0.0, min(0.98, float(request['ratio'])))
            old = self.state
            self.reset_stream()
            self.cursor = int(ratio * self.total)
            if old == 'playing':
                self.state = 'ready'
                self.open_and_play(paused=False)
            elif old == 'paused':
                self.state = 'ready'
                self.open_and_play(paused=True)
            else:
                self.state = 'ready'
        elif cmd == 'set_speed':
            return self.set_speed(float(request['speed']))
        elif cmd == 'set_ab':
            self.ab_start_s = max(0.0, float(request.get('ab_start_s', 0.0)))
            self.ab_end_s = max(0.0, float(request.get('ab_end_s', 0.0)))
            self.ab_loop = bool(request.get('ab_loop', False))
        elif cmd == 'set_loop':
            self.loop_all = bool(request.get('loop', False))
        elif cmd == 'set_cache_limit':
            if 'max_bytes' in request:
                self.max_cache_bytes = max(0, int(request['max_bytes']))
            else:
                self.max_cache_bytes = max(0, int(float(request.get('max_mib', 128)) * 1024 * 1024))
            while self.clip_cache and (self.clip_cache_bytes > self.max_cache_bytes or self.max_cache_bytes == 0):
                _k, evicted = self.clip_cache.popitem(last=False)
                self.clip_cache_bytes = max(0, self.clip_cache_bytes - len(evicted['pcm']))
        elif cmd == 'clear_cache':
            self.clip_cache.clear()
            self.clip_cache_bytes = 0
        elif cmd == 'set_pak_index_cache':
            use_disk = bool(request.get('use_disk_cache', False))
            cdir = request.get('cache_dir')
            audio_probe._DISK_INDEX_CACHE_DIR = Path(cdir) if (use_disk and cdir) else None
        elif cmd == 'warmup':
            use_disk = bool(request.get('use_disk_cache', False))
            cdir = request.get('cache_dir')
            audio_probe._DISK_INDEX_CACHE_DIR = Path(cdir) if (use_disk and cdir) else None
            info = audio_probe.warmup_pak_index(
                languages=request.get('languages'),
                cache_dir=audio_probe._DISK_INDEX_CACHE_DIR,
            )
            st = self.status()
            st['warmup'] = info
            return st
        elif cmd != 'status':
            raise ValueError('Unknown command')
        return self.status()


def main():
    player = Player()
    try:
        while True:
            line = sys.stdin.readline()
            if not line:
                break
            try:
                request = json.loads(line.lstrip("\ufeff"))
                if not isinstance(request, dict):
                    raise ValueError('Expected a JSON object')
                if request.get('command') == 'quit':
                    player.close_device()
                    print(json.dumps({'ok': True, 'state': 'closed'}), flush=True)
                    return
                result = player.command(request)
                print(json.dumps({'ok': True, **result}, ensure_ascii=False), flush=True)
            except (ValueError, KeyError, TypeError, OSError, RuntimeError, zipfile.BadZipFile) as exc:
                print(json.dumps({'ok': False, 'error': str(exc)}, ensure_ascii=False), flush=True)
    finally:
        player.close_device()


if __name__ == '__main__':
    main()
