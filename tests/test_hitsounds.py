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

    def test_default_taps_only_changes_wav_fields_preserving_original_bytes(self, _duration):
        aff = b"\xef\xbb\xbf" + chart("chime_wav", "click.WAV", "none", "full", "incremental")
        aff = aff.replace(b"comment_wav,true);", b"chime_wav,true)[arctap(1)];")
        aff = aff.replace(b"[arctap(100)]", b"[arctap(50),arctap(100)]", 1).replace(b"\n", b"\r\n")
        path = self.song / "2.aff"
        path.write_bytes(aff)
        (self.song / "chime.wav").write_bytes(b"chime")
        result = process_song(self.song, self.root, "folder", default_taps=True)
        self.assertEqual(result.status, "success", result.messages)
        self.assertEqual(result.converted_taps, {2: 3})
        expected = aff.replace(b" chime_wav ", b" none ").replace(b" click.WAV ", b" none ")
        self.assertEqual((result.output / "2.aff").read_bytes(), expected)
        self.assertEqual(path.read_bytes(), aff)
        self.assertFalse((result.output / "chime.wav").exists())

    def test_default_taps_zip_keeps_references_on_arcs_without_taps(self, _duration):
        source = self.root / "input.zip"
        other = b"\narc(0,100,0,0,s,1,1,0,bell_wav,true);"
        with ZipFile(source, "w") as archive:
            for p in self.song.iterdir():
                archive.write(p, f"song/{p.name}")
            archive.writestr("song/1.aff", chart("bell_wav") + other)
            archive.writestr("song/2.aff", chart("bell_wav", "missing_wav"))
            archive.writestr("song/bell.wav", b"bell")
        result = process_song(source, self.root, "zip", default_taps=True)
        self.assertEqual(result.status, "success", result.messages)
        self.assertEqual(result.converted_taps, {1: 1, 2: 2})
        with ZipFile(result.output) as archive:
            self.assertEqual(archive.read("example/1.aff"), chart("none") + other)
            self.assertEqual(archive.read("example/2.aff"), chart("none", "none"))
            self.assertEqual(archive.read("example/bell.wav"), b"bell")

    def test_default_taps_leaves_ordinary_chart_intact(self, _duration):
        aff = chart("none", "full", "incremental")
        (self.song / "2.aff").write_bytes(aff)
        result = process_song(self.song, self.root, "folder", default_taps=True)
        self.assertEqual(result.status, "success", result.messages)
        self.assertEqual(result.converted_taps, {})
        self.assertEqual((result.output / "2.aff").read_bytes(), aff)
