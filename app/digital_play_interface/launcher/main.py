#!/usr/bin/env python3
"""Entry point for the game launcher."""

import sys
import logging
from pathlib import Path
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon

from launcher.ui.desktop.main_window import DesktopMainWindow


def setup_logging():
    """Configure logging for the launcher."""
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s.%(msecs)03d [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    # Reduce noise from some loggers
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    logging.getLogger("PIL").setLevel(logging.WARNING)


def main():
    """Run the game launcher."""
    setup_logging()
    log = logging.getLogger("launcher.main")
    log.info("Starting Game Library")

    # Enable high DPI scaling
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("Game Library")
    app.setApplicationDisplayName("Game Library")

    # Set application icon
    icon_path = Path(__file__).parent.parent / "icon.webp"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

    log.info("Creating main window")
    window = DesktopMainWindow()

    # Run startup restore before showing window
    window.run_startup_restore()

    window.show()
    log.info("Main window shown")

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
