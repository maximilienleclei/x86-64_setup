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

    # Always show window first so user sees the launcher
    window.show()
    log.info("Main window shown")

    # Check if this is a post-game restart (pending backup exists)
    if window.has_pending_backup():
        # Post-game restart: backup (no restore)
        window.run_pending_backup_async()
    else:
        # Normal start: run startup restore (includes conflict detection)
        # Use QTimer to let the event loop process first (loads icons, etc.)
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(100, window.run_startup_restore)

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
