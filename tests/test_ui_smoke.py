"""Offscreen Qt smoke tests for the desktop UI."""
from __future__ import annotations

import copy
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from music_similarity.i18n import resolve_language, tr
from music_similarity.main_window import MainWindow
from music_similarity.settings import DEFAULT_SETTINGS
from music_similarity.settings_dialog import SettingsDialog


class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_language_fallback_and_translation(self):
        self.assertEqual(resolve_language("ko"), "ko")
        self.assertEqual(resolve_language("en"), "en")
        self.assertEqual(tr("settings_title", "ko"), "설정")
        self.assertEqual(tr("settings_title", "en"), "Settings")

    def test_settings_tooltips_exist(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        dialog = SettingsDialog(settings, "en")
        for widget in dialog.controls:
            self.assertTrue(widget.toolTip(), widget.objectName() or type(widget).__name__)
        dialog.close()

    def test_main_window_columns_and_tabs(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        with tempfile.TemporaryDirectory() as temp_dir:
            window = MainWindow(settings, Path(temp_dir) / "settings.json")
            window.show()
            self.app.processEvents()
            self.assertEqual(window.tabs.count(), 3)
            self.assertGreater(window.files_view.columnWidth(2), 0)
            self.assertGreater(window.files_view.columnWidth(3), 0)
            self.assertEqual(window.files_model.headers()[2], "Format")
            window.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
