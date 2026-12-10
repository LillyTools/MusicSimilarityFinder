"""Offscreen Qt smoke tests for the desktop UI."""
from __future__ import annotations

import copy
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QMessageBox, QToolBar, QDialog, QDialogButtonBox, QTextBrowser,
)

from music_similarity.i18n import resolve_language, tr
from music_similarity.audio_fingerprint import FINGERPRINT_VERSION
from music_similarity.main_window import MainWindow
from music_similarity.settings import DEFAULT_SETTINGS
from music_similarity.settings_dialog import SettingsDialog


class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_program_icon_resource_is_loadable(self):
        icon_path = Path(__file__).resolve().parents[1] / "assets" / "music-similarity-finder.svg"
        self.assertTrue(icon_path.is_file())
        self.assertFalse(QIcon(str(icon_path)).isNull())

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
        self.assertEqual(dialog.min_similarity_percent.decimals(), 1)
        self.assertAlmostEqual(dialog.min_similarity_percent.singleStep(), 0.1)
        dialog.min_similarity_percent.setValue(83.4)
        dialog.accept()
        self.assertEqual(
            dialog.values["comparison_filter"]["min_similarity_percent"],
            83.4,
        )
        dialog.close()


    def test_gpu_settings_support_multiple_devices_and_manual_worker_count(self):
        devices = [
            {
                "device": "opencl:0:0",
                "name": "Integrated Radeon",
                "backend": "opencl",
                "backend_name": "AMD OpenCL",
                "total_memory": 1024 ** 3,
                "compute_units": 1,
            },
            {
                "device": "opencl:0:1",
                "name": "Radeon RX 6600",
                "backend": "opencl",
                "backend_name": "AMD OpenCL",
                "total_memory": 8 * 1024 ** 3,
                "compute_units": 14,
            },
        ]
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        with patch(
            "music_similarity.settings_dialog.list_compute_devices",
            return_value=(devices, "2 OpenCL GPUs"),
        ):
            dialog = SettingsDialog(settings, "en")
            self.assertEqual(dialog.compute_device.count(), 2)
            dialog.compute_device.item(1).setCheckState(
                Qt.CheckState.Unchecked
            )
            dialog.gpu_workers.setValue(12)
            dialog.accept()

        self.assertEqual(dialog.values["parallel"]["gpu_workers"], 12)
        self.assertEqual(dialog.values["compute"]["selected_devices"], ["opencl:0:0"])
        self.assertEqual(dialog.values["compute"]["device_selection_version"], 1)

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
            # The Results tab is not the initial tab; controls must be created
            # and not explicitly hidden even while their parent tab is inactive.
            self.assertFalse(window.play_a_button.isHidden())
            self.assertFalse(window.play_b_button.isHidden())
            self.assertFalse(window.playback_position_slider.isHidden())
            self.assertIsNone(window.media_player, "Qt Multimedia player should initialize only when playback is requested")
            self.assertEqual(len(window.findChildren(QToolBar)), 1)
            toolbar_texts = [
                action.text() for action in window.main_toolbar.actions()
                if not action.isSeparator() and action.text()
            ]
            self.assertEqual(
                toolbar_texts,
                ["Add Folder", "Start Scan", "Pause", "Stop", "Settings", "About", "Exit"],
            )
            actions = window.main_toolbar.actions()
            other_widget_action = next(
                action for action in actions
                if window.main_toolbar.widgetForAction(action) is window.other_button
            )
            self.assertLess(actions.index(other_widget_action), actions.index(window.action_exit))
            self.assertEqual(window.other_menu.actions(), [])
            self.assertNotIn(window.action_add_folder, window.other_menu.actions())
            self.assertEqual(window.review_export_button.text(), "Export Reviewed CSV")
            self.assertEqual(window.other_button.text(), "More")
            self.assertFalse(window.menuBar().isVisible())
            window.close()
            self.app.processEvents()

    def test_folder_file_columns_rebalance_when_vertical_scrollbar_appears(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["ui"]["language"] = "en"
        with tempfile.TemporaryDirectory() as temp_dir:
            window = MainWindow(settings, Path(temp_dir) / "settings.json")
            window.resize(1000, 650)
            window.show()
            self.app.processEvents()

            rows = [
                {
                    "name": f"track_{index:03d}.wav",
                    "folder": temp_dir,
                    "extension": "wav",
                    "duration_seconds": 30.0,
                    "path": str(Path(temp_dir) / f"track_{index:03d}.wav"),
                }
                for index in range(160)
            ]
            window.files_model.append_rows(rows)
            self.app.processEvents()
            QTest.qWait(30)
            self.app.processEvents()

            self.assertTrue(window.files_view.verticalScrollBar().isVisible())
            self.assertFalse(
                window.files_view.horizontalScrollBar().isVisible(),
                "The vertical scrollbar must not cause a horizontal scrollbar.",
            )
            self.assertLessEqual(
                sum(window.files_view.columnWidth(column) for column in range(4)),
                window.files_view.viewport().width(),
            )

            # Removing enough rows to hide the vertical scrollbar must expand
            # the variable columns again without introducing horizontal overflow.
            window.files_model.clear()
            self.app.processEvents()
            QTest.qWait(30)
            self.app.processEvents()
            self.assertFalse(window.files_view.verticalScrollBar().isVisible())
            self.assertFalse(window.files_view.horizontalScrollBar().isVisible())
            self.assertLessEqual(
                sum(window.files_view.columnWidth(column) for column in range(4)),
                window.files_view.viewport().width(),
            )
            window.close()
            self.app.processEvents()

    def test_minimum_similarity_setting_refreshes_existing_cached_results(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["ui"]["language"] = "en"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            window = MainWindow(settings, root / "settings.json")
            indexed = window.index_store.upsert_audio_files([
                {"path": str(root / "a.wav"), "duration_seconds": 20.0},
                {"path": str(root / "b.wav"), "duration_seconds": 20.2},
            ])
            ids = [row["file_id"] for row in indexed]
            options = {
                "use_percent": False,
                "use_seconds": True,
                "max_seconds": 1.0,
                "combine": "AND",
            }
            window.index_store.enqueue_duration_candidates(
                ids, options, fingerprint_version=FINGERPRINT_VERSION
            )
            job = next(window.index_store.iter_pending_comparison_jobs(
                ids,
                candidate_version=window.index_store.comparison_version(
                    options, FINGERPRINT_VERSION
                ),
            ))
            window.index_store.save_comparison_result(
                comparison_id=job["comparison_id"],
                file_id_low=job["file_id_low"],
                file_id_high=job["file_id_high"],
                file_revision_low=job["file_revision_low"],
                file_revision_high=job["file_revision_high"],
                fingerprint_version=FINGERPRINT_VERSION,
                similarity_score=0.734,
                coverage_low=0.8,
                coverage_high=0.78,
                matched_landmarks=100,
                alignment_offset_seconds=0.0,
            )

            window.settings["comparison_filter"]["min_similarity_percent"] = 73.5
            window._refresh_visible_comparison_results()
            self.assertEqual(window.results_model.rowCount(), 0)

            window.settings["comparison_filter"]["min_similarity_percent"] = 73.4
            window.results_model.set_rows(window._refresh_visible_comparison_results())
            self.assertEqual(window.results_model.rowCount(), 1)
            window.close()
            self.app.processEvents()

    def test_about_dialog_contains_clickable_github_link(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["ui"]["language"] = "ko"
        with tempfile.TemporaryDirectory() as temp_dir:
            window = MainWindow(settings, Path(temp_dir) / "settings.json")
            dialog = window._create_about_dialog()
            browser = dialog.findChild(QTextBrowser, "aboutContent")
            self.assertIsNotNone(browser)
            self.assertTrue(browser.openExternalLinks())
            self.assertIn("https://github.com/LillyTools/MusicSimilarityFinder", browser.toHtml())
            buttons = dialog.findChild(QDialogButtonBox, "aboutButtons")
            self.assertIsNotNone(buttons)
            self.assertEqual(buttons.button(QDialogButtonBox.StandardButton.Ok).text(), "확인")
            dialog.close()
            window.close()

    def test_result_selection_updates_a_b_playback_labels(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["ui"]["language"] = "en"
        with tempfile.TemporaryDirectory() as temp_dir:
            window = MainWindow(settings, Path(temp_dir) / "settings.json")
            window.show()
            window.results_model.set_rows([{
                "name_low": "Original.wav",
                "path_low": str(Path(temp_dir) / "original.wav"),
                "name_high": "Copy.mp3",
                "path_high": str(Path(temp_dir) / "copy.mp3"),
                "similarity_score": 0.8,
                "coverage_low": 0.9,
                "coverage_high": 0.88,
                "matched_landmarks": 100,
                "alignment_offset_seconds": 0.5,
            }])
            window.results_view.setCurrentIndex(window.results_model.index(0, 0))
            self.app.processEvents()
            self.assertIn("Original.wav", window.playback_selection_label.text())
            self.assertIn("Copy.mp3", window.playback_selection_label.text())
            self.assertTrue(window.play_a_button.isEnabled())
            self.assertTrue(window.play_b_button.isEnabled())
            self.assertIsNone(window.media_player)
            window.close()
            self.app.processEvents()

    def test_playing_missing_audio_path_does_not_initialize_media_backend(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["ui"]["language"] = "en"
        with tempfile.TemporaryDirectory() as temp_dir:
            window = MainWindow(settings, Path(temp_dir) / "settings.json")
            window.show()
            window.results_model.set_rows([{
                "name_low": "Missing.wav",
                "path_low": str(Path(temp_dir) / "missing.wav"),
                "name_high": "Other.wav",
                "path_high": str(Path(temp_dir) / "other.wav"),
            }])
            window.results_view.setCurrentIndex(window.results_model.index(0, 0))
            self.app.processEvents()
            window._play_result_side("A")
            self.assertIsNone(window.media_player)
            self.assertIn("not found", window.statusBar().currentMessage().lower())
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
            window.results_view.setCurrentIndex(window.results_model.index(0, 0))
            self.app.processEvents()
            self.assertTrue(window.review_same_button.isEnabled())
            window.review_same_button.click()
            self.app.processEvents()
            self.assertEqual(window.results_model.record_at(0)["review_status"], "same_recording")
            self.assertEqual(window.index_store.count_comparison_reviews("same_recording"), 1)
            window.results_view.setCurrentIndex(window.results_model.index(0, 0))
            preview_deadline = __import__("time").monotonic() + 5
            while window.fingerprint_preview_worker is not None and __import__("time").monotonic() < preview_deadline:
                self.app.processEvents()
                __import__("time").sleep(0.01)
            self.app.processEvents()
            self.assertTrue(window.fingerprint_plot.has_data)
            self.assertEqual(window.fingerprint_plot.landmark_counts, (0, 0))
            window.close()
            self.app.processEvents()



    def test_space_marks_and_unmarks_selected_result_rows(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["ui"]["language"] = "en"
        with tempfile.TemporaryDirectory() as temp_dir:
            window = MainWindow(settings, Path(temp_dir) / "settings.json")
            window.results_model.set_rows([{
                "comparison_id": 1,
                "name_low": "A.wav",
                "path_low": str(Path(temp_dir) / "A.wav"),
                "name_high": "B.wav",
                "path_high": str(Path(temp_dir) / "B.wav"),
            }])
            window.results_view.selectRow(0)
            QTest.keyClick(window.results_view, Qt.Key.Key_Space)
            self.assertEqual(window.results_model.marked_count(), 1)
            self.assertEqual(
                window.results_model.data(
                    window.results_model.index(0, 0),
                    Qt.ItemDataRole.CheckStateRole,
                ),
                Qt.CheckState.Checked,
            )
            QTest.keyClick(window.results_view, Qt.Key.Key_Space)
            self.assertEqual(window.results_model.marked_count(), 0)
            window.close()
            self.app.processEvents()

    def test_remove_marked_result_keeps_audio_files(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["ui"]["language"] = "en"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            window = MainWindow(settings, root / "settings.json")
            first, second = root / "first.wav", root / "second.wav"
            indexed = window.index_store.upsert_audio_files([
                {"path": str(first), "duration_seconds": 20.0},
                {"path": str(second), "duration_seconds": 20.5},
            ])
            ids = [row["file_id"] for row in indexed]
            options = {"use_percent": False, "use_seconds": False, "combine": "AND"}
            version = window.index_store.comparison_version(options)
            window.index_store.enqueue_duration_candidates(ids, options)
            job = next(window.index_store.iter_pending_comparison_jobs(ids, candidate_version=version))
            window.index_store.save_comparison_result(
                comparison_id=job["comparison_id"],
                file_id_low=job["file_id_low"],
                file_id_high=job["file_id_high"],
                file_revision_low=job["file_revision_low"],
                file_revision_high=job["file_revision_high"],
                fingerprint_version="spectral-landmark-exp1",
                similarity_score=0.8,
                coverage_low=0.9,
                coverage_high=0.85,
                matched_landmarks=50,
                alignment_offset_seconds=0.0,
            )
            window.results_model.set_rows(window.index_store.list_comparison_results())
            window.results_model.set_marked_rows([0], True)
            window._remove_marked_results()
            self.assertEqual(window.results_model.rowCount(), 0)
            self.assertEqual(window.index_store.count_files(), 2)
            self.assertEqual(window.index_store.count_comparison_jobs(), 0)
            self.assertEqual(window.index_store.count_comparison_results(), 0)
            window.close()
            self.app.processEvents()

    def test_delete_marked_audio_files_moves_unique_paths_to_trash(self):
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["ui"]["language"] = "en"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            first, second = root / "first.wav", root / "second.wav"
            first.write_bytes(b"audio-a")
            second.write_bytes(b"audio-b")
            window = MainWindow(settings, root / "settings.json")
            window.index_store.upsert_audio_files([
                {"path": str(first), "duration_seconds": 20.0},
                {"path": str(second), "duration_seconds": 20.5},
            ])
            window.results_model.set_rows([{
                "comparison_id": 5,
                "name_low": first.name,
                "path_low": str(first),
                "name_high": second.name,
                "path_high": str(second),
            }])
            window.results_model.set_marked_rows([0], True)
            with patch(
                "music_similarity.main_window.QMessageBox.question",
                return_value=QMessageBox.StandardButton.Yes,
            ), patch(
                "send2trash.send2trash",
                side_effect=lambda path: Path(path).unlink(),
            ):
                window._delete_marked_audio_files()
            self.assertFalse(first.exists())
            self.assertFalse(second.exists())
            self.assertEqual(window.index_store.count_files(), 0)
            self.assertEqual(window.results_model.rowCount(), 0)
            window.close()
            self.app.processEvents()

if __name__ == "__main__":
    unittest.main()
