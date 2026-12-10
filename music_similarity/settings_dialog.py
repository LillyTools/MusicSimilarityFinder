"""Settings dialog with detailed tooltips and automatic language selection."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFormLayout, QGroupBox, QLabel, QListWidget, QListWidgetItem, QSpinBox,
    QTabWidget, QVBoxLayout, QWidget,
)

from .i18n import tr
from .compute_backend import list_compute_devices


class SettingsDialog(QDialog):
    def __init__(self, settings: dict, language: str, parent=None) -> None:
        super().__init__(parent)
        self.language = language
        self.setWindowTitle(tr("settings_title", language))
        self.setMinimumWidth(600)
        self.values = deepcopy(settings)

        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs)

        general_page = QWidget()
        general_layout = QVBoxLayout(general_page)
        general_group = QGroupBox(tr("settings_tab_general", language))
        general_form = QFormLayout(general_group)
        self.language_combo = QComboBox()
        for label, value in (
            (tr("language_auto", language), "auto"),
            (tr("language_ko", language), "ko"),
            (tr("language_en", language), "en"),
        ):
            self.language_combo.addItem(label, value)
        current_language = str(settings["ui"].get("language", "auto"))
        index = self.language_combo.findData(current_language)
        self.language_combo.setCurrentIndex(max(0, index))
        self.language_combo.setToolTip(tr("language_tooltip", language))
        language_label = QLabel(tr("language_label", language))
        language_label.setToolTip(tr("language_tooltip", language))
        general_form.addRow(language_label, self.language_combo)
        note = QLabel(tr("language_note", language))
        note.setWordWrap(True)
        general_layout.addWidget(general_group)
        general_layout.addWidget(note)
        general_layout.addStretch(1)
        tabs.addTab(general_page, tr("settings_tab_general", language))

        scan_page = QWidget()
        scan_layout = QVBoxLayout(scan_page)
        scan_group = QGroupBox(tr("scan_group", language))
        scan_group.setToolTip(tr("scan_note", language))
        scan_form = QFormLayout(scan_group)
        self.include_subfolders = QCheckBox(tr("include_subfolders", language))
        self.include_subfolders.setChecked(bool(settings["scan"]["include_subfolders"]))
        self.include_subfolders.setToolTip(tr("include_subfolders_tip", language))
        self.include_symlinks = QCheckBox(tr("include_symlinks", language))
        self.include_symlinks.setChecked(bool(settings["scan"]["include_symlinks"]))
        self.include_symlinks.setToolTip(tr("include_symlinks_tip", language))
        scan_form.addRow(self.include_subfolders)
        scan_form.addRow(self.include_symlinks)
        scan_note = QLabel(tr("scan_note", language))
        scan_note.setWordWrap(True)
        scan_layout.addWidget(scan_group)
        scan_layout.addWidget(scan_note)
        scan_layout.addStretch(1)
        tabs.addTab(scan_page, tr("settings_tab_scan", language))

        analysis_page = QWidget()
        analysis_layout = QVBoxLayout(analysis_page)

        cache_group = QGroupBox(tr("cache_group", language))
        cache_group.setToolTip(tr("cache_settings_note", language))
        cache_form = QFormLayout(cache_group)
        self.recompute_size = QCheckBox(tr("recompute_size", language))
        self.recompute_size.setChecked(bool(settings["cache"]["recompute_when_size_changes"]))
        self.recompute_size.setToolTip(tr("recompute_size_tip", language))
        self.recompute_mtime = QCheckBox(tr("recompute_mtime", language))
        self.recompute_mtime.setChecked(bool(settings["cache"]["recompute_when_mtime_changes"]))
        self.recompute_mtime.setToolTip(tr("recompute_mtime_tip", language))
        self.use_file_hash = QCheckBox(tr("file_hash", language))
        self.use_file_hash.setChecked(bool(settings["cache"]["use_file_hash"]))
        self.use_file_hash.setToolTip(tr("file_hash_tip", language))
        cache_form.addRow(self.recompute_size)
        cache_form.addRow(self.recompute_mtime)
        cache_form.addRow(self.use_file_hash)
        analysis_layout.addWidget(cache_group)

        duration_group = QGroupBox(tr("duration_group", language))
        duration_group.setToolTip(tr("duration_filter_note", language))
        duration_form = QFormLayout(duration_group)
        self.use_percent = QCheckBox(tr("use_percent", language))
        self.use_percent.setChecked(bool(settings["duration_filter"]["use_percent"]))
        self.use_percent.setToolTip(tr("use_percent_tip", language))
        self.max_percent = QDoubleSpinBox()
        self.max_percent.setRange(0.0, 100.0)
        self.max_percent.setDecimals(2)
        self.max_percent.setSuffix(" %")
        self.max_percent.setValue(float(settings["duration_filter"]["max_percent"]))
        self.max_percent.setToolTip(tr("max_percent_tip", language))
        self.use_seconds = QCheckBox(tr("use_seconds", language))
        self.use_seconds.setChecked(bool(settings["duration_filter"]["use_seconds"]))
        self.use_seconds.setToolTip(tr("use_seconds_tip", language))
        self.max_seconds = QDoubleSpinBox()
        self.max_seconds.setRange(0.0, 3600.0)
        self.max_seconds.setDecimals(2)
        self.max_seconds.setSuffix(" s" if language == "en" else " 초")
        self.max_seconds.setValue(float(settings["duration_filter"]["max_seconds"]))
        self.max_seconds.setToolTip(tr("max_seconds_tip", language))
        self.combine = QComboBox()
        self.combine.addItems(["AND", "OR"])
        self.combine.setCurrentText(str(settings["duration_filter"]["combine"]).upper())
        self.combine.setToolTip(tr("combine_tip", language))
        combine_label = QLabel(tr("combine", language))
        combine_label.setToolTip(tr("combine_tip", language))
        duration_form.addRow(self.use_percent, self.max_percent)
        duration_form.addRow(self.use_seconds, self.max_seconds)
        duration_form.addRow(combine_label, self.combine)
        analysis_layout.addWidget(duration_group)

        comparison_group = QGroupBox(tr("comparison_filter_group", language))
        comparison_form = QFormLayout(comparison_group)
        self.min_similarity_percent = QDoubleSpinBox()
        self.min_similarity_percent.setRange(0.0, 100.0)
        self.min_similarity_percent.setDecimals(1)
        self.min_similarity_percent.setSingleStep(0.1)
        self.min_similarity_percent.setSuffix(" %")
        self.min_similarity_percent.setValue(
            float(settings["comparison_filter"]["min_similarity_percent"])
        )
        self.min_similarity_percent.setToolTip(
            tr("min_similarity_percent_tip", language)
        )
        minimum_similarity_label = QLabel(
            tr("min_similarity_percent", language)
        )
        minimum_similarity_label.setToolTip(
            tr("min_similarity_percent_tip", language)
        )
        comparison_form.addRow(
            minimum_similarity_label,
            self.min_similarity_percent,
        )
        analysis_layout.addWidget(comparison_group)

        analysis_note = QLabel(tr("analysis_not_connected", language))
        analysis_note.setWordWrap(True)
        analysis_layout.addWidget(analysis_note)
        analysis_layout.addStretch(1)
        tabs.addTab(analysis_page, tr("settings_tab_analysis", language))

        performance_page = QWidget()
        performance_layout = QVBoxLayout(performance_page)
        performance_group = QGroupBox(tr("parallel_group", language))
        performance_group.setToolTip(tr("parallel_group_tip", language))
        performance_form = QFormLayout(performance_group)
        self.parallel_enabled = QCheckBox(tr("parallel_enabled", language))
        self.parallel_enabled.setChecked(bool(settings["parallel"]["enabled"]))
        self.parallel_enabled.setToolTip(tr("parallel_enabled_tip", language))
        self.cpu_workers = QSpinBox()
        self.cpu_workers.setRange(0, 128)
        self.cpu_workers.setSpecialValueText(tr("memory_auto", language))
        workers = settings["parallel"]["cpu_workers"]
        self.cpu_workers.setValue(0 if workers == "auto" else int(workers))
        self.cpu_workers.setToolTip(tr("cpu_workers_tip", language))
        self.io_workers = QSpinBox()
        self.io_workers.setRange(0, 128)
        self.io_workers.setSpecialValueText(tr("memory_auto", language))
        io_workers = settings["parallel"]["io_workers"]
        self.io_workers.setValue(0 if io_workers == "auto" else int(io_workers))
        self.io_workers.setToolTip(tr("io_workers_tip", language))
        self.gpu_workers = QSpinBox()
        self.gpu_workers.setRange(0, 128)
        self.gpu_workers.setSpecialValueText(tr("memory_auto", language))
        gpu_workers = settings["parallel"].get("gpu_workers", "auto")
        self.gpu_workers.setValue(0 if gpu_workers == "auto" else int(gpu_workers))
        self.gpu_workers.setToolTip(tr("gpu_workers_tip", language))
        cpu_label = QLabel(tr("cpu_workers", language))
        cpu_label.setToolTip(tr("cpu_workers_tip", language))
        io_label = QLabel(tr("io_workers", language))
        io_label.setToolTip(tr("io_workers_tip", language))
        gpu_label = QLabel(tr("gpu_workers", language))
        gpu_label.setToolTip(tr("gpu_workers_tip", language))
        performance_form.addRow(self.parallel_enabled)
        performance_form.addRow(cpu_label, self.cpu_workers)
        performance_form.addRow(io_label, self.io_workers)
        performance_form.addRow(gpu_label, self.gpu_workers)
        performance_layout.addWidget(performance_group)

        memory_group = QGroupBox(tr("memory_group", language))
        memory_group.setToolTip(tr("memory_mode_tip", language))
        memory_form = QFormLayout(memory_group)
        self.memory_mode = QComboBox()
        self.memory_mode.addItem(tr("memory_auto", language), "auto")
        self.memory_mode.addItem(tr("memory_manual", language), "manual")
        self.memory_mode.setCurrentIndex(0 if settings["memory"]["mode"] == "auto" else 1)
        self.memory_mode.setToolTip(tr("memory_mode_tip", language))
        self.max_ram = QSpinBox()
        self.max_ram.setRange(256, 262144)
        self.max_ram.setSuffix(" MB")
        self.max_ram.setValue(int(settings["memory"]["max_ram_mb"]))
        self.max_ram.setToolTip(tr("max_ram_tip", language))
        self.block_seconds = QDoubleSpinBox()
        self.block_seconds.setRange(1.0, 120.0)
        self.block_seconds.setSuffix(" s" if language == "en" else " 초")
        self.block_seconds.setValue(float(settings["memory"]["audio_block_seconds"]))
        self.block_seconds.setToolTip(tr("block_seconds_tip", language))
        memory_label = QLabel(tr("memory_mode", language))
        memory_label.setToolTip(tr("memory_mode_tip", language))
        ram_label = QLabel(tr("max_ram", language))
        ram_label.setToolTip(tr("max_ram_tip", language))
        block_label = QLabel(tr("block_seconds", language))
        block_label.setToolTip(tr("block_seconds_tip", language))
        memory_form.addRow(memory_label, self.memory_mode)
        memory_form.addRow(ram_label, self.max_ram)
        memory_form.addRow(block_label, self.block_seconds)
        performance_layout.addWidget(memory_group)

        compute_group = QGroupBox(tr("compute_group", language))
        compute_form = QFormLayout(compute_group)
        self.compute_mode = QComboBox()
        self.compute_mode.addItem(tr("compute_auto", language), "auto")
        self.compute_mode.addItem(tr("compute_cpu", language), "cpu")
        self.compute_mode.addItem(tr("compute_cuda", language), "cuda")
        self.compute_mode.addItem(tr("compute_opencl", language), "opencl")
        current_mode = str(settings["compute"].get("mode", "auto"))
        if current_mode == "manual":
            current_mode = "cuda"
        self.compute_mode.setCurrentIndex(max(0, self.compute_mode.findData(current_mode)))
        self.compute_mode.setToolTip(tr("compute_mode_tip", language))

        self.compute_device = QListWidget()
        self.compute_device.setMaximumHeight(150)
        self.compute_device.setToolTip(tr("compute_device_tip", language))
        devices, device_status = list_compute_devices()
        selected_devices = settings["compute"].get("selected_devices", [])
        selection_version = int(settings["compute"].get("device_selection_version", 0) or 0)
        selected_ids = {
            str(device_id) for device_id in selected_devices
            if isinstance(device_id, str) and device_id.strip()
        } if isinstance(selected_devices, list) and selection_version >= 1 else set()
        available_ids = set()
        for device in devices:
            device_id = str(device["device"])
            available_ids.add(device_id)
            memory_gb = device["total_memory"] / (1024 ** 3)
            backend_name = str(device.get("backend_name", "GPU"))
            capability = str(device.get("capability", ""))
            capability_label = f" · {capability}" if capability else ""
            compute_units = int(device.get("compute_units", 0) or 0)
            compute_units_label = f" · {compute_units} CU" if compute_units else ""
            label = (
                f'{backend_name} · {device_id} · {device["name"]}'
                f' · {memory_gb:.1f} GB{capability_label}{compute_units_label}'
            )
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, device_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked
                if not selected_ids or device_id in selected_ids
                else Qt.CheckState.Unchecked
            )
            self.compute_device.addItem(item)

        missing_ids = selected_ids - available_ids
        self.available_device_ids = set(available_ids)
        self.missing_device_ids = set(missing_ids)
        for device_id in sorted(missing_ids):
            item = QListWidgetItem(
                tr("compute_device_unavailable", language, device=device_id)
            )
            item.setData(Qt.ItemDataRole.UserRole, device_id)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            self.compute_device.addItem(item)

        if self.compute_device.count() == 0:
            item = QListWidgetItem(tr("compute_no_gpu_devices", language))
            item.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.compute_device.addItem(item)

        self.allow_cpu_fallback = QCheckBox(tr("compute_cpu_fallback", language))
        self.allow_cpu_fallback.setChecked(bool(settings["compute"].get("allow_cpu_fallback", True)))
        self.allow_cpu_fallback.setToolTip(tr("compute_cpu_fallback_tip", language))

        self.max_vram = QSpinBox()
        self.max_vram.setRange(0, 262144)
        self.max_vram.setSuffix(" MB")
        self.max_vram.setSpecialValueText(tr("memory_auto", language))
        self.max_vram.setValue(int(settings["compute"].get("max_vram_mb", 0) or 0))
        self.max_vram.setToolTip(tr("compute_vram_tip", language))

        self.opencl_queues = QSpinBox()
        self.opencl_queues.setRange(1, 4)
        self.opencl_queues.setValue(
            min(4, max(1, int(settings["compute"].get("opencl_queues", 2) or 2)))
        )
        self.opencl_queues.setToolTip(tr("compute_opencl_queues_tip", language))
        opencl_queues_label = QLabel(tr("compute_opencl_queues", language))
        opencl_queues_label.setToolTip(tr("compute_opencl_queues_tip", language))

        compute_status = QLabel(tr("compute_probe_status", language, status=device_status))
        compute_status.setWordWrap(True)
        compute_form.addRow(QLabel(tr("compute_mode", language)), self.compute_mode)
        compute_form.addRow(QLabel(tr("compute_device", language)), self.compute_device)
        compute_form.addRow(QLabel(tr("compute_vram", language)), self.max_vram)
        compute_form.addRow(opencl_queues_label, self.opencl_queues)
        compute_form.addRow(self.allow_cpu_fallback)
        performance_layout.addWidget(compute_group)
        self.compute_mode.currentIndexChanged.connect(
            lambda _index: self.compute_device.setEnabled(
                self.compute_mode.currentData() in ("auto", "cuda", "opencl")
            )
        )
        self.compute_mode.currentIndexChanged.connect(
            lambda _index: self.opencl_queues.setEnabled(
                self.compute_mode.currentData() in ("auto", "opencl")
            )
        )
        self.opencl_queues.setEnabled(current_mode in ("auto", "opencl"))
        self.compute_device.setEnabled(
            self.compute_mode.currentData() in ("auto", "cuda", "opencl")
        )
        performance_layout.addWidget(compute_status)

        performance_note = QLabel(tr("performance_current_status", language))
        performance_note.setWordWrap(True)
        performance_layout.addWidget(performance_note)
        performance_layout.addStretch(1)
        tabs.addTab(performance_page, tr("settings_tab_performance", language))

        self.controls = [
            self.language_combo, self.include_subfolders, self.include_symlinks,
            self.recompute_size, self.recompute_mtime, self.use_file_hash,
            self.use_percent, self.max_percent, self.use_seconds, self.max_seconds,
            self.combine, self.min_similarity_percent, self.parallel_enabled, self.cpu_workers, self.io_workers, self.gpu_workers,
            self.memory_mode, self.max_ram, self.block_seconds,
            self.compute_mode, self.compute_device, self.allow_cpu_fallback, self.max_vram,
            self.opencl_queues,
        ]
        for control in self.controls:
            control.setMouseTracking(True)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("확인" if language == "ko" else "OK")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("취소" if language == "ko" else "Cancel")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def accept(self) -> None:
        self.values["ui"]["language"] = str(self.language_combo.currentData())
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
        self.values["comparison_filter"]["min_similarity_percent"] = (
            round(self.min_similarity_percent.value() * 10.0) / 10.0
        )

        self.values["parallel"]["enabled"] = self.parallel_enabled.isChecked()
        self.values["parallel"]["cpu_workers"] = (
            "auto" if self.cpu_workers.value() == 0 else self.cpu_workers.value()
        )
        self.values["parallel"]["io_workers"] = (
            "auto" if self.io_workers.value() == 0 else self.io_workers.value()
        )
        self.values["parallel"]["gpu_workers"] = (
            "auto" if self.gpu_workers.value() == 0 else self.gpu_workers.value()
        )
        self.values["memory"]["mode"] = self.memory_mode.currentData()
        self.values["memory"]["max_ram_mb"] = self.max_ram.value()
        self.values["memory"]["audio_block_seconds"] = self.block_seconds.value()
        self.values["compute"]["mode"] = str(self.compute_mode.currentData())
        self.values["compute"]["device_selection_version"] = 1
        checked_device_ids = []
        all_device_ids = []
        for index in range(self.compute_device.count()):
            item = self.compute_device.item(index)
            device_id = item.data(Qt.ItemDataRole.UserRole)
            if not device_id:
                continue
            all_device_ids.append(str(device_id))
            if item.checkState() == Qt.CheckState.Checked:
                checked_device_ids.append(str(device_id))
        # An empty list means "all currently available devices", so preserve
        # that behavior when every detected device remains checked.
        self.values["compute"]["selected_devices"] = (
            []
            if set(checked_device_ids) == self.available_device_ids and not self.missing_device_ids
            else checked_device_ids
        )
        self.values["compute"]["allow_cpu_fallback"] = self.allow_cpu_fallback.isChecked()
        self.values["compute"]["max_vram_mb"] = self.max_vram.value()
        self.values["compute"]["opencl_queues"] = self.opencl_queues.value()
        super().accept()
