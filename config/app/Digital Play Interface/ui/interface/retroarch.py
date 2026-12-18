"""Discover RetroArch files and their history off the UI thread; ignore superseded pages.
After a game, the files it wrote are recorded as this machine's (save/retroarch.py)."""

from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

from play.emulator import SYSTEM_EXTENSIONS, DEFAULT_EXTENSIONS
from save.backup import machine_name
from save.retroarch import find_saves, history, record_played
from .background import BackgroundWorker


class _Scan(BackgroundWorker):
    loaded = pyqtSignal(int, object)

    def __init__(self, generation, game, locations, parent, since=None):
        super().__init__(parent)
        self.generation, self.game, self.locations, self.since = generation, game, locations, since

    def run(self):
        try:
            names = {self.game.name, self.game.title}
            extensions = SYSTEM_EXTENSIONS.get(self.game.system, DEFAULT_EXTENSIONS)
            for _, location in self.locations:
                path = Path(location)
                if path.is_dir():
                    names.add(path.name)
                    names.update(p.stem for p in path.iterdir() if p.suffix.lower() in extensions)
                else:
                    names.add(path.stem)
            if self.game.system == "MAME":
                from play.scan import _load_mame_names
                titles = {name.casefold() for name in names}
                names.update(stem for stem, title in _load_mame_names().items()
                             if title.casefold() in titles)
            result = find_saves(self.game.system, names,
                                games=[Path(location) for _, location in self.locations])
            if self.since is not None:
                record_played(result, self.since, machine_name())
            result = history(result)
        except OSError:
            result = None  # Inaccessible is different from no saves.
        self.loaded.emit(self.generation, result)


class RetroarchSavesService(QObject):
    loaded = pyqtSignal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._generation = 0
        self._workers = []

    def clear(self):
        self._generation += 1

    def load(self, game, locations):
        """The game's files, for its page (loaded)."""
        self.clear()
        self._start(_Scan(self._generation, game, locations, self))

    def record(self, game, locations, since: float, shown: bool):
        """The game, started at since (time.time()), has ended: its files written since
        are this machine's. shown: its page is the one shown (loaded: its files then)."""
        if shown:
            self.clear()
        self._start(_Scan(self._generation if shown else -1, game, locations, self, since))

    def _start(self, worker):
        self._workers.append(worker)
        worker.loaded.connect(self._loaded)
        worker.start()

    def _loaded(self, generation, result):
        worker = self.sender()
        if worker in self._workers:
            self._workers.remove(worker)
            worker.deleteLater()
        if generation == self._generation:
            self.loaded.emit(result)

    def cancel_all(self):
        self.clear()
        for worker in self._workers:
            worker.abandon()
