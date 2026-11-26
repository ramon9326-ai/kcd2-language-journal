"""Mandatory regression tests for the 2026-11-23 KCD2 Language Journal TZ."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

from conversation_grouping import build_conversation_groups  # noqa: E402
from journal_store import JournalStore, classify_speech_event  # noqa: E402
from journal_supervisor import sync_game_lua_state  # noqa: E402
from profile_db import JournalDatabase  # noqa: E402


class TzNov23RegressionTests(unittest.TestCase):
    def test_one_scene_two_npcs_not_split_on_name_change(self) -> None:
        """Zuzana, Magdalena, and Henry in one confirmed scene stay in one group with both NPC participants."""
        evs = [
            {
                "event_uid": "ev_1",
                "profile_id": "p1",
                "playthrough_id": "pt1",
                "session_id": "s1",
                "sequence_in_profile": 75,
                "world_datetime": "23.11.2026 11:44:55",
                "source_kind": "conversation",
                "role": "npc",
                "scene_group": "legacy_of_the_forge",
                "speaker_ru": "NPC (magdalena)",
                "speaker_address_ephemeral": "0x000002661D37B0D0",
                "text_key": "uvod_magdalena_jsem_rada__RDFg",
                "voice_path": "Localization/dialog/kutnohorsko/legacy_of_the_forge/uchazec/amil_uvod_magdalena_jsem_rada__RDFg",
            },
            {
                "event_uid": "ev_2",
                "profile_id": "p1",
                "playthrough_id": "pt1",
                "session_id": "s1",
                "sequence_in_profile": 76,
                "world_datetime": "23.11.2026 11:44:57",
                "source_kind": "conversation",
                "role": "protagonist",
                "scene_group": "legacy_of_the_forge",
                "speaker_ru": "Генри (Герой)",
                "speaker_address_ephemeral": "0x000002661D38BA70",
                "text_key": "uvod_henry_jako_od_maminky_xh8R",
                "voice_path": "Localization/dialog/kutnohorsko/legacy_of_the_forge/uchazec/tmck_uvod_henry_jako_od_maminky_xh8R",
            },
            {
                "event_uid": "ev_3",
                "profile_id": "p1",
                "playthrough_id": "pt1",
                "session_id": "s1",
                "sequence_in_profile": 90,
                "world_datetime": "23.11.2026 11:45:13",
                "source_kind": "conversation",
                "role": "npc",
                "scene_group": "legacy_of_the_forge",
                "speaker_ru": "NPC (zuzana)",
                "speaker_address_ephemeral": "0x000002661D37B0D0",
                "text_key": "uvod_zuzana_a_ted_uz_vo_t_NP0r",
                "voice_path": "Localization/dialog/kutnohorsko/legacy_of_the_forge/uchazec/amil_uvod_zuzana_a_ted_uz_vo_t_NP0r",
            },
        ]
        groups = build_conversation_groups(evs)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["event_sequences"], [75, 76, 90])
        self.assertTrue(groups[0]["has_hero"])
        self.assertIn("NPC (magdalena)", groups[0]["participants"])
        self.assertIn("NPC (zuzana)", groups[0]["participants"])

    def test_unrelated_scenes_same_scene_prefix_not_merged(self) -> None:
        """Similar scene_group prefixes do not merge unrelated NPC scenes."""
        evs = [
            {
                "event_uid": "ev_a",
                "profile_id": "p1",
                "playthrough_id": "pt1",
                "session_id": "s1",
                "sequence_in_profile": 1,
                "world_datetime": "23.11.2026 10:00:00",
                "source_kind": "conversation",
                "role": "npc",
                "scene_group": "pocestny",
                "speaker_ru": "NPC (jimbo)",
                "speaker_address_ephemeral": "0xAAA1",
            },
            {
                "event_uid": "ev_b",
                "profile_id": "p1",
                "playthrough_id": "pt1",
                "session_id": "s1",
                "sequence_in_profile": 2,
                "world_datetime": "23.11.2026 10:01:00",
                "source_kind": "conversation",
                "role": "npc",
                "scene_group": "pocestny_branch",
                "speaker_ru": "NPC (stepan)",
                "speaker_address_ephemeral": "0xBBB2",
            },
        ]
        groups = build_conversation_groups(evs)
        self.assertEqual(len(groups), 2)

    def test_npc_line_mentions_henry_not_protagonist(self) -> None:
        """Key mentioning henry/jindr (e.g. uvod_magdalena_jindro_to__WTpu) must NOT be attributed to protagonist."""
        cls1 = classify_speech_event(
            "Localization/dialog/kutnohorsko/legacy_of_the_forge/uchazec/amil_uvod_magdalena_jindro_to__WTpu",
            "uvod_magdalena_jindro_to__WTpu",
            speaker_address="0x000002661D37B0D0",
        )
        self.assertEqual(cls1["role"], "npc")
        self.assertNotIn("Генри", cls1["speaker_ru"])

        cls2 = classify_speech_event(
            "Localization/dialog/kutnohorsko/legacy_of_the_forge/uchazec/amil_uvod_magdalena_ty_ses_kov_YR76",
            "uvod_magdalena_ty_ses_kov_YR76",
            speaker_address="0x000002661D37B0D0",
        )
        self.assertEqual(cls2["role"], "npc")

    def test_speaker_memory_address_not_cross_session(self) -> None:
        """Same ephemeral memory address across two different sessions must NOT propagate speaker identity."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            store = JournalStore(
                history_path=base / "h.jsonl",
                vocab_path=base / "v.json",
                seed_path=base / "missing.jsonl",
            )
            store.events = [
                {
                    "sequence_in_log": 1,
                    "session_id": "sess_A",
                    "speaker_address_ephemeral": "0xDEADBEEF",
                    "speaker_unresolved": False,
                    "speaker_ru": "Ян Птачек (NPC)",
                    "speaker_en": "Hans Capon (NPC)",
                    "speaker_cs": "Jan Ptáček (NPC)",
                    "speaker_pl": "Jan Ptaszek (NPC)",
                    "role": "npc",
                    "speaker_id": "npc:ptac",
                    "voice_actor_prefix": "luke",
                },
                {
                    "sequence_in_log": 2,
                    "session_id": "sess_B",
                    "speaker_address_ephemeral": "0xDEADBEEF",
                    "speaker_unresolved": True,
                    "speaker_ru": "NPC #BEEF",
                    "speaker_en": "Speaker #BEEF (NPC)",
                    "speaker_cs": "Mluvčí #BEEF (NPC)",
                    "speaker_pl": "Rozmówca #BEEF (NPC)",
                    "role": "npc",
                    "voice_actor_prefix": "other",
                },
            ]
            store._propagate_speakers_by_address([store.events[1]])
            self.assertTrue(store.events[1]["speaker_unresolved"])
            self.assertEqual(store.events[1]["speaker_ru"], "NPC #BEEF")

    def test_ctrl_guard_and_dog_short_interactions(self) -> None:
        """Ctrl short interactions with guard and dog classify as quick_interaction and group properly."""
        cls_guard = classify_speech_event(
            "Localization/dialog/open_world/reakce_na_stav_hrace/pdea_npc__straz_zdr_dobrej_den_70pz",
            "npc__straz_zdr_dobrej_den_70pz",
            "0x000002674DBF6EE0",
        )
        cls_henry_dog = classify_speech_event(
            "Localization/dialog/open_world/dog/tmck_ovla_henry_hledej_qfXj",
            "ovla_henry_hledej_qfXj",
            "0x00000267D626B440",
        )
        cls_dog = classify_speech_event(
            "Localization/dialog/open_world/dog/anim_ovla_vorech__yJjq",
            "ovla_vorech__yJjq",
            "0x00000267FE9F1070",
        )
        self.assertEqual(cls_guard["source_kind"], "quick_interaction")
        self.assertEqual(cls_henry_dog["source_kind"], "quick_interaction")
        self.assertEqual(cls_henry_dog["role"], "protagonist")
        self.assertEqual(cls_dog["source_kind"], "quick_interaction")

        evs = [
            {**cls_henry_dog, "event_uid": "d1", "profile_id": "p", "playthrough_id": "pt", "session_id": "s1", "sequence_in_profile": 1, "world_datetime": "23.11.2026 11:49:36"},
            {**cls_dog, "event_uid": "d2", "profile_id": "p", "playthrough_id": "pt", "session_id": "s1", "sequence_in_profile": 2, "world_datetime": "23.11.2026 11:49:37"},
        ]
        groups = build_conversation_groups(evs)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["group_kind"], "quick_interaction")
        self.assertEqual(groups[0]["event_sequences"], [1, 2])

    def test_player_choice_distinct_from_spoken_line(self) -> None:
        """Player choice event stays distinct from spoken dialogue_speech and has no voice_path."""
        from desktop.app import MainWindow
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            db = JournalDatabase(base / "journal.db")
            choice_ev = db.append_event({
                "text_key": "choice_node_42",
                "source_kind": "player_choice",
                "interaction_type": "player_choice",
                "role": "protagonist",
                "speaker_ru": "Генри (Герой)",
                "choice_node_id": "node_42",
                "translations": {"Russian": ["Спросить про кузницу"], "English": ["Ask about the forge"]},
            })
            spoken_ev = db.append_event({
                "text_key": "uvod_henry_proc_to_tady_v_mol0",
                "voice_path": "Localization/dialog/kutnohorsko/legacy_of_the_forge/uchazec/tmck_uvod_henry_proc_to_tady_v_mol0",
                "source_kind": "conversation",
                "interaction_type": "dialogue_speech",
                "role": "protagonist",
                "speaker_ru": "Генри (Герой)",
                "linked_event_uid": choice_ev["event_uid"],
                "translations": {"Russian": ["Почему здесь всё так?"], "English": ["Why is everything like this?"]},
            })
            win = MainWindow(db_path=base / "journal.db", game_dir=None, migrate_legacy=False)
            win.tabs.setCurrentWidget(win.tab_convs)
            self.assertGreaterEqual(win.conv_lines.count(), 2)
            self.assertIn("Генри (Выбор)", win.conv_lines.item(0).text())
            win.conv_lines.setCurrentRow(0)
            self.assertFalse(win.conv_sides[0]["play"].isEnabled())
            win.close()

    def test_ambient_two_npc_scene_and_individual_speakers(self) -> None:
        """Two-NPC ambient scene is grouped as ambient_scene, while isolated ambient lines are not falsely merged."""
        evs = [
            {
                "event_uid": "a1", "profile_id": "p", "playthrough_id": "pt", "session_id": "s1",
                "sequence_in_profile": 1, "world_datetime": "23.11.2026 12:03:45",
                "source_kind": "ambient_npc", "interaction_type": "ambient_speech", "role": "ambient",
                "scene_group": "gossip_a_situace", "speaker_ru": "Мир / NPC #B4F0 (Фон)",
                "speaker_address_ephemeral": "0xB4F0",
            },
            {
                "event_uid": "a2", "profile_id": "p", "playthrough_id": "pt", "session_id": "s1",
                "sequence_in_profile": 2, "world_datetime": "23.11.2026 12:03:46",
                "source_kind": "ambient_npc", "interaction_type": "ambient_speech", "role": "ambient",
                "scene_group": "gossip_a_situace", "speaker_ru": "Мир / NPC #26B0 (Фон)",
                "speaker_address_ephemeral": "0x26B0",
            },
            {
                "event_uid": "a3", "profile_id": "p", "playthrough_id": "pt", "session_id": "s1",
                "sequence_in_profile": 3, "world_datetime": "23.11.2026 12:05:00",
                "source_kind": "ambient_npc", "interaction_type": "ambient_speech", "role": "ambient",
                "scene_group": "samomluva_obecna", "speaker_ru": "Мир / NPC #9999 (Фон)",
                "speaker_address_ephemeral": "0x9999",
            },
        ]
        groups = build_conversation_groups(evs)
        amb_scenes = [g for g in groups if g["group_kind"] == "ambient_scene"]
        self.assertEqual(len(amb_scenes), 1)
        self.assertEqual(amb_scenes[0]["event_sequences"], [1, 2])

    def test_duplicate_phrase_spoken_twice_is_preserved(self) -> None:
        """Identical phrase spoken at different times is NOT dropped as a duplicate."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            store = JournalStore(history_path=base / "h.jsonl", vocab_path=base / "v.json", seed_path=base / "missing.jsonl")
            lines = [
                "[2026-11-23 11:50:00.000] [INFO   ] :: SpeakLog: Localization/dialog/open_world/samomluva/a_key1 key 'a_key1' volume '100' (speaker 0x1111)",
                "[2026-11-23 11:55:00.000] [INFO   ] :: SpeakLog: Localization/dialog/open_world/samomluva/a_key1 key 'a_key1' volume '100' (speaker 0x1111)",
            ]
            added = store.ingest_speaklog_lines(lines, record_ambient=True, dedup_ambient=False)
            self.assertEqual(len(added), 2)
            self.assertEqual(len(store.events), 2)

    def test_group_override_survives_restart_export_import(self) -> None:
        """Manual split and speaker_fix overrides survive DB reopen and .kcdlj export/import."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            db1 = JournalDatabase(base / "db1.db")
            e1 = db1.append_event({"world_datetime": "23.11.2026 11:00:00", "scene_group": "q1", "speaker_ru": "NPC (a)", "text_key": "q1_a_1"})
            e2 = db1.append_event({"world_datetime": "23.11.2026 11:00:05", "scene_group": "q1", "speaker_ru": "NPC (a)", "text_key": "q1_a_2"})
            db1.add_group_override("split", e2["event_uid"], {})
            db1.add_group_override("speaker_fix", e2["event_uid"], {"speaker_ru": "Стражник (NPC)", "role": "npc"})

            # Restart (reopen DB)
            db1_reopen = JournalDatabase(base / "db1.db")
            groups = db1_reopen.get_conversation_groups()
            self.assertEqual(len(groups), 2)
            self.assertEqual(groups[1]["events"][0]["speaker_ru"], "Стражник (NPC)")

            # Export & import into fresh DB
            kcdlj = base / "p.kcdlj"
            db1_reopen.export_profile_kcdlj("default", kcdlj)
            db2 = JournalDatabase(base / "db2.db")
            res = db2.import_profile_kcdlj(kcdlj, mode="new")
            self.assertTrue(res["ok"])
            new_pid = res["profile_id"]
            pts = db2.list_playthroughs(new_pid)
            groups2 = db2.get_conversation_groups(profile_id=new_pid, playthrough_id=pts[0]["playthrough_id"])
            self.assertEqual(len(groups2), 2)

    def test_desktop_ingame_group_ids_consistent(self) -> None:
        """Desktop and in-game lj_live_events.xml receive identical conversation_group_id and order."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            gdir = base / "game"
            (gdir / "Localization").mkdir(parents=True)
            db = JournalDatabase(base / "j.db")
            from profile_db import save_capture_settings
            save_capture_settings({"ui_mode": "classic_scaleform"}, base)
            db.append_event({"world_datetime": "23.11.2026 11:44:55", "scene_group": "forge", "speaker_ru": "NPC (magdalena)", "text_key": "k1"})
            db.append_event({"world_datetime": "23.11.2026 11:44:57", "scene_group": "forge", "speaker_ru": "Генри (Герой)", "role": "protagonist", "text_key": "k2"})
            desktop_groups = db.get_conversation_groups()
            self.assertEqual(len(desktop_groups), 1)
            expected_gid = desktop_groups[0]["conversation_group_id"]

            ok = sync_game_lua_state(db, gdir)
            self.assertTrue(ok)
            xml_txt = (gdir / "Mods" / "lj_uiprobe" / "Data" / "Libs" / "UI" / "lj_live_events.xml").read_text(encoding="utf-8")
            self.assertIn(f'conv_gid="{expected_gid}"', xml_txt)

    def test_grouping_profiles_and_sessions_isolated(self) -> None:
        """Events in different profiles/sessions never merge into the same conversation group."""
        evs = [
            {"event_uid": "1", "profile_id": "p1", "playthrough_id": "pt1", "session_id": "s1", "sequence_in_profile": 1, "world_datetime": "23.11.2026 11:00:00", "source_kind": "conversation", "scene_group": "q1", "speaker_ru": "NPC (a)"},
            {"event_uid": "2", "profile_id": "p2", "playthrough_id": "pt2", "session_id": "s1", "sequence_in_profile": 2, "world_datetime": "23.11.2026 11:00:05", "source_kind": "conversation", "scene_group": "q1", "speaker_ru": "NPC (a)"},
            {"event_uid": "3", "profile_id": "p1", "playthrough_id": "pt1", "session_id": "s2", "sequence_in_profile": 3, "world_datetime": "23.11.2026 11:00:10", "source_kind": "conversation", "scene_group": "q1", "speaker_ru": "NPC (a)"},
        ]
        groups = build_conversation_groups(evs)
        self.assertEqual(len(groups), 3)

    def test_audio_event_uid_mapping_unchanged(self) -> None:
        """Reclassifying an event preserves event_uid, text_key, and voice_path for audio playback."""
        with tempfile.TemporaryDirectory() as t:
            base = Path(t)
            db = JournalDatabase(base / "j.db")
            from profile_db import save_capture_settings
            save_capture_settings({"ui_mode": "classic_scaleform"}, base)
            ins = db.append_event({
                "event_uid": "ev_fixed_uid_1",
                "voice_path": "Localization/dialog/kutnohorsko/legacy_of_the_forge/uchazec/amil_uvod_magdalena_ty_ses_kov_YR76",
                "text_key": "uvod_magdalena_ty_ses_kov_YR76",
                "role": "protagonist",
                "speaker_ru": "Генри (Герой)",
            })
            db.reclassify_events()
            ev = db.get_event_by_uid(ins["event_uid"])
            self.assertEqual(ev["event_uid"], "ev_fixed_uid_1")
            self.assertEqual(ev["text_key"], "uvod_magdalena_ty_ses_kov_YR76")
            self.assertEqual(ev["voice_path"], "Localization/dialog/kutnohorsko/legacy_of_the_forge/uchazec/amil_uvod_magdalena_ty_ses_kov_YR76")
            self.assertEqual(ev["role"], "npc")


if __name__ == "__main__":
    unittest.main()
