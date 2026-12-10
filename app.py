"""Application entry point for Music Similarity Finder."""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from music_similarity.main_window import MainWindow
from music_similarity.settings import load_settings, save_settings
from music_similarity.logging_setup import configure_logging


def main() -> int:
    configure_logging()
    app = QApplication(sys.argv)
    app.setApplicationName("Music Similarity Finder")
    app.setOrganizationName("LillyTools")
    app.setApplicationVersion("0.1.0")

    settings, settings_path = load_settings()
    window = MainWindow(settings, settings_path)
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
