#!/usr/bin/env python3
"""Video Games Interface - Entry point."""

import os
import sys
import logging
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)

log = logging.getLogger("main")


def main():
    from ui.app import create_app
    from ui.window import MainWindow

    log.info("Starting Video Games Interface")

    app = create_app()
    window = MainWindow()
    window.show()

    sys.exit(app.exec())


# Set by run.sh, whose loop restarts the interface after a game: Play exec's
# into the game, replacing this process
LOOP_ENV = "VIDEO_GAME_INTERFACE_LOOP"


if __name__ == "__main__":
    if os.environ.get(LOOP_ENV) != "1":
        # Started directly (python main.py): run inside run.sh's loop instead, or
        # the interface would be gone once a game exits
        run_sh = Path(__file__).resolve().parent / "run.sh"
        os.execv("/bin/bash", ["/bin/bash", str(run_sh)])
    main()
