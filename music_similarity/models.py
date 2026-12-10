"""Qt models used by the desktop interface."""
from __future__ import annotations

import os
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from .i18n import tr


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.realpath(os.path.abspath(path))))


class AudioFilesModel(QAbstractTableModel):
    def __init__(self, parent=None, language: str = "en") -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []
        self.language = language

    def headers(self) -> tuple[str, ...]:
        return (
            tr("filename", self.language),
            tr("folder", self.language),
            tr("format", self.language),
            tr("duration", self.language),
        )

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else 4

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            column = index.column()
            if column == 0:
                return row.get("name", "")
            if column == 1:
                return row.get("folder", "")
            if column == 2:
                return row.get("extension", "").upper().lstrip(".")
            if column == 3:
                duration = row.get("duration_seconds")
                if duration is None:
                    return tr("unknown", self.language)
                seconds = max(0, int(round(float(duration))))
                hours, remainder = divmod(seconds, 3600)
                minutes, seconds = divmod(remainder, 60)
                return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        if role == Qt.ItemDataRole.ToolTipRole:
            details = [row.get("path", "")]
            if row.get("sample_rate"):
                details.append(f"{tr('sample_rate', self.language)}: {row['sample_rate']} Hz")
            if row.get("channels"):
                details.append(f"{tr('channels', self.language)}: {row['channels']}")
            return "\n".join(details)
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.TextAlignmentRole and index.column() == 3:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def headerData(self, section: int, orientation: Qt.Orientation,
                   role: int = Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            headers = self.headers()
            if 0 <= section < len(headers):
                return headers[section]
        return None

    def set_language(self, language: str) -> None:
        if self.language == language:
            return
        self.language = language
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 3)
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._rows) - 1, 3),
                [Qt.ItemDataRole.DisplayRole],
            )

    def clear(self) -> None:
        self.beginResetModel()
        self._rows.clear()
        self.endResetModel()

    def append_rows(self, rows: list[dict[str, Any]]) -> None:
        if not rows:
            return
        start = len(self._rows)
        end = start + len(rows) - 1
        self.beginInsertRows(QModelIndex(), start, end)
        self._rows.extend(rows)
        self.endInsertRows()

    def remove_paths(self, paths: list[str] | set[str]) -> int:
        keys = {_path_key(path) for path in paths if path}
        removed = 0
        for row_index in range(len(self._rows) - 1, -1, -1):
            if _path_key(str(self._rows[row_index].get("path", ""))) in keys:
                self.beginRemoveRows(QModelIndex(), row_index, row_index)
                self._rows.pop(row_index)
                self.endRemoveRows()
                removed += 1
        return removed

    def record_at(self, row: int) -> dict[str, Any] | None:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def records(self) -> list[dict[str, Any]]:
        return list(self._rows)


