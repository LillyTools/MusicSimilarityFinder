"""Main desktop window with localized text and drag-and-drop folder support."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import Qt, QDir, QEvent, QModelIndex, QTimer, Signal, QUrl
from PySide6.QtGui import QAction, QDragEnterEvent, QDragMoveEvent, QDropEvent
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFileSystemModel, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QSplitter,
    QStatusBar, QTabWidget, QTableView, QTreeView, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QHeaderView, QPlainTextEdit, QToolBar, QMenu, QToolButton,
    QGroupBox, QSlider, QDialog, QDialogButtonBox, QTextBrowser,
)

from .i18n import resolve_language, tr
from .audio_fingerprint import FINGERPRINT_VERSION
from .analysis_worker import (
    CandidateQueueWorker,
    FingerprintComparisonWorker,
    FingerprintPreviewWorker,
    ReviewExportWorker,
)
from .database import AudioIndexStore
from .models import AudioFilesModel, ComparisonResultsModel
from .scanner import ScanWorker
from .settings import save_settings
from .settings_dialog import SettingsDialog
from .fingerprint_visualization import FingerprintPlotWidget

logger = logging.getLogger(__name__)


def _dropped_local_directories(event) -> list[str]:
    mime = event.mimeData()
    if not mime.hasUrls():
        return []
    paths: list[str] = []
    for url in mime.urls():
        if isinstance(url, QUrl) and url.isLocalFile():
            path = os.path.abspath(url.toLocalFile())
            if os.path.isdir(path):
                paths.append(path)
    return paths


class FolderDropTreeView(QTreeView):
    folders_dropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setDropIndicatorShown(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if _dropped_local_directories(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if _dropped_local_directories(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = _dropped_local_directories(event)
        if paths:
            self.folders_dropped.emit(paths)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()


class FolderDropList(QTreeWidget):
    folders_dropped = Signal(list)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DropOnly)
        self.setDropIndicatorShown(True)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if _dropped_local_directories(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if _dropped_local_directories(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = _dropped_local_directories(event)
        if paths:
            self.folders_dropped.emit(paths)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()


class CheckableResultsTableView(QTableView):
    """Table view that toggles selected row marks with the Space key."""

    mark_toggle_requested = Signal()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.mark_toggle_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self, settings: dict, settings_path: Path) -> None:
        super().__init__()
        self.settings = settings
        self.settings_path = settings_path
        self.index_store: AudioIndexStore | None = None
        try:
            self.index_store = AudioIndexStore(settings_path.with_name("audio_index.sqlite3"))
        except Exception:
            logger.exception("Could not initialize the persistent audio index")
        self._scanned_file_ids: set[int] = set()
        self.candidate_worker: CandidateQueueWorker | None = None
        self.fingerprint_worker: FingerprintComparisonWorker | None = None
        self.queueing_candidates = False
        self.analyzing_audio = False
        self._fingerprint_analysis_summary: dict | None = None
        self.media_player = None
        self.audio_output = None
        self._playback_is_seeking = False
        self._current_playback_side: str | None = None
        self.fingerprint_preview_worker: FingerprintPreviewWorker | None = None
        self.review_export_worker: ReviewExportWorker | None = None
        self._pending_fingerprint_preview: dict | None = None
        self._selected_comparison_id: int | None = None
        self._candidate_queue_result: tuple[int, int, bool] | None = None
        self.language = resolve_language(settings.get("ui", {}).get("language", "auto"))
        self.worker: ScanWorker | None = None
        self.scanning = False
        self.paused = False
        self._last_scan_summary: tuple[int, int, int] | None = None
        self._adjusting_file_columns = False

        self.setAcceptDrops(True)
        self.resize(
            int(settings["ui"].get("window_width", 1280)),
            int(settings["ui"].get("window_height", 820)),
        )
        self._build_actions()
        self._build_ui()
        self._load_folder_roots()
        self._restore_ui_state()
        self.setWindowTitle(tr("app_title", self.language))

        warning = settings.get("_load_warning")
        if warning:
            self.statusBar().showMessage(str(warning), 10000)

    def _build_actions(self) -> None:
        self.action_add_folder = QAction(self)
        self.action_add_folder.triggered.connect(self.add_folder_dialog)
        self.action_start = QAction(self)
        self.action_start.triggered.connect(self.start_scan)
        self.action_pause = QAction(self)
        self.action_pause.setEnabled(False)
        self.action_pause.triggered.connect(self.toggle_pause)
        self.action_stop = QAction(self)
        self.action_stop.setEnabled(False)
        self.action_stop.triggered.connect(self.stop_scan)
        self.action_settings = QAction(self)
        self.action_settings.triggered.connect(self.open_settings)
        self.action_exit = QAction(self)
        self.action_exit.triggered.connect(self.close)
        self.action_about = QAction(self)
        self.action_about.triggered.connect(self.show_about)
        self._retranslate_actions()

    def _build_ui(self) -> None:
        # Keep every primary command on one fixed top row. The menu bar and
        # separate right toolbar are intentionally not used.
        self.menuBar().hide()

        self.main_toolbar = QToolBar(tr("toolbar_main", self.language), self)
        self.main_toolbar.setObjectName("mainCommandToolbar")
        self.main_toolbar.setMovable(False)
        self.main_toolbar.setFloatable(False)
        self.main_toolbar.setAllowedAreas(Qt.ToolBarArea.TopToolBarArea)
        self.main_toolbar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.main_toolbar.addAction(self.action_add_folder)
        self.main_toolbar.addAction(self.action_start)
        self.main_toolbar.addAction(self.action_pause)
        self.main_toolbar.addAction(self.action_stop)
        self.main_toolbar.addSeparator()
        self.main_toolbar.addAction(self.action_settings)
        self.main_toolbar.addAction(self.action_about)
        self.main_toolbar.addSeparator()

        self.other_menu = QMenu(self)
        self.other_button = QToolButton(self)
        self.other_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.other_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.other_button.setMenu(self.other_menu)
        self.main_toolbar.addWidget(self.other_button)
        # Exit is a primary toolbar action, immediately to the right of Other.
        self.main_toolbar.addAction(self.action_exit)

        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.main_toolbar)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.folder_tab = self._create_folder_tab()
        self.results_tab = self._create_results_tab()
        self.analysis_tab = self._create_analysis_tab()
        self.tabs.addTab(self.folder_tab, "")
        self.tabs.addTab(self.results_tab, "")
        self.tabs.addTab(self.analysis_tab, "")
        self.tabs.currentChanged.connect(self._save_ui_state)

        status = QStatusBar()
        self.setStatusBar(status)
        self.status_label = QLabel()
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(190)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        status.addWidget(self.status_label, 1)
        status.addPermanentWidget(self.progress_bar)
        self._retranslate_ui()

    def _create_folder_tab(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(7)

        left = QWidget()
        left.setMinimumWidth(250)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)

        self.folder_explorer_label = QLabel()
        left_layout.addWidget(self.folder_explorer_label)

        self.folder_model = QFileSystemModel(self)
        self.folder_model.setFilter(
            QDir.Filter.AllDirs | QDir.Filter.NoDotAndDotDot | QDir.Filter.Drives
        )
        self.folder_model.setRootPath("")
        self.folder_tree_view = FolderDropTreeView()
        self.folder_tree_view.setModel(self.folder_model)
        self.folder_tree_view.setRootIndex(QModelIndex())
        self.folder_tree_view.setHeaderHidden(True)
        self.folder_tree_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.folder_tree_view.folders_dropped.connect(self.add_dropped_folders)
        for column in range(1, 4):
            self.folder_tree_view.hideColumn(column)
        self.folder_tree_view.doubleClicked.connect(self._add_tree_selection)
        left_layout.addWidget(self.folder_tree_view, 3)

        self.folder_drop_hint = QLabel()
        self.folder_drop_hint.setWordWrap(True)
        self.folder_drop_hint.setStyleSheet("color: palette(mid); padding: 3px;")
        left_layout.addWidget(self.folder_drop_hint)

        folder_buttons = QHBoxLayout()
        self.add_selected_button = QPushButton()
        self.add_selected_button.clicked.connect(self._add_tree_selection)
        self.add_manual_button = QPushButton()
        self.add_manual_button.clicked.connect(self.add_folder_dialog)
        self.remove_folder_button = QPushButton()
        self.remove_folder_button.clicked.connect(self.remove_selected_folders)
        folder_buttons.addWidget(self.add_selected_button)
        folder_buttons.addWidget(self.add_manual_button)
        folder_buttons.addWidget(self.remove_folder_button)
        left_layout.addLayout(folder_buttons)

        self.target_folders_label = QLabel()
        left_layout.addWidget(self.target_folders_label)
        self.folder_list = FolderDropList()
        self.folder_list.setHeaderLabels([""])
        self.folder_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.folder_list.itemChanged.connect(self._folder_item_changed)
        self.folder_list.folders_dropped.connect(self.add_dropped_folders)
        self.folder_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.folder_list.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.folder_list.header().setStretchLastSection(False)
        self.folder_list.header().resizeSection(0, 340)
        self.folder_list.setToolTip(tr("folder_drop_tooltip", self.language))
        left_layout.addWidget(self.folder_list, 2)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.file_heading = QLabel()
        right_layout.addWidget(self.file_heading)

        self.files_model = AudioFilesModel(parent=self, language=self.language)
        self.files_view = QTableView()
        self.files_view.setModel(self.files_model)
        self.files_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.files_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files_view.setAlternatingRowColors(True)
        self.files_view.setSortingEnabled(False)
        self.files_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        header = self.files_view.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.sectionResized.connect(self._on_file_column_resized)
        # The viewport becomes narrower when Qt shows the vertical scrollbar.
        # Watch both geometry changes and row-range changes so the columns are
        # recalculated after the scrollbar's visibility has settled.
        self.files_view.viewport().installEventFilter(self)
        self.files_view.verticalScrollBar().rangeChanged.connect(
            self._schedule_balance_file_columns
        )
        self.files_view.setToolTip(tr("resize_columns_tip", self.language))
        self._apply_fixed_file_columns()
        QTimer.singleShot(0, self._balance_file_columns)
        # The table must be part of the right pane layout. Without this widget
        # insertion, scan batches reach the model but remain invisible.
        right_layout.addWidget(self.files_view, 1)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        splitter.setSizes([360, 920])
        splitter.splitterMoved.connect(lambda *_: QTimer.singleShot(0, self._balance_file_columns))
        page_layout.addWidget(splitter)
        self.folder_splitter = splitter
        return page

    def _apply_fixed_file_columns(self) -> None:
        metrics = self.files_view.fontMetrics()
        format_width = metrics.horizontalAdvance("MMMMM") + 18
        duration_width = metrics.horizontalAdvance("00:00:00") + 22
        self.file_format_width = format_width
        self.file_duration_width = duration_width
        header = self.files_view.horizontalHeader()
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        header.resizeSection(2, format_width)
        header.resizeSection(3, duration_width)

    def eventFilter(self, watched, event) -> bool:
        if (
            getattr(self, "files_view", None) is not None
            and watched is self.files_view.viewport()
            and event.type() == QEvent.Type.Resize
        ):
            self._schedule_balance_file_columns()
        return super().eventFilter(watched, event)

    def _schedule_balance_file_columns(self, *_args) -> None:
        # Defer until QAbstractScrollArea has finished showing/hiding scrollbars
        # and has assigned the final viewport geometry.
        QTimer.singleShot(0, self._balance_file_columns)

    def _balance_file_columns(self) -> None:
        if not hasattr(self, "files_view"):
            return
        # QTableView.viewport() already excludes the visible vertical scrollbar.
        # Recompute on viewport resize so that this width is always current.
        viewport_width = max(0, self.files_view.viewport().width())
        preferred_fixed_width = self.file_format_width + self.file_duration_width

        # Keep the fixed columns at their preferred widths when possible. In a
        # very narrow pane, shrink them proportionally rather than forcing the
        # variable columns to overflow the viewport.
        if preferred_fixed_width > viewport_width and preferred_fixed_width > 0:
            format_width = int(viewport_width * self.file_format_width / preferred_fixed_width)
            duration_width = viewport_width - format_width
        else:
            format_width = self.file_format_width
            duration_width = self.file_duration_width

        header = self.files_view.horizontalHeader()
        self._adjusting_file_columns = True
        if header.sectionSize(2) != format_width:
            header.resizeSection(2, format_width)
        if header.sectionSize(3) != duration_width:
            header.resizeSection(3, duration_width)

        remaining = max(0, viewport_width - format_width - duration_width)
        ratio = float(self.settings.get("ui", {}).get("file_name_column_ratio", 0.5))
        ratio = min(0.8, max(0.2, ratio))
        name_width = int(remaining * ratio)
        self.files_view.setColumnWidth(0, name_width)
        self.files_view.setColumnWidth(1, remaining - name_width)
        self._adjusting_file_columns = False

    def _on_file_column_resized(self, logical_index: int, _old_size: int, _new_size: int) -> None:
        if self._adjusting_file_columns or logical_index not in (0, 1):
            return
        first = self.files_view.columnWidth(0)
        second = self.files_view.columnWidth(1)
        total = first + second
        if total > 0:
            self.settings.setdefault("ui", {})["file_name_column_ratio"] = min(0.8, max(0.2, first / total))
            self._save_settings()

    def _create_results_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.results_title = QLabel()
        self.results_title.setStyleSheet("font-size: 16px; font-weight: 600;")
        layout.addWidget(self.results_title)
        self.results_message = QLabel()
        self.results_message.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.results_message.setWordWrap(True)
        layout.addWidget(self.results_message)

        self.results_model = ComparisonResultsModel(parent=self, language=self.language)
        self.results_view = CheckableResultsTableView()
        self.results_view.setModel(self.results_model)
        self.results_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.results_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.results_view.setAlternatingRowColors(True)
        self.results_view.setSortingEnabled(False)
        self.results_view.setWordWrap(False)
        self.results_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.results_view.customContextMenuRequested.connect(self._show_results_context_menu)
        self.results_view.mark_toggle_requested.connect(self._toggle_selected_result_marks)
        self.results_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.results_view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        result_header = self.results_view.horizontalHeader()
        result_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        result_header.setStretchLastSection(False)
        result_header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        result_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for column, width in {
            0: 48, 3: 105, 4: 95, 5: 95, 6: 130, 7: 150, 8: 105, 9: 115, 10: 135,
        }.items():
            self.results_view.setColumnWidth(column, width)
        self.results_view.verticalHeader().setDefaultSectionSize(25)
        self.results_view.selectionModel().currentRowChanged.connect(
            self._on_result_current_changed
        )
        self.results_model.dataChanged.connect(self._update_marked_actions)
        self.results_model.modelReset.connect(self._update_marked_actions)
        self.results_model.rowsRemoved.connect(self._update_marked_actions)
        self.results_model.rowsRemoved.connect(self._update_results_count_display)
        self.results_model.modelReset.connect(self._update_results_count_display)

        table_panel = QWidget()
        table_layout = QVBoxLayout(table_panel)
        table_layout.setContentsMargins(0, 0, 0, 0)
        result_actions = QHBoxLayout()
        self.results_marked_label = QLabel()
        result_actions.addWidget(self.results_marked_label, 1)
        self.remove_marked_button = QPushButton()
        self.remove_marked_button.clicked.connect(self._remove_marked_results)
        self.delete_marked_files_button = QPushButton()
        self.delete_marked_files_button.clicked.connect(self._delete_marked_audio_files)
        result_actions.addWidget(self.remove_marked_button)
        result_actions.addWidget(self.delete_marked_files_button)
        table_layout.addLayout(result_actions)
        table_layout.addWidget(self.results_view, 1)

        detail_panel = QWidget()
        detail_layout = QHBoxLayout(detail_panel)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        left_detail = QWidget()
        left_layout = QVBoxLayout(left_detail)
        left_layout.setContentsMargins(0, 0, 0, 0)

        review_group = QGroupBox()
        self.review_group = review_group
        review_layout = QVBoxLayout(review_group)
        self.review_status_label = QLabel()
        review_layout.addWidget(self.review_status_label)
        review_buttons = QHBoxLayout()
        self.review_same_button = QPushButton()
        self.review_different_button = QPushButton()
        self.review_hold_button = QPushButton()
        self.review_reset_button = QPushButton()
        self.review_same_button.clicked.connect(lambda: self._set_selected_review_status("same_recording"))
        self.review_different_button.clicked.connect(lambda: self._set_selected_review_status("different_recording"))
        self.review_hold_button.clicked.connect(lambda: self._set_selected_review_status("hold"))
        self.review_reset_button.clicked.connect(lambda: self._set_selected_review_status("unreviewed"))
        for button in (
            self.review_same_button, self.review_different_button,
            self.review_hold_button, self.review_reset_button,
        ):
            button.setEnabled(False)
            review_buttons.addWidget(button)
        review_layout.addLayout(review_buttons)
        review_export_row = QHBoxLayout()
        review_export_row.addStretch(1)
        self.review_export_button = QPushButton()
        self.review_export_button.setEnabled(self.index_store is not None)
        self.review_export_button.clicked.connect(self._export_reviewed_labels)
        review_export_row.addWidget(self.review_export_button)
        review_layout.addLayout(review_export_row)
        left_layout.addWidget(review_group)

        playback_group = QGroupBox()
        self.playback_group = playback_group
        playback_layout = QVBoxLayout(playback_group)
        self.playback_selection_label = QLabel()
        self.playback_selection_label.setWordWrap(True)
        playback_layout.addWidget(self.playback_selection_label)
        playback_buttons = QHBoxLayout()
        self.play_a_button = QPushButton()
        self.play_b_button = QPushButton()
        self.play_pause_button = QPushButton()
        self.play_stop_button = QPushButton()
        for button in (self.play_a_button, self.play_b_button, self.play_pause_button, self.play_stop_button):
            button.setEnabled(False)
            playback_buttons.addWidget(button)
        self.play_a_button.clicked.connect(lambda: self._play_result_side("A"))
        self.play_b_button.clicked.connect(lambda: self._play_result_side("B"))
        self.play_pause_button.clicked.connect(self._toggle_audio_playback)
        self.play_stop_button.clicked.connect(self._stop_audio_playback)
        playback_layout.addLayout(playback_buttons)
        playback_seek_row = QHBoxLayout()
        self.playback_position_slider = QSlider(Qt.Orientation.Horizontal)
        self.playback_position_slider.setRange(0, 0)
        self.playback_position_slider.setEnabled(False)
        self.playback_position_slider.sliderPressed.connect(self._on_playback_slider_pressed)
        self.playback_position_slider.sliderReleased.connect(self._on_playback_slider_released)
        self.playback_time_label = QLabel("00:00 / 00:00")
        self.playback_time_label.setMinimumWidth(110)
        playback_seek_row.addWidget(self.playback_position_slider, 1)
        playback_seek_row.addWidget(self.playback_time_label)
        playback_layout.addLayout(playback_seek_row)
        left_layout.addWidget(playback_group)
        left_layout.addStretch(1)

        self.fingerprint_plot_title = QLabel()
        self.fingerprint_plot = FingerprintPlotWidget()
        self.fingerprint_plot.setMinimumHeight(170)
        self.fingerprint_plot.setMaximumHeight(250)
        self.fingerprint_plot.set_message(tr("fingerprint_plot_select_hint", self.language))
        plot_panel = QWidget()
        plot_layout = QVBoxLayout(plot_panel)
        plot_layout.setContentsMargins(0, 0, 0, 0)
        plot_layout.addWidget(self.fingerprint_plot_title)
        plot_layout.addWidget(self.fingerprint_plot, 1)
        detail_layout.addWidget(left_detail, 2)
        detail_layout.addWidget(plot_panel, 3)

        self.results_splitter = QSplitter(Qt.Orientation.Vertical)
        self.results_splitter.addWidget(table_panel)
        self.results_splitter.addWidget(detail_panel)
        self.results_splitter.setStretchFactor(0, 4)
        self.results_splitter.setStretchFactor(1, 2)
        self.results_splitter.setSizes([560, 250])
        layout.addWidget(self.results_splitter, 1)
        self._update_marked_actions()
        return page

    def _create_analysis_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.analysis_title = QLabel()
        layout.addWidget(self.analysis_title)
        self.analysis_log = QPlainTextEdit()
        self.analysis_log.setReadOnly(True)
        layout.addWidget(self.analysis_log)
        return page

    def _retranslate_actions(self) -> None:
        language = self.language
        self.action_add_folder.setText(tr("add_folder", language))
        self.action_start.setText(tr("start_scan", language))
        self.action_pause.setText(tr("resume" if self.paused else "pause", language))
        self.action_stop.setText(tr("stop", language))
        self.action_settings.setText(tr("settings", language))
        self.action_exit.setText(tr("exit", language))
        self.action_about.setText(tr("about", language))
        self.action_add_folder.setToolTip(tr("folder_drop_tooltip", language))
        self.action_start.setToolTip(tr("start_scan", language))
        self.action_pause.setToolTip(tr("resume" if self.paused else "pause", language))
        self.action_stop.setToolTip(tr("stop", language))
        self.action_settings.setToolTip(tr("settings", language))

    def _retranslate_ui(self) -> None:
        language = self.language
        self.setWindowTitle(tr("app_title", language))
        self.main_toolbar.setWindowTitle(tr("toolbar_main", language))
        self.other_button.setText(tr("other", language))
        self.tabs.setTabText(0, tr("tab_folders", language))
        self.tabs.setTabText(1, tr("tab_results", language))
        self.tabs.setTabText(2, tr("tab_analysis", language))
        self.folder_explorer_label.setText(tr("folder_explorer", language))
        self.folder_drop_hint.setText(tr("folder_drop_hint", language))
        self.add_selected_button.setText(tr("add_selected", language))
        self.add_manual_button.setText(tr("browse", language))
        self.remove_folder_button.setText(tr("remove_selected", language))
        self.target_folders_label.setText(tr("target_folders", language))
        self.folder_list.setHeaderLabels([tr("target_folders", language)])
        self.file_heading.setText(tr("target_files", language))
        self.results_title.setText(tr("results_title", language))
        self.results_marked_label.setText(
            tr("results_marked_count", language, count=self.results_model.marked_count())
        )
        self.remove_marked_button.setText(tr("results_remove_marked", language))
        self.delete_marked_files_button.setText(tr("results_delete_marked_files", language))
        self.review_group.setTitle(tr("review_group", language))
        self.review_same_button.setText(tr("review_mark_same", language))
        self.review_different_button.setText(tr("review_mark_different", language))
        self.review_hold_button.setText(tr("review_mark_hold", language))
        self.review_reset_button.setText(tr("review_mark_unreviewed", language))
        self.review_export_button.setText(tr("review_export", language))
        self.playback_group.setTitle(tr("playback_group", language))
        self.fingerprint_plot_title.setText(tr("fingerprint_plot_title", language))
        self.fingerprint_plot.set_language(language)
        if self._selected_comparison_id is None:
            self.fingerprint_plot.set_message(tr("fingerprint_plot_select_hint", language))
        self.play_a_button.setText(tr("play_a", language))
        self.play_b_button.setText(tr("play_b", language))
        self.play_stop_button.setText(tr("play_stop", language))
        self.playback_selection_label.setText(
            tr("playback_select_result", language)
            if self.results_view.currentIndex().row() < 0
            else self.playback_selection_label.text()
        )
        self._update_playback_pause_button_text()
        self.results_model.set_language(language)
        self._update_results_count_display()
        self._update_marked_actions()
        self.analysis_title.setText(tr("analysis_title", language))
        self.analysis_log.setPlaceholderText(tr("analysis_placeholder", language))
        self.folder_list.setToolTip(tr("folder_drop_tooltip", language))
        self.files_view.setToolTip(tr("resize_columns_tip", language))
        self.files_model.set_language(language)
        if not self.scanning:
            self.status_label.setText(tr("ready", language))
        self._retranslate_actions()
        self._update_folder_count()

    def _create_menu_about(self) -> None:
        pass

    def _load_folder_roots(self) -> None:
        for folder in self.settings.get("folders", []):
            self._append_folder_item(str(folder), save=False)
        self._update_folder_count()

    def _append_folder_item(self, path: str, save: bool = True) -> bool:
        absolute = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(absolute):
            return False
        normalized = os.path.normcase(os.path.normpath(os.path.realpath(absolute)))
        for index in range(self.folder_list.topLevelItemCount()):
            item = self.folder_list.topLevelItem(index)
            existing_path = str(item.data(0, Qt.ItemDataRole.UserRole) or "")
            existing = os.path.normcase(os.path.normpath(os.path.realpath(existing_path)))
            if existing == normalized:
                return False

        item = QTreeWidgetItem([absolute])
        item.setData(0, Qt.ItemDataRole.UserRole, absolute)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Checked)
        item.setToolTip(0, absolute)
        self.folder_list.addTopLevelItem(item)
        self._update_folder_count()
        if save:
            self._persist_folders()
        return True

    def add_dropped_folders(self, paths: list[str]) -> None:
        added = 0
        ignored_files = 0
        for path in paths:
            if os.path.isdir(path):
                added += int(self._append_folder_item(path, save=False))
            else:
                ignored_files += 1
        if added:
            self._persist_folders()
            self.statusBar().showMessage(tr("drop_added", self.language, count=added), 5000)
        elif ignored_files:
            self.statusBar().showMessage(tr("drop_only_folders", self.language), 5000)
        else:
            self.statusBar().showMessage(tr("drop_none", self.language), 3500)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if _dropped_local_directories(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if _dropped_local_directories(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = _dropped_local_directories(event)
        if paths:
            self.add_dropped_folders(paths)
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def _add_tree_selection(self, *_args) -> None:
        index = self.folder_tree_view.currentIndex()
        if not index.isValid():
            return
        path = self.folder_model.filePath(index)
        if os.path.isdir(path):
            if self._append_folder_item(path):
                self.statusBar().showMessage(tr("drop_added", self.language, count=1), 3000)

    def add_folder_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(self, tr("folder_picker_title", self.language))
        if path:
            self._append_folder_item(path)

    def remove_selected_folders(self) -> None:
        for item in self.folder_list.selectedItems():
            index = self.folder_list.indexOfTopLevelItem(item)
            if index >= 0:
                self.folder_list.takeTopLevelItem(index)
        self._persist_folders()
        self._update_folder_count()

    def _folder_item_changed(self, _item, _column) -> None:
        self._persist_folders()

    def _selected_folders(self) -> list[str]:
        selected: list[str] = []
        for index in range(self.folder_list.topLevelItemCount()):
            item = self.folder_list.topLevelItem(index)
            if item.checkState(0) == Qt.CheckState.Checked:
                path = str(item.data(0, Qt.ItemDataRole.UserRole))
                if os.path.isdir(path):
                    selected.append(path)
        return selected

    def _persist_folders(self) -> None:
        folders = []
        for index in range(self.folder_list.topLevelItemCount()):
            item = self.folder_list.topLevelItem(index)
            folders.append(str(item.data(0, Qt.ItemDataRole.UserRole)))
        self.settings["folders"] = folders
        self._save_settings()

    def _update_folder_count(self) -> None:
        self.file_heading.setText(
            f"{tr('target_files', self.language)} — {self.files_model.rowCount():,} {tr('file_count_suffix', self.language)}"
        )

    def start_scan(self) -> None:
        if self.scanning or self.queueing_candidates or self.analyzing_audio:
            return
        roots = self._selected_folders()
        if not roots:
            QMessageBox.information(
                self, tr("need_folder_title", self.language),
                tr("need_folder_message", self.language)
            )
            return

        # The file list lives on the Folders tab. Always reveal it when a
        # scan starts, even when the previous session ended on Results/Analysis.
        self.tabs.setCurrentWidget(self.folder_tab)
        self.files_model.clear()
        self._scanned_file_ids.clear()
        self.scanning = True
        self.paused = False
        self.action_start.setEnabled(False)
        self.action_pause.setEnabled(True)
        self.action_pause.setText(tr("pause", self.language))
        self.action_stop.setEnabled(True)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self.status_label.setText(tr("scan_started", self.language, count=len(roots)))
        self.analysis_log.appendPlainText(tr("scan_started", self.language, count=len(roots)))

        self.worker = ScanWorker(
            roots,
            include_subfolders=bool(self.settings["scan"]["include_subfolders"]),
            include_symlinks=bool(self.settings["scan"]["include_symlinks"]),
            language=self.language,
            parent=self,
        )
        self.worker.files_batch.connect(self._on_files_batch)
        self.worker.progress.connect(self._on_scan_progress)
        self.worker.scan_error.connect(self._on_scan_error)
        self.worker.scan_finished.connect(self._on_scan_finished)
        self.worker.finished.connect(self._on_worker_thread_finished)
        self.worker.start()

    def _on_files_batch(self, rows: list) -> None:
        display_rows = rows
        if self.index_store is not None:
            try:
                cache_settings = self.settings.get("cache", {})
                display_rows = self.index_store.upsert_audio_files(
                    rows,
                    recompute_when_size_changes=bool(cache_settings.get("recompute_when_size_changes", True)),
                    recompute_when_mtime_changes=bool(cache_settings.get("recompute_when_mtime_changes", True)),
                )
                self._scanned_file_ids.update(
                    int(row["file_id"]) for row in display_rows if row.get("file_id") is not None
                )
            except Exception:
                logger.exception("Could not persist scanned audio file metadata")
                self.index_store = None
                self.analysis_log.appendPlainText(tr("audio_index_error", self.language))
        self.files_model.append_rows(display_rows)
        self._update_folder_count()

    def _on_scan_progress(self, current_path: str, directories: int, files: int) -> None:
        self.status_label.setText(
            tr("scan_progress", self.language, dirs=directories, files=files, path=current_path)
        )

    def _on_scan_error(self, message: str) -> None:
        self.analysis_log.appendPlainText(message)
        logger.warning(message)

    def toggle_pause(self) -> None:
        if self.scanning:
            active_worker = self.worker
        elif self.queueing_candidates:
            active_worker = self.candidate_worker
        else:
            active_worker = self.fingerprint_worker
        if active_worker is None or not active_worker.isRunning():
            return
        if self.paused:
            active_worker.resume()
            self.paused = False
            self.action_pause.setText(tr("pause", self.language))
            self.status_label.setText(tr("scan_resumed", self.language))
        else:
            active_worker.pause()
            self.paused = True
            self.action_pause.setText(tr("resume", self.language))
            self.status_label.setText(tr("scan_paused", self.language))

    def stop_scan(self) -> None:
        if self.worker and self.scanning:
            self.worker.cancel()
            self.status_label.setText(tr("scan_stop_requested", self.language))
            self.action_stop.setEnabled(False)
        elif self.candidate_worker and self.candidate_worker.isRunning():
            self.candidate_worker.cancel()
            self.status_label.setText(tr("candidate_queue_stop_requested", self.language))
            self.action_pause.setEnabled(False)
            self.action_stop.setEnabled(False)
        elif self.fingerprint_worker and self.fingerprint_worker.isRunning():
            self.fingerprint_worker.cancel()
            self.status_label.setText(tr("fingerprint_stop_requested", self.language))
            self.action_pause.setEnabled(False)
            self.action_stop.setEnabled(False)

    def _on_scan_finished(self, files: int, errors: int, directories: int) -> None:
        self._last_scan_summary = (files, errors, directories)

    def _on_worker_thread_finished(self) -> None:
        self.scanning = False
        self.paused = False
        self.progress_bar.setVisible(False)
        self.action_start.setEnabled(True)
        self.action_pause.setEnabled(False)
        self.action_pause.setText(tr("pause", self.language))
        self.action_stop.setEnabled(False)
        self._update_folder_count()

        if self._last_scan_summary is not None:
            files, errors, directories = self._last_scan_summary
            message = tr(
                "scan_stopped_or_done", self.language,
                files=files, dirs=directories, errors=errors
            )
            self.status_label.setText(message)
            self.analysis_log.appendPlainText(message)
            logger.info(message)
            self._last_scan_summary = None

        worker = self.worker
        self.worker = None
        if worker is not None:
            worker.deleteLater()
        self._start_candidate_queue()

    def _start_candidate_queue(self) -> None:
        if self.index_store is None or not self._scanned_file_ids:
            return
        self.queueing_candidates = True
        self._candidate_queue_result = None
        self.action_start.setEnabled(False)
        self.paused = False
        self.action_pause.setEnabled(True)
        self.action_pause.setText(tr("pause", self.language))
        self.action_stop.setEnabled(True)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self.status_label.setText(tr("candidate_queue_started", self.language))
        self.analysis_log.appendPlainText(tr("candidate_queue_started", self.language))

        self.candidate_worker = CandidateQueueWorker(
            self.index_store.database_path,
            sorted(self._scanned_file_ids),
            dict(self.settings.get("duration_filter", {})),
            parent=self,
        )
        self.candidate_worker.progress.connect(self._on_candidate_queue_progress)
        self.candidate_worker.completed.connect(self._on_candidate_queue_completed)
        self.candidate_worker.failed.connect(self._on_candidate_queue_failed)
        self.candidate_worker.finished.connect(self._on_candidate_worker_thread_finished)
        self.candidate_worker.start()

    def _on_candidate_queue_progress(self, processed: int, inserted: int) -> None:
        self.status_label.setText(
            tr("candidate_queue_progress", self.language, processed=processed, inserted=inserted)
        )

    def _on_candidate_queue_completed(self, inserted: int, considered: int, cancelled: bool) -> None:
        self._candidate_queue_result = (inserted, considered, cancelled)

    def _on_candidate_queue_failed(self, message: str) -> None:
        logger.exception("Candidate queue failed: %s", message)
        self.analysis_log.appendPlainText(
            tr("candidate_queue_error", self.language, error=message)
        )

    def _on_candidate_worker_thread_finished(self) -> None:
        self.queueing_candidates = False
        self.paused = False
        self.progress_bar.setVisible(False)
        self.action_start.setEnabled(True)
        self.action_pause.setEnabled(False)
        self.action_pause.setText(tr("pause", self.language))
        self.action_stop.setEnabled(False)
        worker = self.candidate_worker
        self.candidate_worker = None
        if worker is not None:
            worker.deleteLater()

        if self._candidate_queue_result is not None:
            inserted, considered, cancelled = self._candidate_queue_result
            key = "candidate_queue_cancelled" if cancelled else "candidate_queue_finished"
            message = tr(
                key, self.language, inserted=inserted, considered=considered
            )
            self.status_label.setText(message)
            self.analysis_log.appendPlainText(message)
            logger.info(message)
        self._candidate_queue_result = None
        self._start_fingerprint_analysis()

    def _start_fingerprint_analysis(self) -> None:
        if self.index_store is None or not self._scanned_file_ids:
            return
        self.analyzing_audio = True
        self._fingerprint_analysis_summary = None
        self.action_start.setEnabled(False)
        self.paused = False
        self.action_pause.setEnabled(True)
        self.action_pause.setText(tr("pause", self.language))
        self.action_stop.setEnabled(True)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self.status_label.setText(tr("fingerprint_analysis_started", self.language))
        self.analysis_log.appendPlainText(tr("fingerprint_analysis_started", self.language))

        self.fingerprint_worker = FingerprintComparisonWorker(
            self.index_store.database_path,
            sorted(self._scanned_file_ids),
            dict(self.settings.get("duration_filter", {})),
            dict(self.settings.get("memory", {})),
            parallel_settings=dict(self.settings.get("parallel", {})),
            compute_settings=dict(self.settings.get("compute", {})),
            comparison_settings=dict(self.settings.get("comparison_filter", {})),
            parent=self,
        )
        self.fingerprint_worker.progress.connect(self._on_fingerprint_progress)
        self.fingerprint_worker.completed.connect(self._on_fingerprint_completed)
        self.fingerprint_worker.failed.connect(self._on_fingerprint_failed)
        self.fingerprint_worker.finished.connect(self._on_fingerprint_worker_thread_finished)
        self.fingerprint_worker.start()



    def _on_result_current_changed(self, current: QModelIndex, _previous: QModelIndex) -> None:
        row_number = current.row()
        record = self.results_model.record_at(row_number)
        if record is None:
            self._selected_comparison_id = None
            self._pending_fingerprint_preview = None
            if self.fingerprint_preview_worker is not None:
                self.fingerprint_preview_worker.cancel()
            self.fingerprint_plot.set_message(
                tr("fingerprint_plot_select_hint", self.language)
            )
            self.playback_selection_label.setText(
                tr("playback_select_result", self.language)
            )
            self.playback_selection_label.setToolTip("")
            self.play_a_button.setEnabled(False)
            self.play_b_button.setEnabled(False)
            self.review_status_label.setText(tr("review_select_result", self.language))
            for button in (
                self.review_same_button, self.review_different_button,
                self.review_hold_button, self.review_reset_button,
            ):
                button.setEnabled(False)
            return

        name_a = str(record.get("name_low") or Path(str(record.get("path_low") or "")).name)
        name_b = str(record.get("name_high") or Path(str(record.get("path_high") or "")).name)
        self.playback_selection_label.setText(
            tr("playback_selected_pair", self.language, a=name_a, b=name_b)
        )
        self.playback_selection_label.setToolTip(
            f"A: {record.get('path_low', '')}\nB: {record.get('path_high', '')}"
        )
        self.play_a_button.setEnabled(bool(record.get("path_low")))
        self.play_b_button.setEnabled(bool(record.get("path_high")))
        review_status = str(record.get("review_status", "unreviewed"))
        self.review_status_label.setText(
            tr(
                "review_current_status",
                self.language,
                status=tr("review_" + review_status, self.language),
                reviewed_at=record.get("reviewed_at") or tr("review_never", self.language),
            )
        )
        for button in (
            self.review_same_button, self.review_different_button,
            self.review_hold_button, self.review_reset_button,
        ):
            button.setEnabled(True)
        self._selected_comparison_id = int(record.get("comparison_id", -1))
        self._pending_fingerprint_preview = dict(record)
        self.fingerprint_plot.set_message(
            tr("fingerprint_plot_loading", self.language)
        )
        self._start_pending_fingerprint_preview()

    def _start_pending_fingerprint_preview(self) -> None:
        if self.fingerprint_preview_worker is not None:
            if self.fingerprint_preview_worker.isRunning():
                self.fingerprint_preview_worker.cancel()
                return
            self.fingerprint_preview_worker.deleteLater()
            self.fingerprint_preview_worker = None
        if self._pending_fingerprint_preview is None or self.index_store is None:
            return
        record = self._pending_fingerprint_preview
        self._pending_fingerprint_preview = None
        worker = FingerprintPreviewWorker(
            self.index_store.database_path,
            record,
            parent=self,
        )
        self.fingerprint_preview_worker = worker
        worker.completed.connect(self._on_fingerprint_preview_completed)
        worker.failed.connect(self._on_fingerprint_preview_failed)
        worker.finished.connect(self._on_fingerprint_preview_worker_finished)
        worker.start()



    def _export_reviewed_labels(self) -> None:
        if self.index_store is None:
            return
        if self.review_export_worker is not None and self.review_export_worker.isRunning():
            return
        default_path = Path.home() / "reviewed_comparisons.csv"
        selected_path, _ = QFileDialog.getSaveFileName(
            self,
            tr("review_export_dialog_title", self.language),
            str(default_path),
            tr("review_export_filter", self.language),
        )
        if not selected_path:
            return
        output_path = Path(selected_path)
        if output_path.suffix.lower() != ".csv":
            output_path = output_path.with_suffix(".csv")

        worker = ReviewExportWorker(
            self.index_store.database_path,
            output_path,
            parent=self,
        )
        self.review_export_worker = worker
        self.review_export_button.setEnabled(False)
        worker.exported.connect(self._on_review_exported)
        worker.failed.connect(self._on_review_export_failed)
        worker.finished.connect(self._on_review_export_worker_finished)
        worker.start()
        self.statusBar().showMessage(tr("review_export_started", self.language), 5000)

    def _on_review_exported(self, output_path: str, count: int) -> None:
        key = "review_export_finished" if count else "review_export_empty"
        message = tr(key, self.language, count=count, path=output_path)
        self.statusBar().showMessage(message, 10000)
        self.analysis_log.appendPlainText(message)

    def _on_review_export_failed(self, message: str) -> None:
        logger.error("Review label CSV export failed: %s", message)
        translated = tr("review_export_error", self.language, error=message)
        self.statusBar().showMessage(translated, 10000)
        self.analysis_log.appendPlainText(translated)

    def _on_review_export_worker_finished(self) -> None:
        worker = self.review_export_worker
        self.review_export_worker = None
        if worker is not None:
            worker.deleteLater()
        self.review_export_button.setEnabled(self.index_store is not None)

    def _update_marked_actions(self, *_args) -> None:
        if not hasattr(self, "results_model") or not hasattr(self, "results_marked_label"):
            return
        count = self.results_model.marked_count()
        self.results_marked_label.setText(
            tr("results_marked_count", self.language, count=count)
        )
        enabled = count > 0 and self.index_store is not None
        self.remove_marked_button.setEnabled(enabled)
        busy = self.scanning or self.queueing_candidates or self.analyzing_audio
        self.delete_marked_files_button.setEnabled(enabled and not busy)

    def _update_results_count_display(self, *_args) -> None:
        count = self.results_model.rowCount()
        self.results_message.setText(
            tr("fingerprint_results_note", self.language, count=count)
            if count else tr("results_not_ready", self.language)
        )
        self.tabs.setTabText(
            1,
            tr("tab_results_count", self.language, count=count)
            if count else tr("tab_results", self.language),
        )

    def _toggle_selected_result_marks(self) -> None:
        rows = [item.row() for item in self.results_view.selectionModel().selectedRows()]
        if not rows and self.results_view.currentIndex().isValid():
            rows = [self.results_view.currentIndex().row()]
        self.results_model.toggle_rows(rows)

    def _show_results_context_menu(self, position) -> None:
        index = self.results_view.indexAt(position)
        if index.isValid():
            selected = {item.row() for item in self.results_view.selectionModel().selectedRows()}
            if index.row() not in selected:
                self.results_view.selectRow(index.row())
        selected_rows = [item.row() for item in self.results_view.selectionModel().selectedRows()]
        selected_records = [self.results_model.record_at(row) for row in selected_rows]
        all_marked = bool(selected_records) and all(
            item and item.get("_marked", False) for item in selected_records
        )
        menu = QMenu(self)
        toggle = menu.addAction(
            tr("results_unmark_selected", self.language)
            if all_marked else tr("results_mark_toggle", self.language)
        )
        toggle.triggered.connect(self._toggle_selected_result_marks)
        unmark = menu.addAction(tr("results_unmark_all", self.language))
        unmark.triggered.connect(self.results_model.unmark_all)
        invert = menu.addAction(tr("results_invert_marks", self.language))
        invert.triggered.connect(self.results_model.invert_marks)
        menu.addSeparator()
        marked_count = self.results_model.marked_count()
        remove = menu.addAction(tr("results_remove_marked", self.language))
        remove.setEnabled(marked_count > 0 and self.index_store is not None)
        remove.triggered.connect(self._remove_marked_results)
        delete = menu.addAction(tr("results_delete_marked_files", self.language))
        busy = self.scanning or self.queueing_candidates or self.analyzing_audio
        delete.setEnabled(marked_count > 0 and self.index_store is not None and not busy)
        delete.triggered.connect(self._delete_marked_audio_files)
        menu.exec(self.results_view.viewport().mapToGlobal(position))

    def _remove_marked_results(self) -> None:
        if self.index_store is None:
            return
        ids = self.results_model.marked_comparison_ids()
        if not ids:
            self.statusBar().showMessage(tr("results_no_marked", self.language), 4000)
            return
        try:
            self.index_store.delete_comparison_jobs(ids)
            removed = self.results_model.remove_comparison_ids(ids)
        except Exception as exc:
            logger.exception("Could not remove marked comparison results")
            self.statusBar().showMessage(
                tr("results_remove_error", self.language, error=exc), 10000
            )
            return
        self._selected_comparison_id = None
        self._pending_fingerprint_preview = None
        self.statusBar().showMessage(
            tr("results_remove_done", self.language, count=removed), 6000
        )

    def _delete_marked_audio_files(self) -> None:
        if self.index_store is None:
            return
        if self.scanning or self.queueing_candidates or self.analyzing_audio:
            self.statusBar().showMessage(tr("delete_files_busy", self.language), 7000)
            return
        rows = self.results_model.marked_rows()
        if not rows:
            self.statusBar().showMessage(tr("results_no_marked", self.language), 4000)
            return
        paths = sorted({
            str(row.get(key) or "")
            for row in rows
            for key in ("path_low", "path_high")
            if row.get(key)
        })
        if not paths:
            return
        answer = QMessageBox.question(
            self,
            tr("delete_files_confirm_title", self.language),
            tr("delete_files_confirm", self.language, count=len(paths)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            from send2trash import send2trash
        except ImportError as exc:
            self.statusBar().showMessage(
                tr("delete_files_error", self.language, error=exc), 10000
            )
            return

        moved: list[str] = []
        failed: list[tuple[str, str]] = []
        for raw_path in paths:
            try:
                candidate = Path(raw_path)
                if candidate.exists():
                    send2trash(str(candidate))
                moved.append(raw_path)
            except Exception as exc:
                failed.append((raw_path, str(exc)))
                logger.exception("Could not move file to Recycle Bin: %s", raw_path)

        if moved:
            try:
                removed_ids = self.index_store.delete_audio_files_by_paths(moved)
            except Exception as exc:
                logger.exception("Could not clear deleted audio files from the index")
                self.statusBar().showMessage(
                    tr("delete_files_error", self.language, error=exc), 10000
                )
                return
            self._scanned_file_ids.difference_update(removed_ids)
            self.results_model.remove_for_paths(moved)
            self.files_model.remove_paths(moved)
            self._update_folder_count()

        self._selected_comparison_id = None
        self._pending_fingerprint_preview = None
        self.statusBar().showMessage(
            tr("delete_files_done", self.language, deleted=len(moved), failed=len(failed)),
            10000,
        )
        if failed:
            self.analysis_log.appendPlainText(
                "\n".join(f"{path}: {error}" for path, error in failed)
            )

    def _set_selected_review_status(self, status: str) -> None:
        row_index = self.results_view.currentIndex().row()
        record = self.results_model.record_at(row_index)
        if record is None or self.index_store is None:
            return

        comparison_id = int(record.get("comparison_id", -1))
        try:
            updated = self.index_store.set_comparison_review_status(
                comparison_id,
                status,
            )
        except Exception as exc:
            logger.exception("Could not save comparison review status")
            self.statusBar().showMessage(
                tr("review_save_error", self.language, error=exc),
                8000,
            )
            return
        if not updated:
            self.statusBar().showMessage(tr("review_result_missing", self.language), 5000)
            return

        reviewed_at = None if status == "unreviewed" else tr("review_saved_now", self.language)
        self.results_model.update_review_status(comparison_id, status, reviewed_at)
        record["review_status"] = status
        record["reviewed_at"] = reviewed_at
        self.review_status_label.setText(
            tr(
                "review_current_status",
                self.language,
                status=tr("review_" + status, self.language),
                reviewed_at=reviewed_at or tr("review_never", self.language),
            )
        )
        self.statusBar().showMessage(
            tr("review_saved", self.language, status=tr("review_" + status, self.language)),
            4000,
        )

    def _on_fingerprint_preview_completed(self, result: dict) -> None:
        if int(result.get("comparison_id", -1)) != self._selected_comparison_id:
            return
        fingerprint_a = result["fingerprint_a"]
        fingerprint_b = result["fingerprint_b"]
        self.fingerprint_plot.set_fingerprints(
            fingerprint_a.landmarks,
            fingerprint_a.frame_count,
            fingerprint_b.landmarks,
            fingerprint_b.frame_count,
            sample_rate=fingerprint_a.sample_rate,
            hop_size=fingerprint_a.hop_size,
            alignment_offset_seconds=float(result.get("alignment_offset_seconds", 0.0)),
            label_a=str(result.get("name_a", "A")),
            label_b=str(result.get("name_b", "B")),
        )

    def _on_fingerprint_preview_failed(self, comparison_id: int, message: str) -> None:
        if comparison_id == self._selected_comparison_id:
            self.fingerprint_plot.set_message(
                tr("fingerprint_plot_error", self.language, error=message)
            )

    def _on_fingerprint_preview_worker_finished(self) -> None:
        worker = self.fingerprint_preview_worker
        self.fingerprint_preview_worker = None
        if worker is not None:
            worker.deleteLater()
        if self._pending_fingerprint_preview is not None:
            self._start_pending_fingerprint_preview()

    def _ensure_audio_player(self) -> bool:
        if self.media_player is not None:
            return True
        try:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer

            self.audio_output = QAudioOutput(self)
            self.audio_output.setVolume(0.85)
            self.media_player = QMediaPlayer(self)
            self.media_player.setAudioOutput(self.audio_output)
            self.media_player.positionChanged.connect(self._on_playback_position_changed)
            self.media_player.durationChanged.connect(self._on_playback_duration_changed)
            self.media_player.playbackStateChanged.connect(
                lambda _state: self._update_playback_pause_button_text()
            )
            self.media_player.errorOccurred.connect(self._on_playback_error)
            return True
        except Exception as exc:
            logger.exception("Could not initialize Qt Multimedia playback")
            self.statusBar().showMessage(
                tr("playback_error", self.language, error=exc),
                10000,
            )
            return False

    def _play_result_side(self, side: str) -> None:
        index = self.results_view.currentIndex()
        record = self.results_model.record_at(index.row())
        if record is None:
            return
        path_key = "path_low" if side == "A" else "path_high"
        name_key = "name_low" if side == "A" else "name_high"
        raw_path = str(record.get(path_key) or "")
        if not raw_path:
            return
        audio_path = Path(raw_path)
        if not audio_path.is_file():
            self.statusBar().showMessage(
                tr("playback_file_missing", self.language, path=raw_path),
                7000,
            )
            return
        if not self._ensure_audio_player():
            return

        source = QUrl.fromLocalFile(str(audio_path.resolve()))
        if self.media_player.source() != source:
            self.media_player.stop()
            self.media_player.setSource(source)
        self._current_playback_side = side
        name = str(record.get(name_key) or audio_path.name)
        self.playback_selection_label.setText(
            tr("playback_now_playing", self.language, side=side, name=name)
        )
        self.media_player.play()
        self.play_pause_button.setEnabled(True)
        self.play_stop_button.setEnabled(True)

    def _toggle_audio_playback(self) -> None:
        if self.media_player is None:
            return
        from PySide6.QtMultimedia import QMediaPlayer

        state = self.media_player.playbackState()
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.media_player.pause()
        elif state in (
            QMediaPlayer.PlaybackState.PausedState,
            QMediaPlayer.PlaybackState.StoppedState,
        ):
            self.media_player.play()
        self._update_playback_pause_button_text()

    def _stop_audio_playback(self) -> None:
        if self.media_player is None:
            return
        self.media_player.stop()
        self._current_playback_side = None
        self.playback_position_slider.setValue(0)
        self._update_playback_time_label(0, self.media_player.duration())
        self._update_playback_pause_button_text()
        self.play_pause_button.setEnabled(False)
        self.play_stop_button.setEnabled(False)

    def _on_playback_error(self, _error, message: str) -> None:
        if message:
            self.statusBar().showMessage(
                tr("playback_error", self.language, error=message),
                10000,
            )
            self.analysis_log.appendPlainText(
                tr("playback_error", self.language, error=message)
            )

    def _on_playback_position_changed(self, position: int) -> None:
        if not self._playback_is_seeking:
            self.playback_position_slider.setValue(int(position))
        duration = self.media_player.duration() if self.media_player is not None else 0
        self._update_playback_time_label(position, duration)

    def _on_playback_duration_changed(self, duration: int) -> None:
        self.playback_position_slider.setRange(0, max(0, int(duration)))
        self.playback_position_slider.setEnabled(duration > 0)
        position = self.media_player.position() if self.media_player is not None else 0
        self._update_playback_time_label(position, duration)

    def _on_playback_slider_pressed(self) -> None:
        self._playback_is_seeking = True

    def _on_playback_slider_released(self) -> None:
        self._playback_is_seeking = False
        if self.media_player is not None and self.media_player.isSeekable():
            self.media_player.setPosition(self.playback_position_slider.value())

    def _update_playback_time_label(self, position: int, duration: int) -> None:
        self.playback_time_label.setText(
            f"{self._format_playback_time(position)} / {self._format_playback_time(duration)}"
        )

    @staticmethod
    def _format_playback_time(milliseconds: int) -> str:
        total_seconds = max(0, int(milliseconds)) // 1000
        hours, remainder = divmod(total_seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours:
            return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
        return f"{minutes:02d}:{seconds:02d}"

    def _update_playback_pause_button_text(self) -> None:
        if self.media_player is None:
            self.play_pause_button.setText(tr("play_pause", self.language))
            self.play_pause_button.setEnabled(False)
            return
        try:
            from PySide6.QtMultimedia import QMediaPlayer
            state = self.media_player.playbackState()
            is_paused = state == QMediaPlayer.PlaybackState.PausedState
            can_pause = state != QMediaPlayer.PlaybackState.StoppedState
        except Exception:
            is_paused = False
            can_pause = False
        self.play_pause_button.setText(
            tr("play_resume", self.language) if is_paused
            else tr("play_pause", self.language)
        )
        self.play_pause_button.setEnabled(can_pause)

    def _on_fingerprint_progress(self, stage: str, processed: int, total: int) -> None:
        if stage == "workers":
            self.status_label.setText(
                tr(
                    "fingerprint_workers_active",
                    self.language,
                    workers=processed,
                    maximum=total,
                )
            )
            return
        if stage == "comparison_workers":
            self.status_label.setText(
                tr("comparison_workers_active", self.language, workers=processed)
            )
            return
        key = "fingerprint_progress" if stage == "fingerprint" else "comparison_progress"
        self.status_label.setText(
            tr(key, self.language, processed=processed, total=total)
        )

    def _refresh_visible_comparison_results(self) -> list[dict]:
        if self.index_store is None:
            return []
        return self.index_store.list_comparison_results(
            limit=2000,
            fingerprint_version=FINGERPRINT_VERSION,
            min_similarity_percent=float(
                self.settings.get("comparison_filter", {}).get(
                    "min_similarity_percent", 0.0
                )
            ),
        )

    def _on_fingerprint_completed(self, summary: dict, rows: list) -> None:
        self._fingerprint_analysis_summary = dict(summary)
        try:
            # Query again using the current setting. This also handles a user
            # changing the threshold while the background comparison was active.
            rows = self._refresh_visible_comparison_results()
        except Exception:
            logger.exception("Could not refresh comparison results using the current score filter")
        self.results_model.set_rows(rows)
        self.results_message.setText(
            tr("fingerprint_results_note", self.language, count=len(rows))
        )
        self.tabs.setTabText(1, tr("tab_results_count", self.language, count=len(rows)))

    def _on_fingerprint_failed(self, message: str) -> None:
        logger.error("Fingerprint analysis failed: %s", message)
        self.analysis_log.appendPlainText(
            tr("fingerprint_analysis_error", self.language, error=message)
        )

    def _on_fingerprint_worker_thread_finished(self) -> None:
        self.analyzing_audio = False
        self.paused = False
        self.progress_bar.setVisible(False)
        self.action_start.setEnabled(True)
        self.action_pause.setEnabled(False)
        self.action_pause.setText(tr("pause", self.language))
        self.action_stop.setEnabled(False)
        worker = self.fingerprint_worker
        self.fingerprint_worker = None
        if worker is not None:
            worker.deleteLater()

        if self._fingerprint_analysis_summary is not None:
            summary = self._fingerprint_analysis_summary
            key = "fingerprint_analysis_cancelled" if summary.get("cancelled") else "fingerprint_analysis_finished"
            message = tr(
                key,
                self.language,
                fingerprinted=summary.get("files_fingerprinted", 0),
                reused=summary.get("files_reused", 0),
                compared=summary.get("pairs_compared", 0),
                errors=summary.get("file_errors", 0) + summary.get("pair_errors", 0),
            )
            self.status_label.setText(message)
            self.analysis_log.appendPlainText(message)
            logger.info(message)
        self._fingerprint_analysis_summary = None

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self.language, self)
        if dialog.exec() == dialog.DialogCode.Accepted:
            old_language = self.language
            self.settings = dialog.values
            self.language = resolve_language(self.settings["ui"].get("language", "auto"))
            if self.worker is not None:
                self.worker.language = self.language
            self._save_settings()
            self._retranslate_ui()
            # A score threshold change only changes the visible Results list.
            # Reload cached rows immediately when no analysis worker is active.
            if not (self.scanning or self.queueing_candidates or self.analyzing_audio):
                self._refresh_visible_comparison_results()
            if old_language != self.language:
                self.statusBar().showMessage(tr("settings_saved", self.language), 4000)
            else:
                self.statusBar().showMessage(tr("settings_saved", self.language), 4000)

    def _create_about_dialog(self) -> QDialog:
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("about", self.language))
        dialog.setMinimumWidth(440)
        layout = QVBoxLayout(dialog)

        content = QTextBrowser(dialog)
        content.setObjectName("aboutContent")
        content.setOpenExternalLinks(True)
        content.setHtml(tr("about_message", self.language))
        content.setMinimumHeight(120)
        content.setMaximumHeight(160)
        layout.addWidget(content)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok, parent=dialog)
        buttons.setObjectName("aboutButtons")
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText(tr("ok", self.language))
        buttons.accepted.connect(dialog.accept)
        layout.addWidget(buttons)
        return dialog

    def show_about(self) -> None:
        self._create_about_dialog().exec()

    def _save_settings(self) -> None:
        try:
            save_settings(self.settings, self.settings_path)
        except OSError as exc:
            logger.exception("Could not save settings")
            QMessageBox.warning(
                self, tr("settings_save_error", self.language),
                tr("settings_save_error_message", self.language, error=exc)
            )

    def _restore_ui_state(self) -> None:
        self.tabs.setCurrentIndex(int(self.settings["ui"].get("last_tab", 0)))

    def _save_ui_state(self, index: int | None = None) -> None:
        if index is not None:
            self.settings["ui"]["last_tab"] = int(index)
        self._save_settings()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "files_view"):
            QTimer.singleShot(0, self._balance_file_columns)

    def closeEvent(self, event) -> None:
        if self.review_export_worker and self.review_export_worker.isRunning():
            if not self.review_export_worker.wait(5000):
                QMessageBox.warning(
                    self, tr("scanner_shutdown_title", self.language),
                    tr("scanner_shutdown_message", self.language),
                )
                event.ignore()
                return
        if self.fingerprint_preview_worker and self.fingerprint_preview_worker.isRunning():
            self.fingerprint_preview_worker.cancel()
            if not self.fingerprint_preview_worker.wait(5000):
                QMessageBox.warning(
                    self, tr("scanner_shutdown_title", self.language),
                    tr("scanner_shutdown_message", self.language),
                )
                event.ignore()
                return
        if self.fingerprint_worker and self.fingerprint_worker.isRunning():
            self.fingerprint_worker.cancel()
            if not self.fingerprint_worker.wait(5000):
                QMessageBox.warning(
                    self, tr("scanner_shutdown_title", self.language),
                    tr("scanner_shutdown_message", self.language),
                )
                event.ignore()
                return
        if self.candidate_worker and self.candidate_worker.isRunning():
            self.candidate_worker.cancel()
            if not self.candidate_worker.wait(5000):
                QMessageBox.warning(
                    self, tr("scanner_shutdown_title", self.language),
                    tr("scanner_shutdown_message", self.language),
                )
                event.ignore()
                return
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            if not self.worker.wait(5000):
                QMessageBox.warning(
                    self, tr("scan_stop_requested", self.language),
                    "The scanner is still shutting down. Wait for it to stop, then close the window."
                )
                event.ignore()
                return
        self.settings["ui"]["window_width"] = self.width()
        self.settings["ui"]["window_height"] = self.height()
        self._persist_folders()
        self._save_settings()
        super().closeEvent(event)

