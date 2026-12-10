"""Offscreen Qt smoke tests for the desktop UI."""
from __future__ import annotations

import copy
import os
import tempfile
import unittest
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QToolBar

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
            self.assertTrue(window.files_view.isVisible(), "Audio file table must be visible in the right pane")
            self.assertGreater(window.files_view.columnWidth(2), 0)
            self.assertGreater(window.files_view.columnWidth(3), 0)
            self.assertEqual(window.files_model.headers()[2], "Format")
            self.assertEqual(len(window.findChildren(QToolBar)), 1)
            toolbar_texts = [
                action.text() for action in window.main_toolbar.actions()
                if not action.isSeparator() and action.text()
            ]
            self.assertEqual(
                toolbar_texts,
                ["Start Scan", "Pause", "Stop", "Settings", "About"],
            )
            self.assertEqual(window.other_button.text(), "More")
            self.assertFalse(window.menuBar().isVisible())
            window.close()
            self.app.processEvents()

    def test_scan_switches_to_folder_tab_and_populates_audio_list(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["ui"]["language"] = "en"
        with tempfile.TemporaryDirectory() as temp_dir:
            for filename in ("sample.wav", "copy.wav"):
                audio_path = Path(temp_dir) / filename
                with wave.open(str(audio_path), "wb") as audio_file:
                    audio_file.setnchannels(1)
                    audio_file.setsampwidth(2)
                    audio_file.setframerate(8000)
                    audio_file.writeframes(bytes(1600))

            settings["folders"] = [temp_dir]
            settings["ui"]["last_tab"] = 1
            window = MainWindow(settings, Path(temp_dir) / "settings.json")
            window.show()
            self.app.processEvents()
            self.assertEqual(window.tabs.currentIndex(), 1)

            window.start_scan()
            self.assertEqual(window.tabs.currentWidget(), window.folder_tab)
            worker = window.worker
            self.assertIsNotNone(worker)
            self.assertTrue(worker.wait(5000), "Scanner did not finish in time")
            self.app.processEvents()

            self.assertEqual(window.files_model.rowCount(), 2)
            row = window.files_model.record_at(0)
            self.assertIn(row["name"], {"sample.wav", "copy.wav"})
            self.assertIsInstance(row.get("file_id"), int)
            self.assertEqual(window.index_store.count_files(), 2)
            # Wait for the asynchronous duration-candidate reservation stage.
            deadline = __import__("time").monotonic() + 5
            while (window.queueing_candidates or window.analyzing_audio) and __import__("time").monotonic() < deadline:
                self.app.processEvents()
                __import__("time").sleep(0.01)
            self.app.processEvents()
            self.assertFalse(window.queueing_candidates)
            self.assertFalse(window.analyzing_audio)
            self.assertEqual(window.index_store.count_comparison_jobs(), 1)
            self.assertEqual(window.index_store.count_comparison_jobs("completed"), 1)
            self.assertEqual(window.index_store.count_comparison_results(), 1)
            self.assertEqual(window.results_model.rowCount(), 1)
            window.close()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
