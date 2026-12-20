import json
from pathlib import Path
import tempfile
import unittest

from chartvalidator.inputs import members_of
from chartvalidator.metadata import check_song, difficulty_metadata, find_songlist
from chartvalidator.pipeline import process_song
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

    def test_repairs_bare_plus_and_missing_open_brace_in_one_pass(self):
        raw = '''{"songs":[{"id":"test_song","difficulties":[
          {"ratingClass":2,"rating":10+,"ratingPlus":true},
          "ratingClass":4,"rating":9 +}
        ]}]}'''
        song, messages = self.read_candidate(raw)
        self.assertIsNotNone(song, messages)
        coerce_fields(song, {})
        self.assertEqual(song["difficulties"], [
            {"ratingClass": 2, "rating": 10, "ratingPlus": True},
            {"ratingClass": 4, "rating": 9, "ratingPlus": True},
        ])
        self.assertIn("左花括号", " ".join(messages))
        self.assertIn("加号", " ".join(messages))

    def test_only_repairs_difficulty_values_and_never_rewrites_strings(self):
        title = '"rating":10+, "ratingClass": 2, /* demo */'
        raw = '{"artist":' + json.dumps(title) + ',"difficulties":["ratingClass":2,"rating":8+}]}'
        song, messages = self.read_candidate(raw)
        self.assertIsNotNone(song, messages)
        self.assertEqual(song["artist"], title)
        for text in ('{"id":"test","bpm":120+}', '{"id":"test","other":["ratingClass":2}]}',
                     '{"id":"test","difficulties":[{"rating":10+1}]}'):
            self.assertIsNone(self.read_candidate(text)[0])

    def test_duplicate_and_syntax_errors_keep_original_line_numbers(self):
        for raw, line, problem in [
            ('\n// comment\n{\n "id":"test",\n "id":"copy"}', 5, "重复的 JSON 键"),
            ('\n/* line\nbreak */\n{"id":"test",\n"artist" "bad"}', 5, "冒号"),
            ('{\n"id":"test",\n"difficulties":[{"rating":10+}],\n"side": }', 4, "值"),
            ('{"id":"test"}\nmore', 2, "多余"),
            ('{"id":"test",\n"side":NaN}', 2, "数值"),
            (b'{"id":"test",\n"bad":"\xff"}', 2, "解码"),
            ('{\n"songs":[]}', 2, "曲目对象"),
        ]:
            with self.subTest(raw=raw):
                song, messages = self.read_candidate(raw)
                self.assertIsNone(song)
                self.assertIn(f"第 {line} 行", messages[0])
                self.assertIn(problem, messages[0])

    def test_empty_rating_is_only_filled_for_absent_charts(self):
        song, warnings = self.read_candidate('''{"difficulties":[
            {"ratingClass":0, "rating": , "chartDesigner":""},
            {"ratingClass":2, "rating": },
            {"ratingClass":4, "rating": }
        ]}''')
        self.assertIn("空白 rating 3 处", " ".join(warnings))
        difficulty_metadata(song, {4}, {})
        by_level = {d["ratingClass"]: d["rating"] for d in song["difficulties"]}
        self.assertEqual(by_level, {0: 0, 1: 0, 2: 0, 4: None})
        fields, _ = check_song(song, {4}, 10000)
        self.assertEqual([f.path for f in fields if f.path[-1] == "rating"], [("difficulties", 2, "rating")])

    def test_bare_plus_with_conflicting_flag_stays_pending(self):
        song, _ = self.read_candidate('{"difficulties":[{"ratingClass":2,"rating":10+,"ratingPlus":false}]}')
        coerce_fields(song, {})
        fields, _ = check_song(song, {2}, 10000)
        self.assertTrue(any(f.path[-1] == "rating" for f in fields))

    def test_parse_failure_does_not_also_claim_songlist_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "4.aff").write_text("AudioOffset:0\n-\ntiming(0,120,4);", encoding="utf-8")
            (root / "slst.json").write_text('{\n"id": }', encoding="utf-8")
            for project in (False, True):
                if project:
                    (root / "project.arcproj").write_text("charts: []", encoding="utf-8")
                result = process_song(root, root / "out", "folder")
                self.assertEqual(result.status, "failed")
                message = " ".join(result.messages)
                self.assertIn("slst.json", message)
                self.assertIn("第 2 行", message)
                self.assertNotIn("缺少曲目信息", message)
                self.assertNotIn("未找到 songlist", message)

    def test_new_side_is_valid_but_unknown_sides_still_need_confirmation(self):
        for value, expected in ((4, 4), ("4", 4), (5, None), (-1, None)):
            song = {"side": value}
            coerce_fields(song, {})
            fields, _ = check_song(song, set(), 1000)
            self.assertEqual(any(f.path == ("side",) for f in fields), expected is None)
            if expected is not None:
                self.assertEqual(song["side"], expected)
