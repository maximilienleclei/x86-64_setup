"""Runs play.size_sweep off the UI thread: once when the interface opens, again whenever
games.tsv changes (a game added has its size found straight away), and every minute until
Proton Drive is ready to be asked when it wasn't. sized: a size was found (Download shows it)."""

import logging
import threading

from PyQt6.QtCore import QFileSystemWatcher, QObject, QTimer, pyqtSignal

import paths
from library import get_all_games
from play import size_sweep

log = logging.getLogger("ui.interface.size_sweep")

DEBOUNCE_MS = 2000  # games.tsv is written in a few steps
RETRY_MS = 60_000   # Proton Drive not ready yet: asked again this often


class SizeSweeper(QObject):
    sized = pyqtSignal()
    _retry = pyqtSignal()  # Sweep thread -> main thread: Proton Drive wasn't ready

    def __init__(self, parent=None):
        super().__init__(parent)
        self._lock = threading.Lock()
        self._running = self._again = self._stopped = False
        self._fs = QFileSystemWatcher(self)
        self._fs.fileChanged.connect(self._on_games_changed)
        self._fs.directoryChanged.connect(self._on_games_changed)  # Replaced (renamed over): the file watch is gone
        self._debounce = QTimer(self, singleShot=True, interval=DEBOUNCE_MS)
        self._debounce.timeout.connect(self.request)
        self._retry_timer = QTimer(self, singleShot=True, interval=RETRY_MS)
        self._retry_timer.timeout.connect(self.request)
        self._retry.connect(self._retry_timer.start)

    def start(self):
        self._watch()
        self.request()

    def stop(self):
        self._stopped = True
        self._debounce.stop()
        self._retry_timer.stop()
        for watched in (self._fs.files(), self._fs.directories()):
            if watched:
                self._fs.removePaths(watched)

    def request(self):
        """A sweep, in the background (after the one running, if any)."""
        if self._stopped:
            return
        with self._lock:
            if self._running:
                self._again = True
                return
            self._running = True
        threading.Thread(target=self._loop, name="SizeSweeper", daemon=True).start()

    def _watch(self):
        wanted = [str(paths.GAMES_FILE), str(paths.GAMES_FILE.parent)]
        missing = [p for p in wanted if p not in self._fs.files() + self._fs.directories()]
        if missing:
            self._fs.addPaths([p for p in missing if paths.GAMES_FILE.parent.is_dir()])

    def _on_games_changed(self, path: str):
        if path == str(paths.GAMES_FILE.parent) and str(paths.GAMES_FILE) in self._fs.files():
            return  # Another file of the folder
        self._watch()
        self._debounce.start()

    def _loop(self):
        while True:
            try:
                asked_proton = size_sweep.sweep(get_all_games(), self._emit, lambda: self._stopped)
            except Exception as e:  # Never let a bad sweep stop the next one
                log.warning(f"Size sweep failed: {e}")
                asked_proton = True
            with self._lock:
                if not self._again or self._stopped:
                    self._running = False
                    break
                self._again = False
        if not asked_proton:
            self._emit_retry()

    def _emit(self):
        try:
            self.sized.emit()
        except RuntimeError:  # Quitting: the sweeper is gone
            pass

    def _emit_retry(self):
        try:
            self._retry.emit()
        except RuntimeError:
            pass
