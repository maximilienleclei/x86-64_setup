"""Off the UI thread: a Proton build a game was given and that isn't here, installed (play/proton_install.py), and
the players' suggestions, made again when ProtonDB has newer reports (play/player_suggestions.py; about monthly)."""

import logging
import subprocess
import sys
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

import paths
from play import player_suggestions, proton_install

log = logging.getLogger("ui.interface.proton")

ASK_AFTER = 7 * 86400   # Seconds since ProtonDB's list of reports was last looked at
START_MS = 60_000       # Not while the interface opens


class ProtonService(QObject):
    installed = pyqtSignal(str, bool)  # A build's release, whether it's here now

    def __init__(self, parent=None):
        super().__init__(parent)
        self._installing: set[str] = set()
        self.installed.connect(lambda build, _: self._installing.discard(build))
        self._timer = QTimer(self, singleShot=True, interval=START_MS)
        self._timer.timeout.connect(self._refresh_suggestions)

    def start(self):
        self._timer.start()

    def stop(self):
        self._timer.stop()
        self.blockSignals(True)

    def installing(self, build: str | None) -> bool:
        return build in self._installing

    def install(self, build: str):
        if build in self._installing:
            return
        self._installing.add(build)
        threading.Thread(target=lambda: self.installed.emit(build, proton_install.install(build)),
                         name="ProtonInstall", daemon=True).start()

    def _refresh_suggestions(self):
        try:
            if not player_suggestions.outdated() and time.time() - paths.PLAYER_SUGGESTIONS.stat().st_mtime < ASK_AFTER:
                return
        except OSError:
            pass
        threading.Thread(target=self._make_suggestions, name="PlayerSuggestions", daemon=True).start()

    @staticmethod
    def _make_suggestions():
        """In a process of its own, the last to get the processor: it reads 500 MB of reports."""
        folder = Path(__file__).resolve().parents[2]
        result = subprocess.run(["nice", "-n", "19", sys.executable, "-m", "play.player_suggestions"], cwd=folder,
                                stdin=subprocess.DEVNULL, capture_output=True, text=True)
        said = (result.stdout if result.returncode == 0 else result.stderr).strip().splitlines()
        log.info(f"Players' suggestions: {said[-1] if said else result.returncode}")
