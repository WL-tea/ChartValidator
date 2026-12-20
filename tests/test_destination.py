from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from chartvalidator.gui import load_destination, save_destination


class DestinationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        local = patch.dict("os.environ", {"LOCALAPPDATA": temp.name})
        local.start()
        self.addCleanup(local.stop)

    def test_restore_last_existing_folder_only(self):
        self.assertEqual(load_destination(), "")
        save_destination(self.root)
        selected = self.root / "输出 目录"
        selected.mkdir()
        save_destination(selected)
        self.assertEqual(load_destination(), str(selected))
        selected.rmdir()
        self.assertEqual(load_destination(), "")
        self.assertFalse(selected.exists())

    def test_invalid_settings_do_not_restore_a_destination(self):
        for content in (b"{", b"\xff", b"[]", b'{"destination": "."}', b'{"destination": 0}'):
            with self.subTest(content=content):
                config = self.root / "settings.json"
                config.write_bytes(content)
                with patch("chartvalidator.gui.settings_path", return_value=config):
                    self.assertEqual(load_destination(), "")
