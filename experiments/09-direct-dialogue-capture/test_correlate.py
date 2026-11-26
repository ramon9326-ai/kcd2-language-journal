import unittest

from correlate import correlate


def event(uid, source, ms, **fields):
    return {"uid": uid, "source": source, "text_key": "line_1",
            "source_time": f"2026-11-23 20:00:00.{ms:03d}", **fields}


class CorrelationTests(unittest.TestCase):
    def test_repaints_without_occurrence_id_remain_ambiguous(self):
        rows = [event("s1", "subtitle", 5), event("s2", "subtitle", 9),
                event("v", "speaklog", 12)]
        result = correlate(rows, "game-1")
        self.assertEqual(result["status_counts"]["ambiguous"], 2)
        self.assertEqual(result["status_counts"]["speaklog_ambiguous"], 1)

    def test_two_real_occurrences_preserve_both_voice_records(self):
        rows = [event("s1", "subtitle", 5), event("s2", "subtitle", 509),
                event("v1", "speaklog", 8), event("v2", "speaklog", 512)]
        result = correlate(rows, "game-1")
        self.assertEqual([link["voice_uid"] for link in result["links"]], ["v1", "v2"])

    def test_simultaneous_speakers_require_shared_identity(self):
        sub = event("s", "subtitle", 5, speaker_id="npc:a")
        voices = [event("v", "speaklog", 8, speaker_id="npc:b"),
                  event("w", "speaklog", 8, speaker_id="npc:a")]
        self.assertEqual(correlate([sub, *voices], "g")["links"][0]["voice_uid"], "w")
        for row in voices:
            del row["speaker_id"]
        self.assertEqual(correlate([sub, *voices], "g")["links"][0]["status"], "ambiguous")

    def test_key_mismatch_requires_proven_occurrence_id(self):
        sub = event("s", "subtitle", 1)
        voice = event("v", "speaklog", 3)
        voice["text_key"] = "different_key"
        self.assertEqual(correlate([sub, voice], "g")["links"][0]["status"], "subtitle_only")
        sub["occurrence_id"] = voice["occurrence_id"] = "engine_occ"
        self.assertEqual(correlate([sub, voice], "g")["links"][0]["status"], "occurrence_id")

    def test_shared_occurrence_defines_repaint_unless_it_conflicts(self):
        rows = [event("s1", "subtitle", 1, occurrence_id="o", speaker_arg="Henry"),
                event("s2", "subtitle", 2, occurrence_id="o", speaker_arg="Henry"),
                event("v", "speaklog", 3, occurrence_id="o")]
        self.assertEqual(correlate(rows, "g")["status_counts"]["repaint_same_occurrence_id"], 2)
        rows[1]["speaker_arg"] = "Other"
        self.assertEqual(correlate(rows, "g")["status_counts"]["ambiguous"], 2)

    def test_profile_playthrough_session_and_generation_are_isolated(self):
        for field in ("profile_id", "playthrough_id", "session_id", "history_generation"):
            with self.subTest(field=field):
                sub = event("s", "subtitle", 1, occurrence_id="o", **{field: "old"})
                voice = event("v", "speaklog", 2, occurrence_id="o", **{field: "new"})
                self.assertEqual(correlate([sub, voice], "g")["links"][0]["status"], "subtitle_only")

    def test_delivery_duplicate_requires_same_uid_and_same_payload(self):
        first = event("s", "subtitle", 1)
        second = event("s2", "subtitle", 1)
        result = correlate([first, first.copy(), second], "g")
        self.assertEqual(result["repeated_deliveries"], 1)
        self.assertEqual(result["source_counts"]["subtitle"], 2)
        with self.assertRaises(ValueError):
            correlate([first, {**first, "text_key": "collision"}], "g")

    def test_missing_key_and_uncertain_choice_remain_raw(self):
        sub = event("s", "subtitle", 1)
        del sub["text_key"]
        choice = {"uid": "choice", "source": "choice", "choice_status": "uncertain"}
        result = correlate([sub, choice, event("v", "speaklog", 2)], "g")
        self.assertEqual(result["source_counts"]["choice"], 1)
        self.assertEqual(len(result["links"]), 1)
        self.assertEqual(result["links"][0]["status"], "subtitle_only")


if __name__ == "__main__":
    unittest.main()
