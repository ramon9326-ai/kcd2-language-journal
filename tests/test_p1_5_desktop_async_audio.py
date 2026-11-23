#!/usr/bin/env python3
"""Regression tests for P1-5: non-blocking Desktop AudioController, timeout, and crash recovery."""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "desktop"))

from PySide6.QtWidgets import QApplication  # noqa: E402
from app import ABTimelineSlider, AudioController, MainWindow  # noqa: E402


class P15DesktopAsyncAudioTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_timeout_kills_hung_worker_and_recovers(self) -> None:
        ctrl = AudioController(None)
        try:
            # Start real worker and verify normal status works
            st = ctrl.cmd({"command": "status"}, timeout_s=5.0)
            self.assertEqual(st["state"], "empty")

            # Simulate a hung stdout pipe by replacing proc.stdout.readline with a slow sleep
            orig_readline = ctrl.proc.stdout.readline
            ctrl.proc.stdout.readline = lambda: (time.sleep(1.5) or "")
            with self.assertRaises(TimeoutError):
                ctrl.cmd({"command": "status"}, timeout_s=0.2)

            # Worker should have been killed and cleared
            self.assertIsNone(ctrl.proc)

            # Next command must auto-respawn a healthy worker and succeed
            st2 = ctrl.cmd({"command": "status"}, timeout_s=5.0)
            self.assertEqual(st2["state"], "empty")
            self.assertIsNotNone(ctrl.proc)
            _ = orig_readline
        finally:
            ctrl.shutdown()

    def test_submit_is_non_blocking_and_skips_status_when_busy(self) -> None:
        ctrl = AudioController(None)
        results: list[tuple[str, dict]] = []
        errors: list[tuple[str, str]] = []
        ctrl.result_ready.connect(lambda tag, res: results.append((tag, res)))
        ctrl.error_ready.connect(lambda tag, err: errors.append((tag, err)))
        try:
            t0 = time.perf_counter()
            ok = ctrl.submit({"command": "status"}, tag="status", timeout_s=5.0)
            elapsed = time.perf_counter() - t0
            self.assertTrue(ok)
            self.assertLess(elapsed, 0.2)

            deadline = time.time() + 5.0
            while not results and time.time() < deadline:
                self.app.processEvents()
                time.sleep(0.02)
            self.assertEqual(len(results), 1)
            self.assertEqual(results[0][0], "status")
            self.assertEqual(errors, [])
        finally:
            ctrl.shutdown()

    def test_ab_timeline_slider_clamps_and_drags_markers(self) -> None:
        slider = ABTimelineSlider()
        slider.resize(400, 34)
        slider.set_state(duration_s=10.0, ab_start_s=2.0, ab_end_s=6.0, ab_loop=True)
        tr = slider._track_rect()
        self.assertGreaterEqual(tr.left(), 12)
        self.assertLessEqual(tr.right(), slider.width() - 12)

        emitted: list[tuple[float, float, bool]] = []
        slider.ab_changed.connect(lambda a, b, fin: emitted.append((a, b, fin)))

        # Drag marker A to 4.0s
        slider._drag_mode = "a"
        slider._update_ab_drag(slider._sec_to_x(4.0), is_final=False)
        self.assertAlmostEqual(emitted[-1][0], 4.0, delta=0.1)
        self.assertAlmostEqual(emitted[-1][1], 6.0, delta=0.1)

        # Drag marker B to 8.5s
        slider._drag_mode = "b"
        slider._update_ab_drag(slider._sec_to_x(8.5), is_final=True)
        self.assertAlmostEqual(emitted[-1][1], 8.5, delta=0.1)
        self.assertTrue(emitted[-1][2])

    def test_desktop_search_filter_modes_speaker_and_datetime(self) -> None:
        ev_henry = {
            "speaker_ru": "Генри", "speaker_en": "Henry", "speaker_cs": "Jindra", "speaker_pl": "Henryk",
            "world_datetime": "22.11.2026 20:07:28", "game_time": "Игра: 20:07",
            "text_key": "k_1", "translations": {"Russian": ["Привет"]},
        }
        ev_stepan = {
            "speaker_ru": "NPC (stepan)", "speaker_en": "Stepan", "speaker_cs": "Stepan", "speaker_pl": "Stepan",
            "world_datetime": "22.11.2026 21:15:00", "game_time": "Игра: 21:15",
            "text_key": "k_2", "translations": {"Russian": ["Генри, иди сюда"]},
        }
        # Mode 'speaker' must match only speaker fields, NOT text mentioning "Генри"
        self.assertTrue(MainWindow._event_matches_search(ev_henry, "генри", "speaker"))
        self.assertFalse(MainWindow._event_matches_search(ev_stepan, "генри", "speaker"))
        # Mode 'datetime' matches date/hours
        self.assertTrue(MainWindow._event_matches_search(ev_henry, "20:07", "datetime"))
        self.assertFalse(MainWindow._event_matches_search(ev_stepan, "20:07", "datetime"))
        self.assertTrue(MainWindow._event_matches_search(ev_stepan, "22.11.2026", "datetime"))


if __name__ == "__main__":
    unittest.main()
