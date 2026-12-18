"""Running a game while the interface stays open.

GameRunner starts one game at a time as a child process and watches for it to exit
(polled, so the Qt event loop is never blocked). A controller closes a game with Start + Select:
RetroArch itself, x86-64_setup's controller_close service for every other window.
"""

import logging
import subprocess

from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication

from log_files import game_log
from play import launch
from play.config import LaunchConfig

log = logging.getLogger("ui.interface.play")

POLL_MS = 500


def _screen_size() -> tuple[int, int] | None:
    """The primary screen's size in pixels (a CRT game fills it: play/crt.py)."""
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return None
    size, ratio = screen.size(), screen.devicePixelRatio()
    return round(size.width() * ratio), round(size.height() * ratio)


class GameRunner(QObject):
    started = pyqtSignal(str)   # normalized_title
    finished = pyqtSignal(str)  # normalized_title

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process: subprocess.Popen | None = None
        self._title: str | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)

    @property
    def running_title(self) -> str | None:
        """normalized_title of the game running now, if any."""
        return self._title

    def start(self, normalized_title: str, command: str | None = None, online: bool = False,
              steam: bool = False, config: LaunchConfig | None = None) -> str | None:
        """Start a game: its launch config's command (online or not; config: this one
        instead of the saved one), or the given one (e.g. an emulator's). Returns an error message, or None once it's running."""
        if self._process is not None:
            return "Another game is already running"
        try:
            if command is None:
                command = launch.game_command(normalized_title, online, steam, config, _screen_size())
            self._process = launch.start(command, game_log(normalized_title))
        except (ValueError, OSError) as e:
            return str(e)
        self._title = normalized_title
        self._timer.start()
        self.started.emit(normalized_title)
        return None


    def _poll(self):
        if self._process is None or self._process.poll() is None:
            return
        log.info(f"Game exited: '{self._title}' (code {self._process.returncode})")
        title = self._title
        self._process = None
        self._title = None
        self._timer.stop()
        self.finished.emit(title)