class ComparisonResultsModel(QAbstractTableModel):
    """Pair-oriented result table with temporary mark checkboxes."""

    CHECK_COLUMN = 0
    REVIEW_COLUMN = 10

    def __init__(self, parent=None, language: str = "en") -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []
        self.language = language

    @staticmethod
    def _duration_text(value: Any) -> str:
        if value is None:
            return "—"
        try:
            seconds = max(0, int(round(float(value))))
        except (TypeError, ValueError, OverflowError):
            return "—"
        minutes, remainder = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02d}:{remainder:02d}" if hours else f"{minutes}:{remainder:02d}"

    @staticmethod
    def _size_text(value: Any) -> str:
        try:
            amount = max(0, int(value))
        except (TypeError, ValueError, OverflowError):
            return "—"
        units = ("B", "KB", "MB", "GB", "TB")
        size = float(amount)
        for unit in units:
            if size < 1024 or unit == units[-1]:
                return f"{size:.1f} {unit}" if unit != "B" else f"{int(size)} B"
            size /= 1024
        return "—"

    def headers(self) -> tuple[str, ...]:
        return (
            tr("result_checked", self.language),
            tr("file_a", self.language),
            tr("file_b", self.language),
            tr("result_audio_score", self.language),
            tr("result_coverage_a", self.language),
            tr("result_coverage_b", self.language),
            tr("result_durations", self.language),
            tr("result_sizes", self.language),
            tr("matched_landmarks", self.language),
            tr("time_offset", self.language),
            tr("review_status", self.language),
        )

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else 11

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.CheckStateRole and column == self.CHECK_COLUMN:
            return Qt.CheckState.Checked if row.get("_marked", False) else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            if column == self.CHECK_COLUMN:
                return ""
            if column == 1:
                return row.get("name_low", "")
            if column == 2:
                return row.get("name_high", "")
            if column == 3:
                return f"{float(row.get('similarity_score', 0.0)) * 100.0:.1f}%"
            if column == 4:
                return f"{float(row.get('coverage_low', 0.0)) * 100.0:.1f}%"
            if column == 5:
                return f"{float(row.get('coverage_high', 0.0)) * 100.0:.1f}%"
            if column == 6:
                return (
                    f"{self._duration_text(row.get('duration_low'))} / "
                    f"{self._duration_text(row.get('duration_high'))}"
                )
            if column == 7:
                return (
                    f"{self._size_text(row.get('size_low'))} / "
                    f"{self._size_text(row.get('size_high'))}"
                )
            if column == 8:
                return f"{int(row.get('matched_landmarks', 0)):,}"
            if column == 9:
                return f"{float(row.get('alignment_offset_seconds', 0.0)):+.3f} s"
            if column == self.REVIEW_COLUMN:
                return tr("review_" + str(row.get("review_status", "unreviewed")), self.language)
        if role == Qt.ItemDataRole.ToolTipRole and column in (1, 2):
            path_key = "path_low" if column == 1 else "path_high"
            return str(row.get(path_key, ""))
        if role == Qt.ItemDataRole.ToolTipRole and column == 3:
            return tr("result_audio_score_tip", self.language)
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.TextAlignmentRole and column >= 3:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def flags(self, index: QModelIndex):
        flags = super().flags(index)
        if index.isValid() and index.column() == self.CHECK_COLUMN:
            return flags | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index: QModelIndex, value: Any, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if (
            not index.isValid()
            or index.column() != self.CHECK_COLUMN
            or role != Qt.ItemDataRole.CheckStateRole
            or not (0 <= index.row() < len(self._rows))
        ):
            return False
        marked = value == Qt.CheckState.Checked or value == int(Qt.CheckState.Checked)
        self._rows[index.row()]["_marked"] = bool(marked)
        self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])
        return True

    def headerData(self, section: int, orientation: Qt.Orientation,
                   role: int = Qt.ItemDataRole.DisplayRole):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            values = self.headers()
            if 0 <= section < len(values):
                return values[section]
        return None

    def set_language(self, language: str) -> None:
        if self.language == language:
            return
        self.language = language
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 10)
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 1),
                self.index(len(self._rows) - 1, 10),
                [Qt.ItemDataRole.DisplayRole],
            )

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = [dict(row, _marked=False) for row in rows]
        self.endResetModel()

    def set_marked_rows(self, row_numbers: list[int], marked: bool) -> None:
        valid = sorted({row for row in row_numbers if 0 <= row < len(self._rows)})
        for row_number in valid:
            self._rows[row_number]["_marked"] = bool(marked)
            index = self.index(row_number, self.CHECK_COLUMN)
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])

    def toggle_rows(self, row_numbers: list[int]) -> None:
        valid = sorted({row for row in row_numbers if 0 <= row < len(self._rows)})
        for row_number in valid:
            self._rows[row_number]["_marked"] = not bool(self._rows[row_number].get("_marked", False))
            index = self.index(row_number, self.CHECK_COLUMN)
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])

    def unmark_all(self) -> None:
        self.set_marked_rows(
            [index for index, row in enumerate(self._rows) if row.get("_marked", False)],
            False,
        )

    def invert_marks(self) -> None:
        for row_number, row in enumerate(self._rows):
            row["_marked"] = not bool(row.get("_marked", False))
            index = self.index(row_number, self.CHECK_COLUMN)
            self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])

    def marked_rows(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self._rows if row.get("_marked", False)]

    def marked_comparison_ids(self) -> list[int]:
        return sorted({
            int(row["comparison_id"])
            for row in self._rows
            if row.get("_marked", False) and row.get("comparison_id") is not None
        })

    def marked_count(self) -> int:
        return sum(1 for row in self._rows if row.get("_marked", False))

    def remove_comparison_ids(self, comparison_ids: list[int] | set[int]) -> int:
        selected = {int(value) for value in comparison_ids}
        removed = 0
        for row_number in range(len(self._rows) - 1, -1, -1):
            if int(self._rows[row_number].get("comparison_id", -1)) in selected:
                self.beginRemoveRows(QModelIndex(), row_number, row_number)
                self._rows.pop(row_number)
                self.endRemoveRows()
                removed += 1
        return removed

    def remove_for_paths(self, paths: list[str] | set[str]) -> int:
        selected = {_path_key(path) for path in paths if path}
        removed = 0
        for row_number in range(len(self._rows) - 1, -1, -1):
            row = self._rows[row_number]
            pair_paths = {
                _path_key(str(row.get("path_low") or "")),
                _path_key(str(row.get("path_high") or "")),
            }
            if selected & pair_paths:
                self.beginRemoveRows(QModelIndex(), row_number, row_number)
                self._rows.pop(row_number)
                self.endRemoveRows()
                removed += 1
        return removed

    def record_at(self, row: int) -> dict[str, Any] | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def rows(self) -> list[dict[str, Any]]:
        return list(self._rows)

    def update_review_status(
        self, comparison_id: int, review_status: str, reviewed_at: str | None = None
    ) -> bool:
        for row_index, row in enumerate(self._rows):
            if int(row.get("comparison_id", -1)) == int(comparison_id):
                row["review_status"] = str(review_status)
                row["reviewed_at"] = reviewed_at
                self.dataChanged.emit(
                    self.index(row_index, self.REVIEW_COLUMN),
                    self.index(row_index, self.REVIEW_COLUMN),
                    [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.UserRole],
                )
                return True
        return False
