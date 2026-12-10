"""Settings migration tests for optional GPU compute."""
from __future__ import annotations
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from music_similarity.settings import DEFAULT_SETTINGS, load_settings


class ComputeSettingsTests(unittest.TestCase):
    def test_gpu_settings_default_to_auto_and_cpu_fallback(self):
        self.assertEqual(DEFAULT_SETTINGS["compute"]["mode"], "auto")
        self.assertTrue(DEFAULT_SETTINGS["compute"]["allow_cpu_fallback"])
        self.assertEqual(DEFAULT_SETTINGS["compute"]["max_vram_mb"], 0)
        self.assertEqual(DEFAULT_SETTINGS["compute"]["opencl_queues"], 2)
        self.assertEqual(DEFAULT_SETTINGS["compute"]["device_selection_version"], 0)
        self.assertEqual(DEFAULT_SETTINGS["parallel"]["gpu_workers"], "auto")
        self.assertEqual(
            DEFAULT_SETTINGS["comparison_filter"]["min_similarity_percent"],
            0.0,
        )


    def test_gpu_worker_count_is_migrated_and_clamped(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            settings_path = data_dir / "settings.json"
            settings_path.write_text(
                json.dumps({"parallel": {"gpu_workers": 200}}),
                encoding="utf-8",
            )
            with patch("music_similarity.settings.get_data_directory", return_value=data_dir):
                settings, _ = load_settings()
        self.assertEqual(settings["parallel"]["gpu_workers"], 128)

    def test_opencl_queue_count_is_clamped_and_defaults_for_legacy_settings(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            settings_path = data_dir / "settings.json"
            settings_path.write_text(
                json.dumps({"compute": {"opencl_queues": 9}}),
                encoding="utf-8",
            )
            with patch("music_similarity.settings.get_data_directory", return_value=data_dir):
                settings, _ = load_settings()
        self.assertEqual(settings["compute"]["opencl_queues"], 4)

        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            settings_path = data_dir / "settings.json"
            settings_path.write_text(json.dumps({}), encoding="utf-8")
            with patch("music_similarity.settings.get_data_directory", return_value=data_dir):
                settings, _ = load_settings()
        self.assertEqual(settings["compute"]["opencl_queues"], 2)

    def test_minimum_similarity_percentage_defaults_clamps_and_rounds_to_tenth(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            settings_path = data_dir / "settings.json"
            settings_path.write_text(
                json.dumps({"comparison_filter": {"min_similarity_percent": 83.26}}),
                encoding="utf-8",
            )
            with patch("music_similarity.settings.get_data_directory", return_value=data_dir):
                settings, _ = load_settings()
        self.assertEqual(
            settings["comparison_filter"]["min_similarity_percent"],
            83.3,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            settings_path = data_dir / "settings.json"
            settings_path.write_text(
                json.dumps({"comparison_filter": {"min_similarity_percent": 140}}),
                encoding="utf-8",
            )
            with patch("music_similarity.settings.get_data_directory", return_value=data_dir):
                settings, _ = load_settings()
        self.assertEqual(
            settings["comparison_filter"]["min_similarity_percent"],
            100.0,
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            settings_path = data_dir / "settings.json"
            settings_path.write_text(json.dumps({}), encoding="utf-8")
            with patch("music_similarity.settings.get_data_directory", return_value=data_dir):
                settings, _ = load_settings()
        self.assertEqual(
            settings["comparison_filter"]["min_similarity_percent"],
            0.0,
        )

    def test_legacy_manual_mode_migrates_to_cuda_mode(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_dir = Path(temp_dir)
            settings_path = data_dir / "settings.json"
            settings_path.write_text(
                json.dumps({"compute": {"mode": "manual", "selected_devices": ["cuda:1"]}}),
                encoding="utf-8",
            )
            with patch("music_similarity.settings.get_data_directory", return_value=data_dir):
                settings, returned_path = load_settings()
        self.assertEqual(returned_path, settings_path)
        self.assertEqual(settings["compute"]["mode"], "cuda")
        self.assertEqual(settings["compute"]["selected_devices"], ["cuda:1"])


if __name__ == "__main__":
    unittest.main()
