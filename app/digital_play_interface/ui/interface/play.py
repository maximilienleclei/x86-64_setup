"""Qt wrapper for game launching - emits signals for game lifecycle."""

from PyQt6.QtCore import QObject, pyqtSignal

from play.process import ProcessManager as _ProcessManager, ProcessConfig
from play.config import get_config, has_config, LaunchConfig, LaunchType


class PlayService(QObject):
    """Manages game launching with Qt signals."""

    game_started = pyqtSignal(str)  # game_title
    game_stopped = pyqtSignal(str)  # game_title
    launch_error = pyqtSignal(str, str)  # game_title, error_message

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process = _ProcessManager(
            on_started=self._on_started,
            on_stopped=self._on_stopped,
            on_error=self._on_error,
        )
        self._current_title: str | None = None

    @property
    def is_running(self) -> bool:
        return self._process.is_running

    @property
    def current_game(self) -> str | None:
        return self._current_title

    def launch(self, title: str, normalized_title: str) -> bool:
        """Launch a game using its stored config."""
        config = get_config(normalized_title)
        if not config:
            self.launch_error.emit(title, "Game not configured")
            return False

        self._current_title = title

        try:
            if config.launch_type == LaunchType.STEAM and config.steam_app_id:
                return self._process.launch_steam(title, config.steam_app_id)
            else:
                command = config.get_command()
                process_config = ProcessConfig(command=command)
                return self._process.launch(title, process_config)
        except ValueError as e:
            self.launch_error.emit(title, str(e))
            return False

    def launch_steam(self, title: str, app_id: int) -> bool:
        """Launch a Steam game directly."""
        self._current_title = title
        return self._process.launch_steam(title, app_id)

    def kill(self):
        """Kill the running game."""
        self._process.kill()

    def _on_started(self, title: str):
        self.game_started.emit(title)

    def _on_stopped(self, title: str):
        self.game_stopped.emit(title)
        self._current_title = None

    def _on_error(self, title: str, error: str):
        self.launch_error.emit(title, error)
        self._current_title = None

    def cleanup(self):
        """Cleanup resources."""
        self._process.cleanup()
