"""Running a game while the interface stays open.

GameRunner starts one game at a time as a child process and watches for it to exit:
its pidfd, which turns readable when it does, in the Qt event loop (nothing polled). A controller closes a game with Start + Select:
RetroArch itself, x86-64_setup's controller_close service for every other window.
restart_scaled(): a game that stays smaller than the screen (play/scaled.py) ended and started again at once, the
same way, inside gamescope now.
A game whose windows are all closed, and none opened again for WINDOWLESS_SECONDS, is ended: what it left running
(a crash reporter, a helper, Wine's session they keep) would otherwise keep it playing. Any game, however it was
closed; a launcher that starts the game and exits is left alone, the game's window counts as its own (it is under the
same process). Its windows: those KWin tells (ui/interface/game_window.py) whose process is under the game's
(play/process_tree.py); a game whose window was never seen is never ended so.
"""

import logging
import os
import signal
import subprocess

from PyQt6.QtCore import QObject, QSocketNotifier, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication

from log_files import game_log
from play import controller_order, launch, process_tree, scaled
from play.config import LaunchConfig

from .background import BackgroundWorker

log = logging.getLogger("ui.interface.play")

WINDOWLESS_SECONDS = 30  # A launcher's game may take a while to open its window: nothing is lost by waiting


def _screen_size() -> tuple[int, int] | None:
    """The primary screen's size in pixels (a CRT game fills it: play/crt.py)."""
    screen = QGuiApplication.primaryScreen()
    if screen is None:
        return None
    size, ratio = screen.size(), screen.devicePixelRatio()
    return round(size.width() * ratio), round(size.height() * ratio)


class _WindowOwner(BackgroundWorker):
    """Whether a window's process is one of the game's (play/process_tree.py: all of /proc read)."""
    done = pyqtSignal(str, bool)  # The window's id, whether it's the game's

    def __init__(self, root: int, window_id: str, pid: int, parent=None):
        super().__init__(parent)
        self._root, self._window_id, self._pid = root, window_id, pid

    def run(self):
        self.done.emit(self._window_id, self._pid in process_tree.pids(self._root))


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
        self._open: set[str] = set()      # Windows opened while it runs, not closed yet (KWin's ids)
        self._windows: set[str] = set()   # Of those, the game's
        self._lookups: list[_WindowOwner] = []
        self._windowless = QTimer(self)
        self._windowless.setSingleShot(True)
        self._windowless.timeout.connect(self._end_windowless)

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
        self._forget_windows()
        self.started.emit(normalized_title)
        return None


    def restart_scaled(self, normalized_title: str, width: int, height: int):
        """The game running stays width x height pixels, smaller than the screen: remembered (play/scaled.py), the
        game ended (its process group: TERM, then KILL after 5 s) and started again the same way, scaled now."""
        if self._process is None or self._title != normalized_title or scaled.size(normalized_title):
            return  # (Not ours, or scaled already: gamescope's own window is never reported)
        scaled.remember(normalized_title, width, height)
        self._restarting = True
        self._end()

    def window_opened(self, window_id: str, pid: int):
        """KWin opened a window (its id, its process): the game's, if that process is under the game's."""
        if self._process is None:
            return
        self._open.add(window_id)
        lookup = _WindowOwner(self._process.pid, window_id, pid, self)
        lookup.done.connect(lambda window, ours, done=lookup: self._looked_up(done, window, ours))
        self._lookups.append(lookup)
        lookup.start()

    def window_closed(self, window_id: str):
        """KWin closed a window: the game's last one starts the wait (WINDOWLESS_SECONDS)."""
        self._open.discard(window_id)
        if window_id in self._windows:
            self._windows.discard(window_id)
            if not self._windows and self._process is not None:
                self._windowless.start(round(WINDOWLESS_SECONDS * 1000))

    def _looked_up(self, lookup: _WindowOwner, window_id: str, ours: bool):
        if lookup in self._lookups:
            self._lookups.remove(lookup)
        lookup.deleteLater()
        if ours and self._process is not None and window_id in self._open:  # (Not closed meanwhile)
            self._windows.add(window_id)
            self._windowless.stop()

    def _forget_windows(self):
        self._windowless.stop()
        self._open.clear()
        self._windows.clear()
        for lookup in self._lookups:
            lookup.abandon()
        self._lookups.clear()

    def _end_windowless(self):
        if self._process is None or self._windows:
            return
        log.info(f"'{self._title}' has had no window for {WINDOWLESS_SECONDS} s: ending what it left running")
        self._end()

    def _end(self):
        """End the game: its process group, TERM, then KILL after 5 s (a sandbox's processes go with it: bwrap's
        --die-with-parent)."""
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
        self._forget_windows()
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
