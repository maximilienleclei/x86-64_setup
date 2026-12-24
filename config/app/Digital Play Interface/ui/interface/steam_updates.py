"""Runs play.steam_updates off the UI thread: when the interface opens, once a day while it stays open (Steam
itself is asked of a game at most once a day; nothing here says when it has an update), and when asked (a game
set to play online, an update done). checked(set of normalized titles): the games played online whose copy here
is behind Steam (their Play reads Update)."""

import logging
import threading

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from library import get_all_games
from play import steam_updates

log = logging.getLogger("ui.interface.steam_updates")

EVERY_MS = 24 * 3600_000


class UpdateChecker(QObject):
    checked = pyqtSignal(object)  # set[str]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._running = self._again = self._stopped = False
        self._timer = QTimer(self, interval=EVERY_MS)
        self._timer.timeout.connect(self.request)

    def start(self):
        self._timer.start()
        self.request()

    def stop(self):
        self._stopped = True
        self._timer.stop()

    def request(self):
        """A look, in the background (after the one running, if any)."""
        if self._stopped:
            return
        with self._lock:
            if self._running:
                self._again = True
                return
            self._running = True
        threading.Thread(target=self._run, name="SteamUpdates", daemon=True).start()

    def _run(self):
        while True:
            try:
                found = steam_updates.behind(get_all_games())
            except Exception:  # Never a crash for it: Play just doesn't say Update
                log.exception("Looking for Steam updates failed")
                found = None
            if found is not None and not self._stopped:
                try:
                    self.checked.emit(found)
                except RuntimeError:  # Deleted (quitting)
                    return
            with self._lock:
                if not self._again or self._stopped:
                    self._running = False
                    return
                self._again = False
