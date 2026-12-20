import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from PIL import Image

from chartvalidator.pipeline import process_song


def chart(*sounds):
    lines = ["AudioOffset:0", "-", "timing(0,120,4);", "timinggroup(){", "  timing(0,120,4);",
             "// arc(0,1,0,0,s,0,0,0,comment_wav,true);"]
    for sound in sounds:
        lines.append(f"  arc(0,100,0,0,s,1,1,0, {sound} ,true)[arctap(100)];")
    return "\n".join([*lines, "};"]).encode("utf-8")


@patch("chartvalidator.pipeline.audio_duration", return_value=30000)
class HitsoundTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.song = self.root / "input"
        self.song.mkdir()
        data = {
            "id": "example", "title_localized": {"en": "Test"}, "artist": "Test",
            "bpm": "120", "bpm_base": 120, "set": "base", "purchase": "", "side": 1,
            "bg": "base", "date": 1, "version": "", "audioPreview": 0, "audioPreviewEnd": 15000,
            "difficulties": [
                {"ratingClass": 1, "rating": 0, "chartDesigner": "", "jacketDesigner": ""},
                {"ratingClass": 2, "rating": 9, "chartDesigner": "", "jacketDesigner": ""},
            ],
        }
        (self.song / "songlist").write_text(json.dumps(data), encoding="utf-8")
        (self.song / "base.ogg").write_bytes(b"audio")
        Image.new("RGB", (8, 8)).save(self.song / "base.jpg")

    def test_folder_copies_only_referenced_sounds_and_preserves_aff(self, _duration):
        aff = chart("tap_hit_wav", "tap_hit_wav", "none", "full", "incremental")
        (self.song / "2.aff").write_bytes(aff)
        (self.song / "TAP_HIT.WAV").write_bytes(b"sample")
        (self.song / "unused.wav").write_bytes(b"unused")
        result = process_song(self.song, self.root, "folder")
        self.assertEqual(result.status, "success", result.messages)
        self.assertEqual((result.output / "2.aff").read_bytes(), aff)
        self.assertEqual([p.name for p in result.output.glob("*.wav")], ["tap_hit.wav"])
        self.assertEqual((result.output / "tap_hit.wav").read_bytes(), b"sample")

    def test_zip_multiple_difficulties_share_sound_and_warn_once_if_missing(self, _duration):
        source = self.root / "input.zip"
        with ZipFile(source, "w") as archive:
            for p in self.song.iterdir():
                archive.write(p, f"song/{p.name}")
            archive.writestr("song/2.aff", chart("bell_wav", "missing_wav", "missing_wav"))
            archive.writestr("song/1.aff", chart("bell_wav", "missing_wav"))
            archive.writestr("song/sfx/bell.wav", b"bell")
        result = process_song(source, self.root, "zip")
        self.assertEqual(result.status, "warning", result.messages)
        messages = " ".join(result.messages)
        self.assertEqual(messages.count("missing.wav"), 1)
        self.assertIn("2.aff", messages)
        self.assertIn("1.aff", messages)
        with ZipFile(result.output) as archive:
            self.assertEqual(archive.namelist().count("example/bell.wav"), 1)
            self.assertEqual(archive.read("example/bell.wav"), b"bell")
            self.assertEqual(archive.read("example/1.aff"), chart("bell_wav", "missing_wav"))

    def test_unsafe_reference_cannot_escape_output(self, _duration):
        (self.song / "2.aff").write_bytes(chart("../unsafe_wav"))
        (self.song / "unsafe.wav").write_bytes(b"unsafe")
        result = process_song(self.song, self.root, "folder")
        self.assertEqual(result.status, "warning", result.messages)
        self.assertFalse((self.root / "unsafe.wav").exists())
        self.assertFalse((result.output / "unsafe.wav").exists())
