"""Running a game while the interface stays open.

GameRunner starts one game at a time as a child process, watches for it to exit
(polled, so the Qt event loop is never blocked), and while it runs listens for
the controller kill combo (Down + Select, play/monitor.py), which stops it. A RetroArch game
isn't watched: RetroArch quits on the same combo itself (input_quit_gamepad_combo), writing the
game's save on the way out, which stopping it would lose (its sandbox dies with the launcher).
"""

import logging
import subprocess

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from log_files import game_log
from play import launch
from play.monitor import KillComboMonitor

log = logging.getLogger("ui.interface.play")

POLL_MS = 500


class GameRunner(QObject):
    started = pyqtSignal(str)   # normalized_title
    finished = pyqtSignal(str)  # normalized_title
    _kill_combo = pyqtSignal()  # From the monitor's thread

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process: subprocess.Popen | None = None
        self._title: str | None = None
        self._timer = QTimer(self)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._poll)
        self._monitor = KillComboMonitor(self._kill_combo.emit)
        self._kill_combo.connect(self.stop)

    @property
    def running_title(self) -> str | None:
        """normalized_title of the game running now, if any."""
        return self._title

    def start(self, normalized_title: str, command: str | None = None, online: bool = False,
              steam: bool = False, kill_combo: bool = True) -> str | None:
        """Start a game: its launch config's command (online or not), or the given
        one (e.g. an emulator's). kill_combo: stop it on the controller's combo (False for a
        game that quits on it by itself). Returns an error message, or None once it's running."""
        if self._process is not None:
            return "Another game is already running"
        try:
            if command is None:
                command = launch.game_command(normalized_title, online, steam)
            self._process = launch.start(command, game_log(normalized_title))
        except (ValueError, OSError) as e:
            return str(e)
        self._title = normalized_title
        self._timer.start()
        if kill_combo:
            self._monitor.start()
        self.started.emit(normalized_title)
        return None

    def stop(self):
        """Kill combo: stop the running game (finished follows once it's gone)."""
        if self._process is not None:
            log.info(f"Kill combo: stopping '{self._title}'")
            launch.stop(self._process)

    def _poll(self):
        if self._process is None or self._process.poll() is None:
            return
        log.info(f"Game exited: '{self._title}' (code {self._process.returncode})")
        title = self._title
        self._process = None
        self._title = None
        self._timer.stop()
        self._monitor.stop()
        self.finished.emit(title)
