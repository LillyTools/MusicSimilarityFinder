"""Main desktop window and folder/search workflow."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from PySide6.QtCore import Qt, QDir, QModelIndex
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QFileSystemModel, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QProgressBar, QPushButton, QSplitter,
    QStatusBar, QTabWidget, QTableView, QTreeView, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QHeaderView, QPlainTextEdit,
)

from .models import AudioFilesModel
from .scanner import ScanWorker
from .settings import save_settings
from .settings_dialog import SettingsDialog

logger = logging.getLogger(__name__)


class MainWindow(QMainWindow):
    def __init__(self, settings: dict, settings_path: Path) -> None:
        super().__init__()
        self.settings = settings
        self.settings_path = settings_path
        self.worker: ScanWorker | None = None
        self.scanning = False
        self.paused = False
        self._scan_errors = 0
        self._last_scan_summary: tuple[int, int, int] | None = None

        self.setWindowTitle("Music Similarity Finder")
        self.resize(
            int(settings["ui"].get("window_width", 1280)),
            int(settings["ui"].get("window_height", 820)),
        )

        self._build_actions()
        self._build_ui()
        self._load_folder_roots()
        self._restore_ui_state()

        warning = settings.get("_load_warning")
        if warning:
            self.statusBar().showMessage(str(warning), 10000)

    def _build_actions(self) -> None:
        self.action_add_folder = QAction("폴더 추가", self)
        self.action_add_folder.triggered.connect(self.add_folder_dialog)

        self.action_start = QAction("검사 시작", self)
        self.action_start.triggered.connect(self.start_scan)

        self.action_pause = QAction("일시정지", self)
        self.action_pause.setEnabled(False)
        self.action_pause.triggered.connect(self.toggle_pause)

        self.action_stop = QAction("중지", self)
        self.action_stop.setEnabled(False)
        self.action_stop.triggered.connect(self.stop_scan)

        self.action_settings = QAction("설정", self)
        self.action_settings.triggered.connect(self.open_settings)

        self.action_exit = QAction("종료", self)
        self.action_exit.triggered.connect(self.close)

    def _build_ui(self) -> None:
        file_menu = self.menuBar().addMenu("파일")
        file_menu.addAction(self.action_add_folder)
        file_menu.addSeparator()
        file_menu.addAction(self.action_exit)

        scan_menu = self.menuBar().addMenu("검색")
        scan_menu.addAction(self.action_start)
        scan_menu.addAction(self.action_pause)
        scan_menu.addAction(self.action_stop)

        tools_menu = self.menuBar().addMenu("도구")
        tools_menu.addAction(self.action_settings)

        toolbar = self.addToolBar("작업")
        toolbar.setMovable(False)
        toolbar.addAction(self.action_add_folder)
        toolbar.addSeparator()
        toolbar.addAction(self.action_start)
        toolbar.addAction(self.action_pause)
        toolbar.addAction(self.action_stop)
        toolbar.addSeparator()
        toolbar.addAction(self.action_settings)

        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)

        self.folder_tab = self._create_folder_tab()
        self.results_tab = self._create_results_tab()
        self.analysis_tab = self._create_analysis_tab()
        self.tabs.addTab(self.folder_tab, "Folders")
        self.tabs.addTab(self.results_tab, "Results: Audio")
        self.tabs.addTab(self.analysis_tab, "Analysis")
        self.tabs.currentChanged.connect(self._save_ui_state)

        status = QStatusBar()
        self.setStatusBar(status)
        self.status_label = QLabel("준비")
        self.progress_bar = QProgressBar()
        self.progress_bar.setFixedWidth(190)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        status.addWidget(self.status_label, 1)
        status.addPermanentWidget(self.progress_bar)

    def _create_folder_tab(self) -> QWidget:
        page = QWidget()
        page_layout = QVBoxLayout(page)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)

        left_layout.addWidget(QLabel("폴더 탐색"))
        self.folder_model = QFileSystemModel(self)
        self.folder_model.setFilter(
            QDir.Filter.AllDirs | QDir.Filter.NoDotAndDotDot | QDir.Filter.Drives
        )
        self.folder_model.setRootPath("")
        self.folder_tree_view = QTreeView()
        self.folder_tree_view.setModel(self.folder_model)
        self.folder_tree_view.setRootIndex(QModelIndex())
        self.folder_tree_view.setHeaderHidden(True)
        self.folder_tree_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        for column in range(1, 4):
            self.folder_tree_view.hideColumn(column)
        self.folder_tree_view.doubleClicked.connect(self._add_tree_selection)
        left_layout.addWidget(self.folder_tree_view, 3)

        folder_buttons = QHBoxLayout()
        self.add_selected_button = QPushButton("선택 폴더 추가")
        self.add_selected_button.clicked.connect(self._add_tree_selection)
        self.add_manual_button = QPushButton("찾아보기")
        self.add_manual_button.clicked.connect(self.add_folder_dialog)
        self.remove_folder_button = QPushButton("목록에서 제거")
        self.remove_folder_button.clicked.connect(self.remove_selected_folders)
        folder_buttons.addWidget(self.add_selected_button)
        folder_buttons.addWidget(self.add_manual_button)
        folder_buttons.addWidget(self.remove_folder_button)
        left_layout.addLayout(folder_buttons)

        left_layout.addWidget(QLabel("검색 대상 폴더"))
        self.folder_list = QTreeWidget()
        self.folder_list.setHeaderLabels(["검색 경로"])
        self.folder_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.folder_list.itemChanged.connect(self._folder_item_changed)
        left_layout.addWidget(self.folder_list, 2)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self.file_heading = QLabel("검색 대상에서 발견한 오디오 파일")
        right_layout.addWidget(self.file_heading)

        self.files_model = AudioFilesModel(self)
        self.files_view = QTableView()
        self.files_view.setModel(self.files_model)
        self.files_view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.files_view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.files_view.setAlternatingRowColors(True)
        self.files_view.setSortingEnabled(False)
        self.files_view.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.files_view.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.files_view.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.files_view.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        right_layout.addWidget(self.files_view)

        splitter.addWidget(left)
        splitter.addWidget(right)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        page_layout.addWidget(splitter)
        return page

    def _create_results_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        title = QLabel("오디오 유사본 그룹")
        title.setStyleSheet("font-size: 16px; font-weight: 600;")
        layout.addWidget(title)
        self.results_message = QLabel(
            "아직 오디오 지문 분석 엔진이 연결되지 않았습니다.\n"
            "현재 구현은 검색 폴더 관리와 오디오 파일 인덱싱 단계입니다."
        )
        self.results_message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.results_message.setWordWrap(True)
        layout.addWidget(self.results_message, 1)
        return page

    def _create_analysis_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("작업 및 분석 상태"))
        self.analysis_log = QPlainTextEdit()
        self.analysis_log.setReadOnly(True)
        self.analysis_log.setPlaceholderText("검색 작업 상태와 오류가 여기에 표시됩니다.")
        layout.addWidget(self.analysis_log)
        return page

    def _load_folder_roots(self) -> None:
        for folder in self.settings.get("folders", []):
            self._append_folder_item(str(folder), save=False)
        self._update_folder_count()

    def _append_folder_item(self, path: str, save: bool = True) -> None:
        absolute = os.path.abspath(os.path.expanduser(path))
        normalized = os.path.normcase(os.path.normpath(absolute))
        for index in range(self.folder_list.topLevelItemCount()):
            item = self.folder_list.topLevelItem(index)
            existing = os.path.normcase(os.path.normpath(item.data(0, Qt.ItemDataRole.UserRole)))
            if existing == normalized:
                return

        item = QTreeWidgetItem([absolute])
        item.setData(0, Qt.ItemDataRole.UserRole, absolute)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Checked)
        if not os.path.isdir(absolute):
            item.setForeground(0, Qt.GlobalColor.gray)
            item.setToolTip(0, "폴더에 접근할 수 없습니다. 연결 후 다시 사용할 수 있습니다.")
        self.folder_list.addTopLevelItem(item)
        self._update_folder_count()
        if save:
            self._persist_folders()

    def _add_tree_selection(self, *_args) -> None:
        index = self.folder_tree_view.currentIndex()
        if not index.isValid():
            return
        path = self.folder_model.filePath(index)
        if os.path.isdir(path):
            self._append_folder_item(path)

    def add_folder_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "검색 폴더 선택")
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
            f"검색 대상에서 발견한 오디오 파일 — {self.files_model.rowCount():,}개"
        )

    def start_scan(self) -> None:
        if self.scanning:
            return
        roots = self._selected_folders()
        if not roots:
            QMessageBox.information(self, "검색 폴더 필요", "먼저 검색 대상 폴더를 하나 이상 추가하고 체크하세요.")
            return

        self.files_model.clear()
        self._scan_errors = 0
        self.scanning = True
        self.paused = False
        self.action_start.setEnabled(False)
        self.action_pause.setEnabled(True)
        self.action_pause.setText("일시정지")
        self.action_stop.setEnabled(True)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self.status_label.setText("폴더 검색 시작...")
        self.analysis_log.appendPlainText(f"검색 시작: {len(roots)}개 폴더")

        self.worker = ScanWorker(
            roots,
            include_subfolders=bool(self.settings["scan"]["include_subfolders"]),
            include_symlinks=bool(self.settings["scan"]["include_symlinks"]),
            parent=self,
        )
        self.worker.files_batch.connect(self._on_files_batch)
        self.worker.progress.connect(self._on_scan_progress)
        self.worker.scan_error.connect(self._on_scan_error)
        self.worker.scan_finished.connect(self._on_scan_finished)
        self.worker.finished.connect(self._on_worker_thread_finished)
        self.worker.start()

    def _on_files_batch(self, rows: list) -> None:
        self.files_model.append_rows(rows)
        self._update_folder_count()

    def _on_scan_progress(self, current_path: str, directories: int, files: int) -> None:
        self.status_label.setText(
            f"검색 중: 폴더 {directories:,}개 · 오디오 파일 {files:,}개 · {current_path}"
        )

    def _on_scan_error(self, message: str) -> None:
        self._scan_errors += 1
        self.analysis_log.appendPlainText(message)
        logger.warning(message)

    def toggle_pause(self) -> None:
        if not self.worker or not self.scanning:
            return
        if self.paused:
            self.worker.resume()
            self.paused = False
            self.action_pause.setText("일시정지")
            self.status_label.setText("검색 재개")
        else:
            self.worker.pause()
            self.paused = True
            self.action_pause.setText("재개")
            self.status_label.setText("검색 일시정지")

    def stop_scan(self) -> None:
        if self.worker and self.scanning:
            self.worker.cancel()
            self.status_label.setText("검색 중지 요청...")
            self.action_stop.setEnabled(False)

    def _on_scan_finished(self, files: int, errors: int, directories: int) -> None:
        # Keep the QThread object alive until its inherited finished signal arrives.
        self._last_scan_summary = (files, errors, directories)

    def _on_worker_thread_finished(self) -> None:
        self.scanning = False
        self.paused = False
        self.progress_bar.setVisible(False)
        self.action_start.setEnabled(True)
        self.action_pause.setEnabled(False)
        self.action_pause.setText("일시정지")
        self.action_stop.setEnabled(False)
        self._update_folder_count()

        if self._last_scan_summary is not None:
            files, errors, directories = self._last_scan_summary
            message = (
                f"검색 완료: 오디오 파일 {files:,}개 · 폴더 {directories:,}개 · 오류 {errors:,}개"
            )
            self.status_label.setText(message)
            self.analysis_log.appendPlainText(message)
            logger.info(message)
            self._last_scan_summary = None

        worker = self.worker
        self.worker = None
        if worker is not None:
            worker.deleteLater()

    def open_settings(self) -> None:
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec() == dialog.DialogCode.Accepted:
            self.settings = dialog.values
            self._save_settings()
            self.status_label.setText("설정을 저장했습니다.")

    def _save_settings(self) -> None:
        try:
            save_settings(self.settings, self.settings_path)
        except OSError as exc:
            logger.exception("Could not save settings")
            QMessageBox.warning(self, "설정 저장 오류", f"설정을 저장하지 못했습니다.\n{exc}")

    def _restore_ui_state(self) -> None:
        self.tabs.setCurrentIndex(int(self.settings["ui"].get("last_tab", 0)))

    def _save_ui_state(self, index: int | None = None) -> None:
        if index is not None:
            self.settings["ui"]["last_tab"] = int(index)
        self._save_settings()

    def closeEvent(self, event) -> None:
        if self.worker and self.worker.isRunning():
            self.worker.cancel()
            if not self.worker.wait(5000):
                QMessageBox.warning(
                    self, "검색 작업 종료 중",
                    "검색 작업이 아직 종료되지 않았습니다. 작업이 종료된 후 다시 닫아 주세요."
                )
                event.ignore()
                return
        self.settings["ui"]["window_width"] = self.width()
        self.settings["ui"]["window_height"] = self.height()
        self._persist_folders()
        self._save_settings()
        super().closeEvent(event)
