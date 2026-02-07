"""QApplication setup."""

import sys
from pathlib import Path

from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication, QStyleFactory

from .theme import apply_theme

_ICON_PATH = Path(__file__).resolve().parent.parent / "icon.webp"


def create_app() -> QApplication:
    """Create and configure the Qt application."""
    app = QApplication(sys.argv)
    app.setStyle(QStyleFactory.create("Fusion"))
    app.setApplicationName("Video Game Interface")
    app.setOrganizationName("video_game_interface")
    if _ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(_ICON_PATH)))
    apply_theme(app)
    return app
