#!/usr/bin/env python3
"""Regression tests for P1-3: real audio duration in AppendLiveEventPack and >100-event live window."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments" / "08-core-dialogue-slice"))
sys.path.insert(0, str(ROOT / "tests"))

import build_p1_journal as bpj  # noqa: E402
from test_p1_journal_ui import AS2VM  # noqa: E402


class P13LiveDurationAndWindowTest(unittest.TestCase):
    def test_append_live_event_pack_uses_real_durations_when_provided(self) -> None:
        data = {
            "events": [],
            "conversations": [],
            "vocabulary": {},
            "voice_packs": [],
            "text_langs": [],
            "capture": {},
        }
        do_action = bpj.build_journal_do_action(data)
        vm = AS2VM(do_action)
        sep = "\x1f"
        added = vm.call_global(
            "fc_appendLiveEventPack",
            901,
            sep.join(["22.11.2026 23:00:00", "Игра: сессия", "npc", "conversation", "key_matched", "k_real_dur", "1750", "2340"]),
            sep.join(["Ян Птачек", "Hans Capon", "Jan Ptáček", "Jan Ptaszek"]),
            sep.join(["Привет", "Nazdar", "Hello", "Cześć", "", "", "", ""]),
        )
        self.assertTrue(added)
        ev = vm.root["g_events"][0]
        self.assertEqual(ev["seq"], 901)
        self.assertEqual(int(ev["cs_dur_ms"]), 1750)
        self.assertEqual(int(ev["en_dur_ms"]), 2340)

    def test_supervisor_live_window_supports_over_100_events(self) -> None:
        sup_src = (ROOT / "tools" / "journal_supervisor.py").read_text(encoding="utf-8")
        self.assertIn("ev_list[-250:]", sup_src)
        self.assertIn("cs_dur_ms", sup_src)
        self.assertIn("_probe_voice_dur_ms", sup_src)

    def test_ingame_as2_search_and_filter_modes(self) -> None:
        do_action = bpj.build_journal_do_action({
            "events": [
                {
                    "seq": 1, "time": "22.11.2026 20:07:28", "game_time": "Игра: 20:07",
                    "speaker_ru": "Генри", "speaker_en": "Henry", "speaker_cs": "Jindra", "speaker_pl": "Henryk",
                    "role": "protagonist", "source_kind": "conversation", "confidence": "key_matched",
                    "key": "k_henry", "cs_pak": "czech-part0.pak", "en_pak": "english-part0.pak",
                    "cs_dur_ms": 1500, "en_dur_ms": 1500, "saved": False, "study_status": "new",
                    "texts": {"ru": "Обвинить невиновного?", "cs": "Obvinit?", "en": "Accuse?"},
                },
                {
                    "seq": 2, "time": "22.11.2026 21:15:00", "game_time": "Игра: 21:15",
                    "speaker_ru": "Степан", "speaker_en": "Stepan", "speaker_cs": "Stepan", "speaker_pl": "Stepan",
                    "role": "npc", "source_kind": "conversation", "confidence": "key_matched",
                    "key": "k_stepan", "cs_pak": "czech-part0.pak", "en_pak": "english-part0.pak",
                    "cs_dur_ms": 1500, "en_dur_ms": 1500, "saved": False, "study_status": "new",
                    "texts": {"ru": "Лучше его.", "cs": "Raději jeho.", "en": "Better him."},
                },
            ],
            "conversations": [], "vocabulary": {}, "voice_packs": [], "text_langs": [], "capture": {},
        })
        vm = AS2VM(do_action)
        self.assertEqual(len(vm.root["g_viewIndices"]), 2)

        # Search by speaker name ("степан")
        vm.root["g_searchQuery"] = "степан"
        vm.call_global("handleAction", "cycle_search_mode", "1")  # all -> speaker
        self.assertEqual(vm.root["g_searchMode"], "speaker")
        self.assertEqual(list(vm.root["g_viewIndices"]), [1])

        # Search by date/hour ("20:07")
        vm.call_global("handleAction", "cycle_search_mode", "1")  # speaker -> datetime
        self.assertEqual(vm.root["g_searchMode"], "datetime")
        vm.root["g_searchQuery"] = "20:07"
        vm.call_global("rebuildViewList")
        self.assertEqual(list(vm.root["g_viewIndices"]), [0])

        # Clear search
        vm.call_global("handleAction", "clear_search", "1")
        self.assertEqual(vm.root["g_searchQuery"], "")
        self.assertEqual(len(vm.root["g_viewIndices"]), 2)


if __name__ == "__main__":
    unittest.main()
