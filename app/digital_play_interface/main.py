#!/usr/bin/env python3
"""Digital Play Interface - Entry point."""

import sys
import logging

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)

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
