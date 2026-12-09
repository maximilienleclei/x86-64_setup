#!/usr/bin/env python3
"""Digital Play Interface - Entry point."""

import sys
import logging

import log_files

log_files.setup()  # stderr, and a file a day (log_files.py)

log = logging.getLogger("main")


def main():
    from ui.app import create_app
    from ui.window import MainWindow

    log.info("Starting Digital Play Interface")

    app = create_app()
    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
