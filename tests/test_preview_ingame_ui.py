#!/usr/bin/env python3
"""Smoke test for standalone in-game UI preview adapter (tools/preview_ingame_ui.py)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.preview_ingame_ui import InGameUISession


class PreviewInGameUITest(unittest.TestCase):
    def test_load_hit_test_click_and_live_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch("profile_db.get_default_data_dir", return_value=Path(tmp)):
                sess = InGameUISession(real_audio=False)
                try:
                    self.assertIsNotNone(sess.vm)
                    base_cnt = len(sess.vm.root.get("g_events", []))
                    self.assertGreaterEqual(base_cnt, 10)

                    # Find Tab III button coordinates from g_rootMC and click via coordinates (hit_test + click_at)
                    btns = sess.vm.find_buttons_by_action("tab", 3)
                    self.assertEqual(len(btns), 1)
                    bx = float(btns[0].get("_x", 0)) + 20.0
                    by = float(btns[0].get("_y", 0)) + 15.0
                    clicked = sess.click_at(bx, by)
                    self.assertIsNotNone(clicked)
                    self.assertEqual(sess.vm.root.get("g_activeTab"), 3)

                    # Inject a live event and verify g_events grows
                    added = sess.inject_test_event()
                    self.assertEqual(added, 1)
                    self.assertEqual(len(sess.vm.root.get("g_events", [])), base_cnt + 1)

                    # Tick onEnterFrame + Spacebar + mouse wheel without errors
                    sess.wheel(-3)
                    sess.wheel(3)
                    sess.press_space()
                    sess.tick(16)
                finally:
                    sess.close()


if __name__ == "__main__":
    unittest.main()
