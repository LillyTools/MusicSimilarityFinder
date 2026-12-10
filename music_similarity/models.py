"""Qt models used by the desktop interface."""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from .i18n import tr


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
                self.index(0, 3),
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

    def record_at(self, row: int) -> dict[str, Any] | None:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def records(self) -> list[dict[str, Any]]:
        return list(self._rows)



class ComparisonResultsModel(QAbstractTableModel):
    """Virtualized table model for experimental fingerprint overlap results."""

    def __init__(self, parent=None, language: str = "en") -> None:
        super().__init__(parent)
        self._rows: list[dict[str, Any]] = []
        self.language = language

    def headers(self) -> tuple[str, ...]:
        return (
            tr("file_a", self.language),
            tr("file_b", self.language),
            tr("landmark_score", self.language),
            tr("coverage", self.language),
            tr("matched_landmarks", self.language),
            tr("time_offset", self.language),
        )

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        return 0 if parent.isValid() else 6

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        row = self._rows[index.row()]
        column = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if column == 0:
                return row.get("name_low", "")
            if column == 1:
                return row.get("name_high", "")
            if column == 2:
                return f"{float(row.get('similarity_score', 0.0)) * 100.0:.1f}%"
            if column == 3:
                low = float(row.get("coverage_low", 0.0)) * 100.0
                high = float(row.get("coverage_high", 0.0)) * 100.0
                return f"{low:.1f}% / {high:.1f}%"
            if column == 4:
                return f"{int(row.get('matched_landmarks', 0)):,}"
            if column == 5:
                return f"{float(row.get('alignment_offset_seconds', 0.0)):+.3f} s"
        if role == Qt.ItemDataRole.ToolTipRole and column in (0, 1):
            path_key = "path_low" if column == 0 else "path_high"
            return str(row.get(path_key, ""))
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.TextAlignmentRole and column >= 2:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ):
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            values = self.headers()
            if 0 <= section < len(values):
                return values[section]
        return None

    def set_language(self, language: str) -> None:
        if self.language == language:
            return
        self.language = language
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 5)
        if self._rows:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(self._rows) - 1, 5),
                [Qt.ItemDataRole.DisplayRole],
            )

    def set_rows(self, rows: list[dict[str, Any]]) -> None:
        self.beginResetModel()
        self._rows = [dict(row) for row in rows]
        self.endResetModel()

    def record_at(self, row: int) -> dict[str, Any] | None:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def rows(self) -> list[dict[str, Any]]:
        return list(self._rows)
