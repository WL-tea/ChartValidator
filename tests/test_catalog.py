from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from chartvalidator.catalog import Catalog
from chartvalidator.pipeline import process_song


def entry(identifier, title):
    return {
        "id": identifier, "title_localized": {"en": title}, "artist": "Test",
        "bpm": "120", "bpm_base": 120, "set": "example_pack", "purchase": "example",
        "side": 1, "bg": "base", "date": 1, "version": "festival",
        "audioPreview": 0, "audioPreviewEnd": 15000,
        "difficulties": [{"ratingClass": 2, "rating": 9, "chartDesigner": "", "jacketDesigner": ""}],
    }


class CatalogTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.src = self.base / "song_b"
        self.src.mkdir()
        self.out = self.base / "out"
        (self.src / "2.aff").write_text("AudioOffset:0\n-\ntiming(0,120,4);\n(50,1);", encoding="utf-8")
        (self.src / "base.ogg").write_bytes(b"audio")
        Image.new("RGB", (8, 8)).save(self.src / "base.jpg")
        self.songs = [entry("song_a", "Daylight"), entry("song_b", "Winter Night")]
        self.path = self.base / "slst"
        self.raw = json.dumps({"songs": self.songs}).encode("utf-8-sig")
        self.path.write_bytes(self.raw)
        self.catalog = Catalog.load(self.path)
        duration = patch("chartvalidator.pipeline.audio_duration", return_value=30000)
        duration.start()
        self.addCleanup(duration.stop)

    def test_unique_id_extracts_single_entry_without_mutating_pack_or_source(self):
        result = process_song(self.src, self.out, "folder", catalog=self.catalog)
        self.assertEqual(result.status, "success", result.messages)
        self.assertEqual(result.catalog_index, 1)
        self.assertEqual(result.output, self.out / "song_b")
        song = json.loads((result.output / "songlist.txt").read_bytes())
        self.assertNotIn("songs", song)
        self.assertEqual((song["id"], song["set"], song["purchase"]), ("song_b", "base", ""))
        self.assertEqual(song["version"], "festival")
        self.assertEqual(self.catalog.songs, self.songs)
        self.assertEqual(self.path.read_bytes(), self.raw)
        self.assertFalse((self.src / "songlist.txt").exists())

    def test_zip_uses_inner_folder_id_and_keeps_single_song_output_structure(self):
        src = self.base / "untitled.zip"
        with ZipFile(src, "w") as z:
            for p in self.src.iterdir():
                z.write(p, "songs/SONG_A/aff/" + p.name)
        result = process_song(src, self.out, "zip", catalog=self.catalog)
        self.assertEqual(result.status, "success", result.messages)
        with ZipFile(result.output) as z:
            self.assertEqual(json.loads(z.read("song_a/songlist.txt"))["id"], "song_a")
            self.assertIn("song_a/2.aff", z.namelist())

    def test_local_songlist_takes_priority_even_when_pack_id_matches(self):
        local = entry("local_id", "Local")
        raw = json.dumps({"songs": [local]}).encode()
        (self.src / "slst.txt").write_bytes(raw)
        result = process_song(self.src, self.out, "folder", catalog=self.catalog)
        self.assertEqual(result.status, "success", result.messages)
        self.assertIsNone(result.catalog_index)
        self.assertEqual(result.metadata["id"], "local_id")
        self.assertEqual((result.metadata["set"], result.metadata["purchase"]), ("example_pack", "example"))
        self.assertEqual((self.src / "slst.txt").read_bytes(), raw)

    def test_fuzzy_title_only_ranks_then_manual_choice_survives_field_edit(self):
        src = self.src.rename(self.base / "Winter-Night")
        del self.catalog.songs[1]["date"]
        before = deepcopy(self.catalog.songs)
        result = process_song(src, self.out, "folder", catalog=self.catalog)
        self.assertEqual(result.status, "choose")
        self.assertEqual(result.candidates, [1, 0])
        self.assertFalse(self.out.exists())
        pending = process_song(src, self.out, "folder", catalog=self.catalog, catalog_index=1)
        self.assertEqual(pending.status, "pending")
        self.assertFalse(self.out.exists())
        done = process_song(src, self.out, "folder", {("date",): 42},
                            catalog=self.catalog, catalog_index=pending.catalog_index)
        self.assertEqual(done.metadata["id"], "song_b")
        self.assertEqual(done.metadata["date"], 42)
        self.assertTrue(done.output.is_dir())
        self.assertEqual(self.catalog.songs, before)

    def test_duplicate_or_conflicting_ids_require_confirmation(self):
        self.assertIsNone(self.catalog.match({"song_a", "song_b"}, set())[0])
        self.catalog.songs[0]["id"] = "SONG_B"
        result = process_song(self.src, self.out, "folder", catalog=self.catalog)
        self.assertEqual(result.status, "choose")
        self.assertFalse(self.out.exists())

    def test_project_id_can_match_but_title_alias_only_ranks(self):
        src = self.src.rename(self.base / "unlabelled")
        project = src / "project.arcproj"
        raw = "charts:\n- chartPath: 2.aff\n  title: 冬の夜\n"
        project.write_text(raw, encoding="utf-8")
        self.catalog.songs[1]["search_title"] = {"ja": ["冬の夜"]}
        result = process_song(src, self.out, "folder", catalog=self.catalog)
        self.assertEqual(result.status, "choose")
        self.assertEqual(result.candidates, [1, 0])
        project.write_text(raw + "editorSettings:\n  lastUsedPackageName: song_a\n", encoding="utf-8")
        done = process_song(src, self.out, "folder", catalog=self.catalog)
        self.assertEqual(done.status, "success", done.messages)
        self.assertEqual(done.catalog_index, 0)

    def test_extract_only_keeps_extra_difficulty_with_an_actual_chart(self):
        (self.src / "2.aff").rename(self.src / "4.aff")
        entries = self.catalog.songs[1]["difficulties"]
        entries[0]["rating"] = 0
        entries.extend([dict(entries[0], ratingClass=level, rating=10) for level in (3, 4)])
        result = process_song(self.src, self.out, "folder", catalog=self.catalog)
        self.assertEqual(result.status, "success", result.messages)
        self.assertEqual({entry["ratingClass"] for entry in result.metadata["difficulties"]}, {0, 1, 2, 4})
        self.assertEqual([entry["ratingClass"] for entry in entries], [2, 3, 4])

    def test_invalid_local_songlist_reports_repair_fallback(self):
        (self.src / "songlist").write_bytes(b"{")
        result = process_song(self.src, self.out, "folder", catalog=self.catalog)
        self.assertEqual(result.status, "warning")
        self.assertEqual(result.catalog_index, 1)
        self.assertIn("无法解析", " ".join(result.messages))

    def test_disabled_option_never_chooses_from_multi_song_file(self):
        (self.src / "songlist").write_bytes(self.raw)
        self.assertEqual(process_song(self.src, self.out, "folder").status, "failed")
        self.assertFalse(self.out.exists())

    def test_utf16_array_and_numeric_version(self):
        catalog = Catalog.from_bytes("list", '[{"id":"x","version":3.10},]'.encode("utf-16"))
        song, warnings = catalog.extract(0)
        self.assertEqual(song["version"], "3.10")
        self.assertIn("UTF-16", " ".join(warnings))
        for invalid in (b"{}", b'{"songs":[]}', b'{"songs":[null]}', b'{"id":"a","id":"b"}'):
            with self.assertRaises(ValueError):
                Catalog.from_bytes("list", invalid)
