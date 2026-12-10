"""Persistent application settings.

Settings live in the current user's application-data directory, not in the
repository folder. Writes use an atomic replace to avoid corrupt JSON files.
"""
from __future__ import annotations

import copy
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any


DEFAULT_SETTINGS: dict[str, Any] = {
    "schema_version": 1,
    "folders": [],
    "scan": {
        "include_subfolders": True,
        "include_symlinks": False,
    },
    "cache": {
        "recompute_when_size_changes": True,
        "recompute_when_mtime_changes": True,
        "use_file_hash": False,
        "force_full_reanalysis": False,
    },
    "duration_filter": {
        "use_percent": True,
        "max_percent": 2.0,
        "use_seconds": True,
        "max_seconds": 5.0,
        "combine": "AND",
    },
    "comparison_filter": {
        "min_similarity_percent": 0.0,
    },
    "parallel": {
        "enabled": True,
        "cpu_workers": "auto",
        "io_workers": "auto",
        "gpu_workers": "auto",
    },
    "memory": {
        "mode": "auto",
        "max_ram_mb": 4096,
        "audio_block_seconds": 10.0,
    },
    "compute": {
        "mode": "auto",
        "selected_devices": [],
        "device_selection_version": 0,
        "allow_cpu_fallback": True,
        "max_vram_mb": 0,
        "opencl_queues": 2,
    },
    "ui": {
        "window_width": 1280,
        "window_height": 820,
        "last_tab": 0,
        "language": "auto",
        "file_name_column_ratio": 0.5,
    },
}


