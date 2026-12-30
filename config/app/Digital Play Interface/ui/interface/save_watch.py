"""Back a game's saves up while it's played: SaveWatcher watches the save files
Ludusavi finds for it, and says when they have settled (SETTLE_MS without a
change after one), so a crash loses only what was saved since. Logs (.log),
which a game writes all along, don't count as a change."""

import logging
import threading
from pathlib import Path

from PyQt6.QtCore import QFileSystemWatcher, QObject, QTimer, pyqtSignal

from save.ludusavi import find_name, save_files, update_config

log = logging.getLogger("ui.interface.save_watch")

SETTLE_MS = 5000
IGNORED_SUFFIXES = (".log",)


class SaveWatcher(QObject):
    """One game at a time: start() when it starts, stop() when it ends."""

    settled = pyqtSignal(str)  # game_title: its saves changed, and have been still for SETTLE_MS
    _found = pyqtSignal(int, object)  # (generation, [Path]) from the lookup thread

    def __init__(self, parent=None):
        super().__init__(parent)
        self._generation = 0
        self._title = ""
        self._files: set[str] = set()
        self._watcher: QFileSystemWatcher | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(SETTLE_MS)
        self._timer.timeout.connect(lambda: self.settled.emit(self._title))
        self._found.connect(self._watch)

    def start(self, game_title: str, steam_id: int | None = None, name: str | None = None):
        """Watch the game's saves (found by Ludusavi in a thread: it takes a few seconds)."""
        self.stop()
        self._title = game_title
        generation = self._generation

        def look_up():
            try:
                update_config()  # (A game played for the first time: its prefix is new)
                files = save_files(find_name(game_title, steam_id, name))
            except Exception as e:
                log.warning(f"Couldn't find the save files of '{game_title}': {e}")
                files = []
            self._found.emit(generation, files)
        threading.Thread(target=look_up, daemon=True).start()

    def stop(self):
        """Stop watching (a settle still waiting is dropped: the game's end backs up)."""
        self._generation += 1
        self._timer.stop()
        if self._watcher is not None:
            self._watcher.blockSignals(True)
            self._watcher.deleteLater()
            self._watcher = None
        self._files = set()

    def _watch(self, generation: int, files: list[Path]):
        if generation != self._generation:
            return  # Stopped meanwhile
        self._files = {str(f) for f in files if not f.name.lower().endswith(IGNORED_SUFFIXES)}
        folders = {str(Path(f).parent) for f in self._files}
        self._watcher = QFileSystemWatcher(self)
        paths = [p for p in [*folders, *self._files] if Path(p).exists()]
        if paths:
            self._watcher.addPaths(paths)
        self._watcher.fileChanged.connect(lambda path: self._changed(generation, path))
        self._watcher.directoryChanged.connect(lambda path: self._changed(generation, path))
        log.info(f"Watching {len(self._files)} save files of '{self._title}'")

    def _changed(self, generation: int, path: str):
        if generation != self._generation or path.lower().endswith(IGNORED_SUFFIXES):
            return  # (A change still queued when it was stopped: not this game's anymore)
        if self._watcher is not None:  # A file saved by replacing it is no longer watched
            missing = [f for f in self._files if f not in self._watcher.files() and Path(f).exists()]
            if missing:
                self._watcher.addPaths(missing)
        self._timer.start()  # (Again: settled once SETTLE_MS go by without a change)
