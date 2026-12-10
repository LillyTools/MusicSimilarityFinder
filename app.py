"""Application entry point for Music Similarity Finder."""
from __future__ import annotations

import multiprocessing as mp
import sys
from importlib.util import find_spec
from pathlib import Path

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from music_similarity.i18n import resolve_language, tr
from music_similarity.main_window import MainWindow
from music_similarity.settings import load_settings, save_settings
from music_similarity.logging_setup import configure_logging


def main() -> int:
    configure_logging()
    app = QApplication(sys.argv)
    app.setApplicationName("Music Similarity Finder")
    app.setOrganizationName("LillyTools")
    app.setApplicationVersion("0.1.0")

    icon_path = Path(__file__).resolve().parent / "assets" / "music-similarity-finder.svg"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))

    settings, settings_path = load_settings()
    language = resolve_language(settings.get("ui", {}).get("language", "auto"))
    if find_spec("av") is None:
        QMessageBox.warning(
            None,
            tr("dependency_missing_title", language),
            tr("dependency_missing_pyav", language),
        )

    window = MainWindow(settings, settings_path)
    if not app.windowIcon().isNull():
        window.setWindowIcon(app.windowIcon())
    window.show()
    return app.exec()


if __name__ == "__main__":
    mp.freeze_support()
    raise SystemExit(main())
