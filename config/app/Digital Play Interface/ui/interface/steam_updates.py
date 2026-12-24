"""Runs play.steam_updates off the UI thread, for one game at a time: when its page is shown, when it is set to
play online and when a job of its ends (an update done, a copy moved). Nothing is checked on a timer: Steam is
asked when the game is looked at (unless it was in the last minutes: steam_updates.PAGE_MAX_AGE).
checked(normalized title, behind): whether that game, played online, has its copy here behind Steam (its Play
reads Update); each request gets its answer, a failed look one too (not behind), so Play never waits for good."""

import logging
import threading

from PyQt6.QtCore import QObject, pyqtSignal

from play import steam_updates
from play.online import plays_online

log = logging.getLogger("ui.interface.steam_updates")


class UpdateChecker(QObject):
    checked = pyqtSignal(str, bool)  # normalized title, behind Steam

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._wanted: dict[str, tuple] = {}  # normalized title: (game, max_age), waiting for the thread
        self._running = self._stopped = False

    def stop(self):
        self._stopped = True

    def request(self, game, max_age: float = steam_updates.PAGE_MAX_AGE) -> bool:
        """A look at one game, in the background (after the one running, if any). Only a Steam game played online
        can be behind: whether it is looked at (checked comes for it)."""
        if self._stopped or not game.steam_app_id or not plays_online(game):
            return False
        with self._lock:
            self._wanted[game.normalized_title] = (game, max_age)
            if self._running:
                return True
            self._running = True
        threading.Thread(target=self._run, name="SteamUpdates", daemon=True).start()
        return True

    def _run(self):
        while True:
            with self._lock:
                if not self._wanted or self._stopped:
                    self._running = False
                    return
                title, (game, max_age) = self._wanted.popitem()
            try:
                behind = title in steam_updates.behind([game], max_age)
            except Exception:  # Never a crash for it: Play just doesn't say Update (and doesn't wait for it)
                log.exception(f"Looking for {title}'s Steam update failed")
                behind = False
            if not self._stopped:
                try:
                    self.checked.emit(title, behind)
                except RuntimeError:  # Deleted (quitting)
                    return
