import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from observe import MAX_LINE_BYTES, Reader, compare, decode


class ObserverTests(unittest.TestCase):
    def test_repeated_keys_are_kept_without_claiming_one_to_one(self):
        def event(source, uid, milliseconds):
            return {
                "source": source, "uid": uid, "text_key": "same",
                "source_time": f"2026-11-23 19:00:00.{milliseconds:03d}",
                "speaker_arg": "@char_one", "is_player": False,
                "voice_path": "Localization/dialog/open_world/example",
                "observed_ns": None,
            }

        events = [event("subtitle", "s1", 0), event("subtitle", "s2", 500),
                  event("speaklog", "v1", 3)]
        broad = compare(events, None, None, 2)
        self.assertEqual(broad["correlation"]["subtitle"], {"ambiguous": 2})
        narrow = compare(events, None, None, 0.1)
        self.assertEqual(narrow["pair_uids"], [["s1", "v1"]])
        self.assertEqual(narrow["counts"]["subtitle"], 2)

    def test_choice_close_is_uncertain_and_has_no_spoken_key(self):
        row = decode("choice", '{"options":["@choice_1"],"selected_idx":0}')
        self.assertEqual(row["choice_status"], "uncertain")
        self.assertNotIn("text_key", row)
        self.assertEqual(row["option_at_index"], "@choice_1")

    def test_scene_parser_keeps_request_source_with_spaces(self):
        row = decode("scene", "[LJ_DIRECT_SCENE] 2 4 in_dialog_or_monologue handle Example name")
        self.assertEqual(row["probe_sequence"], 4)
        self.assertEqual(row["dialog_request_source_name"], "Example name")

    def test_live_reader_ignores_history_and_keeps_fresh_partial_record(self):
        def record(key):
            return json.dumps({"text": f"@{key}"}).encode()

        with TemporaryDirectory() as temp:
            path = Path(temp) / "subtitle.jsonl"
            path.write_bytes(record("old") + b"\n" + record("old_partial"))
            reader = Reader("subtitle", path, "test", historical=False)
            self.assertEqual(list(reader.poll()), [])
            fresh = record("fresh")
            with path.open("ab") as stream:
                stream.write(b"\n" + fresh[:5])
            self.assertEqual(list(reader.poll()), [])
            with path.open("ab") as stream:
                stream.write(fresh[5:] + b"\n")
            self.assertEqual([row["text_key"] for row in reader.poll()], ["fresh"])
            self.assertEqual(list(reader.poll()), [])

    def test_invalid_and_oversized_records_do_not_hide_valid_data(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "subtitles.jsonl"
            path.write_bytes(b"{bad}\n" + b"x" * (MAX_LINE_BYTES + 20) + b'\n{"text":"@ok"}\n')
            reader = Reader("subtitle", path, "test", historical=True)
            self.assertEqual([row["text_key"] for row in reader.poll()], ["ok"])
            self.assertEqual(reader.issues, {"decode_error": 1, "oversized_line": 1})

    def test_new_file_after_rotation_has_new_source_uid(self):
        with TemporaryDirectory() as temp:
            path = Path(temp) / "subtitles.jsonl"
            payload = b'{"text":"@same"}\n'
            path.write_bytes(payload)
            reader = Reader("subtitle", path, "test", historical=True)
            first = list(reader.poll())[0]
            path.rename(path.with_suffix(".old"))
            path.write_bytes(payload)
            second = list(reader.poll())[0]
            self.assertNotEqual(first["uid"], second["uid"])
            self.assertEqual(reader.issues["file_reset"], 1)


if __name__ == "__main__":
    unittest.main()
