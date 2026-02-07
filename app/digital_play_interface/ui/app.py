"""QApplication setup."""

import sys

from PyQt6.QtWidgets import QApplication, QStyleFactory

from .theme import apply_theme


def create_app() -> QApplication:
    """Create and configure the Qt application."""
    app = QApplication(sys.argv)
    app.setStyle(QStyleFactory.create("Fusion"))
    app.setApplicationName("Video Games Interface")
    app.setOrganizationName("video_games_interface")
    apply_theme(app)
    return app
