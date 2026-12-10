"""Settings dialog for currently implemented and persisted options."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QGroupBox, QLabel, QSpinBox, QTabWidget, QVBoxLayout,
    QWidget,
)


class SettingsDialog(QDialog):
    def __init__(self, settings: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("설정")
        self.setMinimumWidth(560)
        self.values = deepcopy(settings)

        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs)

        scan_page = QWidget()
        scan_layout = QVBoxLayout(scan_page)
        scan_group = QGroupBox("폴더 검색")
        scan_form = QFormLayout(scan_group)
        self.include_subfolders = QCheckBox("하위 폴더 포함")
        self.include_subfolders.setChecked(bool(settings["scan"]["include_subfolders"]))
        self.include_symlinks = QCheckBox("심볼릭 링크 포함")
        self.include_symlinks.setChecked(bool(settings["scan"]["include_symlinks"]))
        scan_form.addRow(self.include_subfolders)
        scan_form.addRow(self.include_symlinks)
        scan_layout.addWidget(scan_group)
        scan_layout.addWidget(QLabel(
            "심볼릭 링크를 포함하면 링크 대상 폴더도 검색합니다. 순환 참조와 동일 파일은 중복 등록하지 않습니다."
        ))
        scan_layout.addStretch(1)
        tabs.addTab(scan_page, "검색")

        analysis_page = QWidget()
        analysis_layout = QVBoxLayout(analysis_page)

        cache_group = QGroupBox("분석 캐시 재검사")
        cache_form = QFormLayout(cache_group)
        self.recompute_size = QCheckBox("파일 크기가 바뀌면 재계산")
        self.recompute_size.setChecked(bool(settings["cache"]["recompute_when_size_changes"]))
        self.recompute_mtime = QCheckBox("수정 시간이 바뀌면 재계산")
        self.recompute_mtime.setChecked(bool(settings["cache"]["recompute_when_mtime_changes"]))
        self.use_file_hash = QCheckBox("순수 파일 해시 사용 (기본 해제)")
        self.use_file_hash.setChecked(bool(settings["cache"]["use_file_hash"]))
        cache_form.addRow(self.recompute_size)
        cache_form.addRow(self.recompute_mtime)
        cache_form.addRow(self.use_file_hash)
        analysis_layout.addWidget(cache_group)

        duration_group = QGroupBox("재생시간 후보 필터")
        duration_form = QFormLayout(duration_group)
        self.use_percent = QCheckBox("백분율 오차 사용")
        self.use_percent.setChecked(bool(settings["duration_filter"]["use_percent"]))
        self.max_percent = QDoubleSpinBox()
        self.max_percent.setRange(0.0, 100.0)
        self.max_percent.setDecimals(2)
        self.max_percent.setSuffix(" %")
        self.max_percent.setValue(float(settings["duration_filter"]["max_percent"]))
        self.use_seconds = QCheckBox("초 단위 오차 사용")
        self.use_seconds.setChecked(bool(settings["duration_filter"]["use_seconds"]))
        self.max_seconds = QDoubleSpinBox()
        self.max_seconds.setRange(0.0, 3600.0)
        self.max_seconds.setDecimals(2)
        self.max_seconds.setSuffix(" 초")
        self.max_seconds.setValue(float(settings["duration_filter"]["max_seconds"]))
        self.combine = QComboBox()
        self.combine.addItems(["AND", "OR"])
        self.combine.setCurrentText(str(settings["duration_filter"]["combine"]).upper())
        duration_form.addRow(self.use_percent, self.max_percent)
        duration_form.addRow(self.use_seconds, self.max_seconds)
        duration_form.addRow("두 조건 결합", self.combine)
        analysis_layout.addWidget(duration_group)
        analysis_layout.addWidget(QLabel(
            "분석 엔진 구현 전 단계입니다. 이 값들은 저장되지만 현재 파일 검색 단계에서는 아직 적용되지 않습니다."
        ))
        analysis_layout.addStretch(1)
        tabs.addTab(analysis_page, "분석 및 캐시")

        performance_page = QWidget()
        performance_layout = QVBoxLayout(performance_page)
        performance_group = QGroupBox("병렬 처리")
        performance_form = QFormLayout(performance_group)
        self.parallel_enabled = QCheckBox("병렬 처리 사용")
        self.parallel_enabled.setChecked(bool(settings["parallel"]["enabled"]))
        self.cpu_workers = QSpinBox()
        self.cpu_workers.setRange(0, 128)
        self.cpu_workers.setSpecialValueText("자동")
        workers = settings["parallel"]["cpu_workers"]
        self.cpu_workers.setValue(0 if workers == "auto" else int(workers))
        self.io_workers = QSpinBox()
        self.io_workers.setRange(0, 128)
        self.io_workers.setSpecialValueText("자동")
        io_workers = settings["parallel"]["io_workers"]
        self.io_workers.setValue(0 if io_workers == "auto" else int(io_workers))
        performance_form.addRow(self.parallel_enabled)
        performance_form.addRow("CPU 작업자 수", self.cpu_workers)
        performance_form.addRow("I/O 작업자 수", self.io_workers)
        performance_layout.addWidget(performance_group)

        memory_group = QGroupBox("메모리 예산")
        memory_form = QFormLayout(memory_group)
        self.memory_mode = QComboBox()
        self.memory_mode.addItem("자동", "auto")
        self.memory_mode.addItem("직접 지정", "manual")
        self.memory_mode.setCurrentIndex(0 if settings["memory"]["mode"] == "auto" else 1)
        self.max_ram = QSpinBox()
        self.max_ram.setRange(256, 262144)
        self.max_ram.setSuffix(" MB")
        self.max_ram.setValue(int(settings["memory"]["max_ram_mb"]))
        self.block_seconds = QDoubleSpinBox()
        self.block_seconds.setRange(1.0, 120.0)
        self.block_seconds.setSuffix(" 초")
        self.block_seconds.setValue(float(settings["memory"]["audio_block_seconds"]))
        memory_form.addRow("RAM 제한 방식", self.memory_mode)
        memory_form.addRow("직접 지정 용량", self.max_ram)
        memory_form.addRow("오디오 블록 길이", self.block_seconds)
        performance_layout.addWidget(memory_group)
        performance_layout.addWidget(QLabel(
            "병렬 분석과 RAM 예산 값은 저장됩니다. 실제 오디오 분석 작업자/메모리 제어는 후속 엔진 단계에서 연결합니다."
        ))
        performance_layout.addStretch(1)
        tabs.addTab(performance_page, "성능")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def accept(self) -> None:
        self.values["scan"]["include_subfolders"] = self.include_subfolders.isChecked()
        self.values["scan"]["include_symlinks"] = self.include_symlinks.isChecked()

        self.values["cache"]["recompute_when_size_changes"] = self.recompute_size.isChecked()
        self.values["cache"]["recompute_when_mtime_changes"] = self.recompute_mtime.isChecked()
        self.values["cache"]["use_file_hash"] = self.use_file_hash.isChecked()

        self.values["duration_filter"]["use_percent"] = self.use_percent.isChecked()
        self.values["duration_filter"]["max_percent"] = self.max_percent.value()
        self.values["duration_filter"]["use_seconds"] = self.use_seconds.isChecked()
        self.values["duration_filter"]["max_seconds"] = self.max_seconds.value()
        self.values["duration_filter"]["combine"] = self.combine.currentText()

        self.values["parallel"]["enabled"] = self.parallel_enabled.isChecked()
        self.values["parallel"]["cpu_workers"] = (
            "auto" if self.cpu_workers.value() == 0 else self.cpu_workers.value()
        )
        self.values["parallel"]["io_workers"] = (
            "auto" if self.io_workers.value() == 0 else self.io_workers.value()
        )
        self.values["memory"]["mode"] = self.memory_mode.currentData()
        self.values["memory"]["max_ram_mb"] = self.max_ram.value()
        self.values["memory"]["audio_block_seconds"] = self.block_seconds.value()
        super().accept()
