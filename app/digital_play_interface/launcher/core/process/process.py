"""Game process management - launching and killing games."""

import logging
import os
import signal
import subprocess
from dataclasses import dataclass
from typing import Optional

from PyQt6.QtCore import QObject, QProcess, pyqtSignal

log = logging.getLogger("launcher.process")


@dataclass
class LaunchConfig:
    """Configuration for launching a game."""
    command: str  # Shell command to run
    working_dir: Optional[str] = None
    env: Optional[dict] = None
    use_gamescope: bool = False
    gamescope_args: Optional[list[str]] = None


class GameProcess(QObject):
    """Manages a running game process.

    Signals:
        started(): Game process started successfully.
        finished(int, str): Game exited with (exit_code, exit_status).
        error(str): Error occurred launching or running game.
    """

    started = pyqtSignal()
    finished = pyqtSignal(int, str)  # exit_code, status description
    error = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process: Optional[QProcess] = None
        self._game_title: str = ""

    @property
    def is_running(self) -> bool:
        """Whether a game is currently running."""
        return self._process is not None and self._process.state() == QProcess.ProcessState.Running

    @property
    def game_title(self) -> str:
        """Title of the currently running game."""
        return self._game_title if self.is_running else ""

    def launch(self, title: str, config: LaunchConfig) -> bool:
        """Launch a game with the given configuration.

        Args:
            title: Game title (for display/logging).
            config: Launch configuration.

        Returns:
            True if launch started, False if a game is already running.
        """
        if self.is_running:
            log.warning(f"Cannot launch {title}: another game is running")
            return False

        self._game_title = title
        self._process = QProcess(self)
        self._process.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)

        # Connect signals
        self._process.started.connect(self._on_started)
        self._process.finished.connect(self._on_finished)
        self._process.errorOccurred.connect(self._on_error)

        # Set working directory
        if config.working_dir:
            self._process.setWorkingDirectory(config.working_dir)

        # Set environment
        if config.env:
            env = QProcess.systemEnvironment()
            for key, value in config.env.items():
                # Remove existing key if present
                env = [e for e in env if not e.startswith(f"{key}=")]
                env.append(f"{key}={value}")
            self._process.setEnvironment(env)

        # Build command
        command = config.command
        if config.use_gamescope:
            gamescope_args = config.gamescope_args or ["-f"]  # Fullscreen by default
            gamescope_cmd = "gamescope " + " ".join(gamescope_args) + " -- "
            command = gamescope_cmd + command

        log.info(f"Launching game: {title}")
        log.debug(f"Command: {command}")

        # Use shell to handle complex commands
        self._process.start("/bin/sh", ["-c", command])
        return True

    def kill(self):
        """Kill the running game process."""
        if not self.is_running:
            return

        log.info(f"Killing game: {self._game_title}")

        # Try graceful termination first
        self._process.terminate()

        # Wait briefly for graceful shutdown
        if not self._process.waitForFinished(3000):  # 3 seconds
            log.warning("Game did not terminate gracefully, forcing kill")
            self._process.kill()
            self._process.waitForFinished(2000)

    def _on_started(self):
        """Handle process started."""
        log.info(f"Game started: {self._game_title}")
        self.started.emit()

    def _on_finished(self, exit_code: int, exit_status: QProcess.ExitStatus):
        """Handle process finished."""
        status_str = "crashed" if exit_status == QProcess.ExitStatus.CrashExit else "exited"
        log.info(f"Game finished: {self._game_title} ({status_str}, code {exit_code})")
        self._game_title = ""
        self.finished.emit(exit_code, status_str)

    def _on_error(self, error: QProcess.ProcessError):
        """Handle process error."""
        error_messages = {
            QProcess.ProcessError.FailedToStart: "Failed to start",
            QProcess.ProcessError.Crashed: "Crashed",
            QProcess.ProcessError.Timedout: "Timed out",
            QProcess.ProcessError.WriteError: "Write error",
            QProcess.ProcessError.ReadError: "Read error",
            QProcess.ProcessError.UnknownError: "Unknown error",
        }
        msg = error_messages.get(error, "Unknown error")
        log.error(f"Game error: {self._game_title} - {msg}")
        self.error.emit(msg)


class ProcessManager(QObject):
    """Manages game processes and integrates with the kill combo monitor.

    Signals:
        game_started(str): Game started (with title).
        game_stopped(str): Game stopped (with title).
        ready_to_show(): Launcher should show itself (game killed via combo).
    """

    game_started = pyqtSignal(str)
    game_stopped = pyqtSignal(str)
    ready_to_show = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._game_process = GameProcess(self)
        self._game_process.started.connect(self._on_game_started)
        self._game_process.finished.connect(self._on_game_finished)
        self._game_process.error.connect(self._on_game_error)

        # Game monitor for kill combo
        from ..input.game_monitor import GameMonitor, EVDEV_AVAILABLE
        self._monitor = GameMonitor(self) if EVDEV_AVAILABLE else None
        if self._monitor:
            self._monitor.kill_combo_detected.connect(self._on_kill_combo)

        self._last_game_title = ""

    @property
    def is_game_running(self) -> bool:
        """Whether a game is currently running."""
        return self._game_process.is_running

    @property
    def current_game(self) -> str:
        """Title of the currently running game."""
        return self._game_process.game_title

    def launch_game(self, title: str, config: LaunchConfig) -> bool:
        """Launch a game.

        Args:
            title: Game title.
            config: Launch configuration.

        Returns:
            True if launch started.
        """
        self._last_game_title = title
        return self._game_process.launch(title, config)

    def launch_steam_game(self, title: str, steam_app_id: int, use_gamescope: bool = False) -> bool:
        """Launch a Steam game by app ID.

        Args:
            title: Game title.
            steam_app_id: Steam application ID.
            use_gamescope: Whether to wrap in gamescope.

        Returns:
            True if launch started.
        """
        # Use steam:// protocol to launch
        config = LaunchConfig(
            command=f"steam steam://rungameid/{steam_app_id}",
            use_gamescope=use_gamescope,
        )
        return self.launch_game(title, config)

    def launch_flatpak_game(self, title: str, app_id: str, use_gamescope: bool = False) -> bool:
        """Launch a Flatpak application.

        Args:
            title: Game title.
            app_id: Flatpak application ID (e.g., "com.valvesoftware.Steam").
            use_gamescope: Whether to wrap in gamescope.

        Returns:
            True if launch started.
        """
        config = LaunchConfig(
            command=f"flatpak run {app_id}",
            use_gamescope=use_gamescope,
        )
        return self.launch_game(title, config)

    def kill_game(self):
        """Kill the currently running game."""
        if self._game_process.is_running:
            self._game_process.kill()

    def _on_game_started(self):
        """Handle game started."""
        # Start kill combo monitor
        if self._monitor:
            self._monitor.start()
        self.game_started.emit(self._game_process.game_title)

    def _on_game_finished(self, exit_code: int, status: str):
        """Handle game finished."""
        # Stop kill combo monitor
        if self._monitor:
            self._monitor.stop()
        self.game_stopped.emit(self._last_game_title)

    def _on_game_error(self, error: str):
        """Handle game error."""
        if self._monitor:
            self._monitor.stop()
        self.game_stopped.emit(self._last_game_title)

    def _on_kill_combo(self):
        """Handle kill combo detected."""
        log.info("Kill combo triggered - stopping game")
        self.kill_game()
        # Signal that launcher should show itself
        self.ready_to_show.emit()

    def cleanup(self):
        """Clean up resources."""
        if self._monitor:
            self._monitor.stop()
        self.kill_game()
