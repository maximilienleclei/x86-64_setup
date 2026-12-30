"""Off the UI thread: a Proton build a game was given and that isn't here, installed (play/proton_install.py), and
the players' suggestions, made again when ProtonDB has newer reports (play/player_suggestions.py; about monthly);
after a game, whether it ran out of graphics memory (play/vram.py), so that it saves some from its next start on."""

import logging
import subprocess
import sys
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

import log_files
import paths
from play import player_suggestions, proton, proton_install, vram

log = logging.getLogger("ui.interface.proton")

ASK_AFTER = 7 * 86400   # Seconds since ProtonDB's list of reports was last looked at
START_MS = 60_000       # Not while the interface opens


class ProtonService(QObject):
    installed = pyqtSignal(str, bool)  # A build's release, whether it's here now
    memory_saved = pyqtSignal(str, int)  # A game (normalized title) ran out of graphics memory: the step it's at now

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

    def check_memory(self, title: str, name: str, since: float, until: float):
        """The game (normalized title, name shown) played between those times (Unix): if it ran out of graphics memory, its next start saves some."""
        threading.Thread(target=self._check_memory, args=(title, name, since, until), name="MemoryCheck", daemon=True).start()

    def _check_memory(self, title: str, name: str, since: float, until: float):
        why = vram.trouble(since, until, log_files.game_log(title))
        if why is None:
            return
        step = proton.ran_out_of_memory(title, why, vram.card_mib())
        log.info(f"{title} ran out of graphics memory ({why}): it saves some from now on, step {step} of {vram.STEPS}")
        self.memory_saved.emit(title, step)
        icon = Path(__file__).resolve().parents[2] / "icon.webp"
        try:  # The player may be away from the interface: a notification says it too
            subprocess.run(["notify-send", "--app-name=Digital Play Interface", f"--icon={icon}",
                            f"{name} ran out of graphics memory",
                            f"From its next start on: {vram.describe(step)} (step {step} of {vram.STEPS}). "
                            "The Proton button undoes it."], timeout=10, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            pass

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
