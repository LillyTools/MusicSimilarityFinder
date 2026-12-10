"""Paint a time-aligned view of cached spectral landmark fingerprints."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QPainter, QPen, QPalette
from PySide6.QtWidgets import QWidget

from .i18n import tr


class FingerprintPlotWidget(QWidget):
    """Two aligned landmark plots, one per recording."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._landmarks_a = None
        self._landmarks_b = None
        self._frame_count_a = 0
        self._frame_count_b = 0
        self._sample_rate = 22050
        self._hop_size = 512
        self._offset_seconds = 0.0
        self._label_a = "A"
        self._label_b = "B"
        self.language = "en"
        self._message = tr("fingerprint_plot_select_hint", self.language)
        self.setMinimumHeight(220)

    @property
    def has_data(self) -> bool:
        return self._landmarks_a is not None and self._landmarks_b is not None

    @property
    def landmark_counts(self) -> tuple[int, int]:
        return (
            0 if self._landmarks_a is None else len(self._landmarks_a),
            0 if self._landmarks_b is None else len(self._landmarks_b),
        )

    def set_language(self, language: str) -> None:
        self.language = language
        self.update()

    def set_message(self, message: str) -> None:
        self._landmarks_a = None
        self._landmarks_b = None
        self._message = str(message)
        self.update()

    def set_fingerprints(
        self,
        landmarks_a: Any,
        frame_count_a: int,
        landmarks_b: Any,
        frame_count_b: int,
        *,
        sample_rate: int,
        hop_size: int,
        alignment_offset_seconds: float,
        label_a: str,
        label_b: str,
    ) -> None:
        if sample_rate < 1 or hop_size < 1:
            raise ValueError("Fingerprint sample rate and hop size must be positive")
        self._landmarks_a = landmarks_a
        self._landmarks_b = landmarks_b
        self._frame_count_a = max(0, int(frame_count_a))
        self._frame_count_b = max(0, int(frame_count_b))
        self._sample_rate = int(sample_rate)
        self._hop_size = int(hop_size)
        self._offset_seconds = float(alignment_offset_seconds)
        self._label_a = str(label_a)
        self._label_b = str(label_b)
        self._message = ""
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(760, 280)

    @staticmethod
    def _duration(frame_count: int, hop_size: int, sample_rate: int) -> float:
        return max(0.0, frame_count * hop_size / sample_rate)

    def _draw_landmarks(
        self,
        painter: QPainter,
        plot_rect: QRectF,
        landmarks: Any,
        frame_count: int,
        timeline_start: float,
        timeline_span: float,
        offset_seconds: float,
        color,
    ) -> None:
        count = len(landmarks)
        if count == 0 or frame_count <= 0:
            painter.setPen(self.palette().color(QPalette.ColorRole.Mid))
            painter.drawText(
                plot_rect,
                Qt.AlignmentFlag.AlignCenter,
                tr("fingerprint_plot_no_landmarks", self.language),
            )
            return

        painter.setPen(QPen(color, 2))
        sample_step = max(1, count // 9000)
        for index in range(0, count, sample_step):
            landmark_hash = int(landmarks[index][0])
            frame_index = int(landmarks[index][1])
            anchor_group = (landmark_hash >> 18) & 0x3FF
            time_seconds = (
                frame_index * self._hop_size / self._sample_rate
                - offset_seconds
            )
            x_ratio = (time_seconds - timeline_start) / timeline_span
            if x_ratio < 0.0 or x_ratio > 1.0:
                continue
            y_ratio = anchor_group / 1023.0
            x = plot_rect.left() + x_ratio * plot_rect.width()
            y = plot_rect.bottom() - y_ratio * plot_rect.height()
            painter.drawPoint(QPointF(x, y))

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        palette = self.palette()
        background = palette.color(QPalette.ColorRole.Base)
        foreground = palette.color(QPalette.ColorRole.Text)
        muted = palette.color(QPalette.ColorRole.Mid)
        color_a = palette.color(QPalette.ColorRole.Highlight)
        color_b = palette.color(QPalette.ColorRole.Link)
        painter.fillRect(self.rect(), background)
        painter.setPen(foreground)

        if not self.has_data:
            painter.drawText(
                self.rect().adjusted(12, 8, -12, -8),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                self._message,
            )
            painter.end()
            return

        duration_a = self._duration(
            self._frame_count_a, self._hop_size, self._sample_rate
        )
        duration_b = self._duration(
            self._frame_count_b, self._hop_size, self._sample_rate
        )
        timeline_start = min(0.0, -self._offset_seconds)
        timeline_end = max(duration_a, duration_b - self._offset_seconds)
        timeline_span = max(0.001, timeline_end - timeline_start)

        left_margin = 58.0
        right_margin = 16.0
        top_margin = 16.0
        bottom_margin = 28.0
        lane_gap = 18.0
        lane_height = max(
            56.0,
            (self.height() - top_margin - bottom_margin - lane_gap) / 2.0,
        )
        lane_specs = (
            (self._label_a, self._landmarks_a, self._frame_count_a, 0.0, color_a),
            (
                self._label_b,
                self._landmarks_b,
                self._frame_count_b,
                self._offset_seconds,
                color_b,
            ),
        )
        plot_width = max(1.0, self.width() - left_margin - right_margin)

        for lane_index, (label, landmarks, frame_count, offset, color) in enumerate(lane_specs):
            lane_top = top_margin + lane_index * (lane_height + lane_gap)
            painter.setPen(foreground)
            painter.drawText(
                QRectF(left_margin, lane_top, plot_width, 16),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                f"{label}  ({len(landmarks):,} landmarks)",
            )
            plot_rect = QRectF(
                left_margin,
                lane_top + 18,
                plot_width,
                lane_height - 24,
            )
            painter.setPen(QPen(muted, 1))
            painter.drawRect(plot_rect)
            for tick in range(1, 5):
                y = plot_rect.top() + plot_rect.height() * tick / 5.0
                painter.drawLine(
                    QPointF(plot_rect.left(), y),
                    QPointF(plot_rect.right(), y),
                )
            self._draw_landmarks(
                painter,
                plot_rect,
                landmarks,
                frame_count,
                timeline_start,
                timeline_span,
                offset,
                color,
            )

        painter.setPen(muted)
        label_rect = QRectF(
            left_margin,
            self.height() - bottom_margin + 2,
            plot_width,
            18,
        )
        painter.drawText(
            label_rect,
            Qt.AlignmentFlag.AlignCenter,
            tr(
                "fingerprint_plot_time_axis",
                self.language,
                offset=self._offset_seconds,
            ),
        )
        painter.end()