def get_data_directory() -> Path:
    """Return a per-user writable data directory."""
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    elif os.environ.get("XDG_DATA_HOME"):
        root = Path(os.environ["XDG_DATA_HOME"])
    else:
        root = Path.home() / ".local" / "share"
    directory = root / "LillyTools" / "MusicSimilarityFinder"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _merge_defaults(default: dict[str, Any], saved: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(default)
    for key, value in saved.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _merge_defaults(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_settings() -> tuple[dict[str, Any], Path]:
    settings_path = get_data_directory() / "settings.json"
    if not settings_path.exists():
        return copy.deepcopy(DEFAULT_SETTINGS), settings_path

    try:
        saved = json.loads(settings_path.read_text(encoding="utf-8"))
        if not isinstance(saved, dict):
            raise ValueError("Settings root must be a JSON object.")
        settings = _merge_defaults(DEFAULT_SETTINGS, saved)
        settings["schema_version"] = DEFAULT_SETTINGS["schema_version"]
        # Reject malformed nested sections instead of letting the UI fail later.
        for section, defaults in DEFAULT_SETTINGS.items():
            if isinstance(defaults, dict) and not isinstance(settings.get(section), dict):
                settings[section] = copy.deepcopy(defaults)
        if not isinstance(settings.get("folders"), list):
            settings["folders"] = []
        settings["folders"] = [
            str(item) for item in settings["folders"]
            if isinstance(item, (str, os.PathLike)) and str(item).strip()
        ]
        # Validate scalar/container types before constructing Qt controls.
        for section in ("scan", "cache", "duration_filter", "comparison_filter", "parallel", "memory", "compute", "ui"):
            if not isinstance(settings.get(section), dict):
                settings[section] = copy.deepcopy(DEFAULT_SETTINGS[section])
        for key in ("use_percent", "use_seconds"):
            if not isinstance(settings["duration_filter"].get(key), bool):
                settings["duration_filter"][key] = DEFAULT_SETTINGS["duration_filter"][key]
        for key in ("max_percent", "max_seconds"):
            try:
                value = float(settings["duration_filter"].get(key))
                if not math.isfinite(value):
                    raise ValueError("Non-finite duration filter")
                limit = 100.0 if key == "max_percent" else 3600.0
                settings["duration_filter"][key] = min(limit, max(0.0, value))
            except (TypeError, ValueError):
                settings["duration_filter"][key] = DEFAULT_SETTINGS["duration_filter"][key]
        for key in ("recompute_when_size_changes", "recompute_when_mtime_changes", "use_file_hash"):
            if not isinstance(settings["cache"].get(key), bool):
                settings["cache"][key] = DEFAULT_SETTINGS["cache"][key]
        for key in ("include_subfolders", "include_symlinks"):
            if not isinstance(settings["scan"].get(key), bool):
                settings["scan"][key] = DEFAULT_SETTINGS["scan"][key]
        if str(settings["duration_filter"].get("combine", "AND")).upper() not in ("AND", "OR"):
            settings["duration_filter"]["combine"] = "AND"
        try:
            minimum_similarity = float(
                settings["comparison_filter"].get("min_similarity_percent", 0.0)
            )
            if not math.isfinite(minimum_similarity):
                raise ValueError("Non-finite minimum similarity percentage")
            minimum_similarity = min(100.0, max(0.0, minimum_similarity))
            settings["comparison_filter"]["min_similarity_percent"] = round(
                minimum_similarity * 10.0
            ) / 10.0
        except (TypeError, ValueError):
            settings["comparison_filter"]["min_similarity_percent"] = 0.0
        if settings["memory"].get("mode") not in ("auto", "manual"):
            settings["memory"]["mode"] = "auto"
        try:
            settings["memory"]["max_ram_mb"] = min(262144, max(256, int(settings["memory"]["max_ram_mb"])))
        except (TypeError, ValueError):
            settings["memory"]["max_ram_mb"] = DEFAULT_SETTINGS["memory"]["max_ram_mb"]
        try:
            block_seconds = float(settings["memory"]["audio_block_seconds"])
            if not (block_seconds == block_seconds and block_seconds not in (float("inf"), float("-inf"))):
                raise ValueError("Invalid audio block duration")
            settings["memory"]["audio_block_seconds"] = min(120.0, max(1.0, block_seconds))
        except (TypeError, ValueError):
            settings["memory"]["audio_block_seconds"] = DEFAULT_SETTINGS["memory"]["audio_block_seconds"]

        if not isinstance(settings["parallel"].get("enabled"), bool):
            settings["parallel"]["enabled"] = DEFAULT_SETTINGS["parallel"]["enabled"]
        for key in ("cpu_workers", "io_workers", "gpu_workers"):
            worker_count = settings["parallel"].get(key, "auto")
            if worker_count != "auto":
                try:
                    settings["parallel"][key] = min(128, max(1, int(worker_count)))
                except (TypeError, ValueError):
                    settings["parallel"][key] = "auto"

        if settings["compute"].get("mode") == "manual":
            settings["compute"]["mode"] = "cuda"
        if settings["compute"].get("mode") not in ("auto", "cpu", "cuda", "opencl"):
            settings["compute"]["mode"] = "auto"
        if not isinstance(settings["compute"].get("selected_devices"), list):
            settings["compute"]["selected_devices"] = []
        try:
            settings["compute"]["device_selection_version"] = max(
                0,
                int(settings["compute"].get("device_selection_version", 0)),
            )
        except (TypeError, ValueError):
            settings["compute"]["device_selection_version"] = 0
        if not isinstance(settings["compute"].get("allow_cpu_fallback"), bool):
            settings["compute"]["allow_cpu_fallback"] = True
        try:
            settings["compute"]["max_vram_mb"] = min(262144, max(0, int(settings["compute"].get("max_vram_mb", 0))))
        except (TypeError, ValueError):
            settings["compute"]["max_vram_mb"] = 0
        try:
            settings["compute"]["opencl_queues"] = min(
                4,
                max(1, int(settings["compute"].get("opencl_queues", 2))),
            )
        except (TypeError, ValueError):
            settings["compute"]["opencl_queues"] = DEFAULT_SETTINGS["compute"]["opencl_queues"]

        for key, default in (("window_width", 1280), ("window_height", 820)):
            try:
                settings["ui"][key] = min(8192, max(640, int(settings["ui"].get(key, default))))
            except (TypeError, ValueError):
                settings["ui"][key] = default
        try:
            settings["ui"]["last_tab"] = min(2, max(0, int(settings["ui"].get("last_tab", 0))))
        except (TypeError, ValueError):
            settings["ui"]["last_tab"] = 0
        if settings["ui"].get("language") not in ("auto", "ko", "en"):
            settings["ui"]["language"] = "auto"
        try:
            ratio = float(settings["ui"].get("file_name_column_ratio", 0.5))
            if not math.isfinite(ratio):
                raise ValueError("Invalid column ratio")
            settings["ui"]["file_name_column_ratio"] = min(0.8, max(0.2, ratio))
        except (TypeError, ValueError):
            settings["ui"]["file_name_column_ratio"] = 0.5

        return settings, settings_path
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        backup = settings_path.with_suffix(".json.broken")
        try:
            settings_path.replace(backup)
        except OSError:
            pass
        settings = copy.deepcopy(DEFAULT_SETTINGS)
        settings["_load_warning"] = f"설정 파일을 읽지 못해 기본값으로 시작합니다: {exc}"
        return settings, settings_path


def save_settings(settings: dict[str, Any], settings_path: Path) -> None:
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    payload = copy.deepcopy(settings)
    payload["schema_version"] = DEFAULT_SETTINGS["schema_version"]

    fd, temporary_name = tempfile.mkstemp(
        prefix="settings_", suffix=".tmp", dir=str(settings_path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, settings_path)
    except Exception:
        try:
            os.unlink(temporary_name)
        except OSError:
            pass
        raise
