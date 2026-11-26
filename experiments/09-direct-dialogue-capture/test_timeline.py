import unittest

from timeline import analyze


BASE = {"text_key": "line", "source_time": "2026-11-23 20:00:00.000",
        "voice_path": "dialog/line", "speaker_address_ephemeral": "0x123"}


class TimelineTests(unittest.TestCase):
    def test_speaker_and_source_time_must_match_before_using_desktop_uid(self):
        voice = {**BASE, "source": "speaklog", "observed_ns": 1_000_000}
        db = {**BASE, "source": "db", "observed_ns": 3_000_000, "event_uid": "db_1"}
        rendered = {"kind": "replica_visible", "observed_ns": 7_000_000, "event_uid": "db_1"}
        result = analyze([voice], [db], [rendered])
        self.assertEqual(result["counts"], {"sqlite_matched": 1, "desktop_matched": 1})
        self.assertEqual(result["phases_ms"]["speaklog_read_to_desktop_row_paint"]["median"], 6)
        db["speaker_address_ephemeral"] = "0xabc"
        self.assertEqual(analyze([voice], [db], [rendered])["counts"], {"not_observed_in_db": 1})

    def test_group_counter_is_not_a_rendered_replica(self):
        voice = {**BASE, "source": "speaklog", "observed_ns": 1_000_000}
        db = {**BASE, "source": "db", "observed_ns": 3_000_000, "event_uid": "db_1"}
        group = {"kind": "conversation_count_visible", "observed_ns": 5_000_000, "event_uid": "db_1"}
        self.assertEqual(analyze([voice], [db], [group])["counts"], {"sqlite_matched": 1})


if __name__ == "__main__":
    unittest.main()
