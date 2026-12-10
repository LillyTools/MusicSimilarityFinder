"""Smoke tests for the time-aligned landmark fingerprint plot."""
from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from music_similarity.fingerprint_visualization import FingerprintPlotWidget


class FingerprintVisualizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_paints_two_landmark_tracks_and_offset(self):
        widget = FingerprintPlotWidget()
        landmarks_a = np.asarray(
            [
                [(40 << 18) | (55 << 8) | 2, 0],
                [(60 << 18) | (75 << 8) | 4, 12],
                [(80 << 18) | (90 << 8) | 7, 24],
            ],
            dtype=np.uint32,
        )
        landmarks_b = np.asarray(
            [
                [(40 << 18) | (55 << 8) | 2, 8],
                [(60 << 18) | (75 << 8) | 4, 20],
                [(80 << 18) | (90 << 8) | 7, 32],
            ],
            dtype=np.uint32,
        )
        widget.set_fingerprints(
            landmarks_a,
            80,
            landmarks_b,
            88,
            sample_rate=22050,
            hop_size=512,
            alignment_offset_seconds=8 * 512 / 22050,
            label_a="A.wav",
            label_b="B.mp3",
        )
        self.assertTrue(widget.has_data)
        self.assertEqual(widget.landmark_counts, (3, 3))

        widget.resize(760, 280)
        image = QImage(760, 280, QImage.Format.Format_ARGB32)
        image.fill(0)
        widget.render(image)
        self.assertFalse(image.isNull())

    def test_clear_message_resets_plot_data(self):
        widget = FingerprintPlotWidget()
        empty = np.empty((0, 2), dtype=np.uint32)
        widget.set_fingerprints(
            empty,
            0,
            empty,
            0,
            sample_rate=22050,
            hop_size=512,
            alignment_offset_seconds=0.0,
            label_a="A",
            label_b="B",
        )
        self.assertTrue(widget.has_data)
        widget.set_message("Select a result")
        self.assertFalse(widget.has_data)
        self.assertEqual(widget.landmark_counts, (0, 0))


if __name__ == "__main__":
    unittest.main()
