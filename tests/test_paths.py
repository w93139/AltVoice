import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from altvoice import config


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.current = self.home / "AltVoice" / "个人数据"
        self.legacy = self.home / "工作区" / "AltVoice" / "个人数据"
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("ALTVOICE_DATA", None)
        self.enterContext(patch.multiple(config, DEFAULT_DATA=self.current, LEGACY_DATA=self.legacy))

    def test_default_does_not_create_legacy_workspace(self):
        self.assertEqual(config.Settings().data, self.current)
        self.assertFalse((self.home / "工作区").exists())

    def test_existing_database_is_found_before_and_after_move(self):
        self.legacy.mkdir(parents=True)
        (self.legacy / "AltVoice.sqlite3").touch()
        self.assertEqual(config.Settings().data, self.legacy)
        self.legacy.parent.rename(self.current.parent)
        self.assertEqual(config.Settings().data, self.current)
        self.assertFalse(self.legacy.exists())

    def test_empty_target_does_not_mask_existing_database(self):
        self.current.mkdir(parents=True)
        self.legacy.mkdir(parents=True)
        (self.legacy / "AltVoice.sqlite3").touch()
        self.assertEqual(config.Settings().data, self.legacy)
        (self.current / "AltVoice.sqlite3").touch()
        self.assertEqual(config.Settings().data, self.current)

    def test_desktop_checkout_and_explicit_override(self):
        with patch.multiple(config, CHECKOUT=self.current.parent, SUPPORT=self.home / "Support"):
            self.assertEqual(config.Settings().data, self.home / "Support" / "AltVoice" / "个人数据")
            os.environ["ALTVOICE_DATA"] = str(self.home / "Custom")
            self.assertEqual(config.Settings().data, self.home / "Custom")
