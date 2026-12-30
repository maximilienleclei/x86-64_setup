#!/usr/bin/env python3
"""Digital Play Interface - Entry point."""

import sys
import logging

import log_files

log_files.setup()  # stderr, and a file a day (log_files.py)

log = logging.getLogger("main")


def main():
    # --fullscreen: the window opens fullscreen (a controller's Home and the Deck's Steam button start it so)
    fullscreen = "--fullscreen" in sys.argv[1:]

    from ui.app import create_app
    from ui.window import MainWindow

    log.info("Starting Digital Play Interface")

    app = create_app()
    window = MainWindow(fullscreen=fullscreen)
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
