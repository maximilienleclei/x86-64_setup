"""Another system's games (play/other_system.py), off the UI thread: what the plugged-in Windows has, the restart."""

from PyQt6.QtCore import pyqtSignal

from play import other_system

from .background import BackgroundWorker


class WindowsLook(BackgroundWorker):
    """found(games): what is installed in the plugged-in Windows (None: there is none)."""

    found = pyqtSignal(object)

    def run(self):
        self.found.emit(other_system.windows_games())


class Restart(BackgroundWorker):
    """failed(why): the restart into the other system didn't start."""

    failed = pyqtSignal(str)

    def __init__(self, target: str, parent=None):
        super().__init__(parent)
        self._target = target

    def run(self):
        error = other_system.restart(self._target)
        if error is not None:
            self.failed.emit(error)
