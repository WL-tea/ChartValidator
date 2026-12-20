import json
from pathlib import Path
import tempfile
import unittest

from chartvalidator.inputs import members_of
from chartvalidator.metadata import check_song, find_songlist
from chartvalidator.repairs import coerce_fields


class SonglistRepairTests(unittest.TestCase):
    def test_version_accepts_arbitrary_strings_without_changes_or_warnings(self):
        for value in ("", "  自制版  ", "v6.0", "Demo / 春"):
            with self.subTest(value=value):
                song = {"version": value, "difficulties": [{"ratingClass": 2, "version": value}]}
                changes = {}
                coerce_fields(song, changes)
                self.assertEqual(changes, {})
                fields, warnings = check_song(song, {2}, 10000)
                self.assertFalse(any(f.path[-1] == "version" for f in fields))
                self.assertEqual(warnings, [])

    def read_candidate(self, raw: str | bytes | None):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            if isinstance(raw, bytes):
                (root / "songlist.txt").write_bytes(raw)
            elif raw is not None:
                (root / "songlist.txt").write_text(raw, encoding="utf-8")
            with members_of(root) as files:
                return find_songlist(files, {"test_song"})

    def test_recovers_missing_member_comma_and_nested_trailing_commas(self):
        title = 'A comma, } and "ratingPlus": true inside a title'
        raw = (
            '{"id":"test_song","title_localized":{"en":' + json.dumps(title) + '},'
            '"difficulties":[{"rating":9\n"ratingPlus":true,},],},'
        )
        song, messages = self.read_candidate(raw)
        self.assertIsNotNone(song, messages)
        self.assertEqual(song["difficulties"], [{"rating": 9, "ratingPlus": True}])
        self.assertEqual(song["title_localized"]["en"], title)
        self.assertIn("修复", " ".join(messages))

    def test_invalid_named_songlist_is_reported_as_present(self):
        song, messages = self.read_candidate('{"id":"test_song","difficulties":[}')
        self.assertIsNone(song)
        self.assertIn("已找到 songlist", " ".join(messages))
        self.assertIn("songlist.txt", " ".join(messages))

    def test_reencodes_a_bom_marked_songlist_and_keeps_comment_markers_in_strings(self):
        raw = '{"id":"test_song", /* note */ "artist":"a // b", // note\n"difficulties":[]}'
        song, messages = self.read_candidate(raw.encode("utf-16"))
        self.assertEqual(song["artist"], "a // b")
        self.assertIn("UTF-16", " ".join(messages))
        self.assertIn("移除 JSON 注释 2 处", " ".join(messages))

    def test_duplicate_key_stays_a_parse_error_after_comma_repair(self):
        song, messages = self.read_candidate('{"id":"test_song"\n"id":"other",}')
        self.assertIsNone(song)
        self.assertIn("重复的 JSON 键", " ".join(messages))

    def test_missing_songlist_gets_missing_file_message(self):
        song, messages = self.read_candidate(None)
        self.assertIsNone(song)
        self.assertIn("未找到 songlist", " ".join(messages))
