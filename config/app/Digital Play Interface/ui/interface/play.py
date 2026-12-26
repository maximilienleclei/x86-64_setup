"""Running a game while the interface stays open.

GameRunner starts one game at a time as a child process and watches for it to exit:
its pidfd, which turns readable when it does, in the Qt event loop (nothing polled). A controller closes a game with Start + Select:
RetroArch itself, x86-64_setup's controller_close service for every other window.
restart_scaled(): a game that stays smaller than the screen (play/scaled.py) ended and started again at once, the
same way, inside gamescope now.
"""

import logging
import os
import signal
import subprocess

from PyQt6.QtCore import QObject, QSocketNotifier, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication

from log_files import game_log
from play import controller_order, launch, scaled
from play.config import LaunchConfig

log = logging.getLogger("ui.interface.play")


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
        self._controllers: list[str] = []  # Their devices, P1's first: the game sees them in that order
        self._title: str | None = None
        self._pidfd: int | None = None
        self._exit: QSocketNotifier | None = None
        self._started_with: tuple | None = None  # start()'s arguments, for restart_scaled()
        self._restarting = False

    def set_controllers(self, players: list):
        """The controllers connected ((player, kind, controller, device), the reader's): a game started next sees
        them in the players' order (play.controller_order)."""
        self._controllers = controller_order.player_devices(players)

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
        self._started_with = (normalized_title, command, online, steam, config)
        try:
            if command is None:
                command = launch.game_command(normalized_title, online, steam, config, _screen_size())
            else:
                command = scaled.command_for(normalized_title, command, _screen_size())
            self._process = launch.start(command, game_log(normalized_title), self._controllers)
        except (ValueError, OSError) as e:
            return str(e)
        self._title = normalized_title
        self._pidfd = os.pidfd_open(self._process.pid)
        self._exit = QSocketNotifier(self._pidfd, QSocketNotifier.Type.Read, self)
        self._exit.activated.connect(self._exited)
        self.started.emit(normalized_title)
        return None


    def restart_scaled(self, normalized_title: str, width: int, height: int):
        """The game running stays width x height pixels, smaller than the screen: remembered (play/scaled.py), the
        game ended (its process group: TERM, then KILL after 5 s) and started again the same way, scaled now."""
        if self._process is None or self._title != normalized_title or scaled.size(normalized_title):
            return  # (Not ours, or scaled already: gamescope's own window is never reported)
        scaled.remember(normalized_title, width, height)
        self._restarting = True
        pid = self._process.pid
        try:
            os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        QTimer.singleShot(5000, lambda: self._kill_if_still(pid))

    def _kill_if_still(self, pid: int):
        if self._process is not None and self._process.pid == pid:
            try:
                os.killpg(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def _exited(self):
        """The game's pidfd turned readable: it has ended (reaped here, at once)."""
        self._exit.setEnabled(False)
        self._exit.deleteLater()
        os.close(self._pidfd)
        self._exit = self._pidfd = None
        code = self._process.wait()
        log.info(f"Game exited: '{self._title}' (code {code})")
        title = self._title
        self._process = None
        self._title = None
        if self._restarting and self._started_with is not None:
            self._restarting = False
            log.info(f"Starting '{title}' again, scaled")
            error = self.start(*self._started_with)
            if error is None:
                return  # (Still playing: not finished)
            log.warning(f"'{title}' could not start again scaled: {error}")
        self.finished.emit(title)
