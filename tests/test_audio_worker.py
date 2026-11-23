"""Real Windows output-device smoke test using silent synthetic PCM only."""
import ctypes
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'experiments' / '04-player-controls'))
from audio_worker import Player


class AudioWorkerLoadOrderTest(unittest.TestCase):
    def test_load_stops_current_clip_before_archive_read(self):
        player = Player.__new__(Player)
        player.pcm = None
        player.state = 'empty'
        player.clip_cache = {}
        player.max_cached_clips = 4
        events = []

        def read_entry(*_args):
            events.append('read')
            raise ValueError('synthetic stop after read marker')

        player.close_device = lambda: events.append('stop')
        with patch('audio_worker.audio_probe.read_entry', side_effect=read_entry):
            with self.assertRaisesRegex(ValueError, 'synthetic stop'):
                player.load(1, 'czech', 'unused.jsonl')

        self.assertEqual(events, ['stop', 'read'])
        self.assertEqual(player.state, 'empty')


class AudioWorkerFreshDeviceTest(unittest.TestCase):
    def test_play_opens_and_writes_to_a_fresh_device(self):
        calls = []

        class FakeWaveOut:
            def waveOutOpen(self, handle_ptr, *_args):
                calls.append('waveOutOpen')
                ctypes.cast(handle_ptr, ctypes.POINTER(ctypes.c_void_p)).contents.value = 7
                return 0

            def __getattr__(self, name):
                return lambda *_args: calls.append(name) or 0

        player = Player.__new__(Player)
        player.lib = FakeWaveOut()
        player.handle = ctypes.c_void_p()
        player.header = None
        player.prepared = False
        player.buffer = None
        player.pcm = bytes(48000 * 2)
        player.rate, player.channels, player.total, player.cursor = 48000, 1, 48000, 0
        player.state = 'ready'

        player.open_and_play()

        self.assertEqual(calls, ['waveOutOpen', 'waveOutPrepareHeader', 'waveOutWrite'])
        self.assertEqual(player.state, 'playing')

    def test_ab_loop_restarts_even_when_buffer_ended_near_b(self):
        player = Player()
        player.pcm = bytes(48000 * 2 * 2)  # 2.0s
        player.rate, player.channels, player.total = 48000, 1, 96000
        player.state = 'ready'
        try:
            player.command({'command': 'set_ab', 'ab_start_s': 1.0, 'ab_end_s': 1.95, 'ab_loop': True})
            player.command({'command': 'play'})
            # Simulate waveOut buffer finishing (WHDR_DONE) between 200ms UI polls
            player.header.flags |= 1
            st = player.status()
            self.assertEqual(st['state'], 'playing')
            self.assertGreaterEqual(st['position_seconds'], 0.95)
            self.assertLess(st['position_seconds'], 1.5)
        finally:
            player.close_device()

    def test_full_repeat_loop_restarts_from_zero_when_ended(self):
        player = Player()
        player.pcm = bytes(48000 * 2 * 2)  # 2.0s
        player.rate, player.channels, player.total = 48000, 1, 96000
        player.state = 'ready'
        try:
            player.command({'command': 'set_loop', 'loop': True})
            player.command({'command': 'play'})
            player.header.flags |= 1  # Simulate buffer finishing
            st = player.status()
            self.assertEqual(st['state'], 'playing')
            self.assertLess(st['position_seconds'], 0.5)
        finally:
            player.close_device()


class AudioWorkerDeviceTest(unittest.TestCase):
    def test_pause_seek_resume_and_stop(self):
        player = Player()
        player.pcm = bytes(48000 * 2 * 5)
        player.rate, player.channels, player.total, player.state = 48000, 1, 240000, 'ready'
        try:
            player.command({'command': 'play'})
            time.sleep(.4)
            before = player.command({'command': 'pause'})
            time.sleep(.4)
            after = player.command({'command': 'status'})
            self.assertEqual(after['state'], 'paused')
            self.assertLess(abs(after['position_seconds'] - before['position_seconds']), .08)
            seek = player.command({'command': 'seek', 'seconds': 2.0})
            self.assertEqual(seek['state'], 'paused')
            self.assertAlmostEqual(seek['position_seconds'], 2.0, delta=.1)
            player.command({'command': 'resume'})
            time.sleep(.3)
            self.assertGreater(player.command({'command': 'status'})['position_seconds'], 2.1)
            stopped = player.command({'command': 'stop'})
            self.assertEqual((stopped['state'], stopped['position_seconds']), ('ready', 0))
        finally:
            player.close_device()

    def test_full_repeat_loop_restarts_from_zero_when_ended(self):
        player = Player()
        player.pcm = bytes(48000 * 2 * 2)  # 2.0s
        player.rate, player.channels, player.total = 48000, 1, 96000
        player.state = 'ready'
        try:
            player.command({'command': 'set_loop', 'loop': True})
            player.command({'command': 'play'})
            player.header.flags |= 1  # Simulate buffer finishing
            st = player.status()
            self.assertEqual(st['state'], 'playing')
            self.assertLess(st['position_seconds'], 0.5)
        finally:
            player.close_device()


if __name__ == '__main__':
    unittest.main()
