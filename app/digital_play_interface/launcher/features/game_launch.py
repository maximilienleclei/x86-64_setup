"""Game launch controller - handles launching games."""

import logging
import os

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from ..core.config import Config, get_config_dir
from ..core.game_config import GameConfigManager
from ..core.process import ProcessManager, LaunchConfig
from ..core.nextcloud import NextcloudMonitor, SyncStatus

log = logging.getLogger("launcher.game_launch")


class GameLaunchController(QObject):
    """Handles game launching with pre-launch checks."""

    # Signals
    launch_started = pyqtSignal(str)  # game_title
    launch_failed = pyqtSignal(str, str)  # game_title, error

    def __init__(
        self,
        config: Config,
        game_config_manager: GameConfigManager,
        process_manager: ProcessManager,
        nextcloud_monitor: NextcloudMonitor,
        parent=None,
    ):
        super().__init__(parent)
        self.config = config
        self.game_configs = game_config_manager
        self.process = process_manager
        self.nextcloud = nextcloud_monitor

        # Callbacks for pre/post launch hooks
        self._pre_launch_hook = None
        self._cleanup_hook = None

    def set_pre_launch_hook(self, hook):
        """Set function to call before launching (e.g., mark needs_backup)."""
        self._pre_launch_hook = hook

    def set_cleanup_hook(self, hook):
        """Set function to call before exec (e.g., stop threads)."""
        self._cleanup_hook = hook

    def launch(self, game_title: str, normalized_title: str):
        """Launch a game by title."""
        config = self.game_configs.get_config(normalized_title)
        if not config:
            self.launch_failed.emit(game_title, "No launch config")
            return

        # Pre-launch hook (e.g., set needs_backup flag)
        if self._pre_launch_hook:
            self._pre_launch_hook(game_title)

        # Wait for Nextcloud sync if online
        self._wait_for_sync_then_launch(game_title, config)

    def _wait_for_sync_then_launch(self, game_title: str, config):
        """Wait for Nextcloud to sync, then launch."""
        if self.nextcloud.status not in (SyncStatus.OK, SyncStatus.SYNC):
            # Offline - launch immediately
            self._do_launch(game_title, config)
            return

        if self.nextcloud.status == SyncStatus.OK:
            # Wait briefly for sync to start
            QTimer.singleShot(500, lambda: self._check_sync(game_title, config, 0))
        else:
            self._check_sync(game_title, config, 0)

    def _check_sync(self, game_title: str, config, attempts: int):
        """Check sync status, launch when ready or timeout."""
        max_attempts = 10  # 5 seconds

        if self.nextcloud.status == SyncStatus.OK or attempts >= max_attempts:
            self._do_launch(game_title, config)
        else:
            QTimer.singleShot(500, lambda: self._check_sync(game_title, config, attempts + 1))

    def _do_launch(self, game_title: str, config):
        """Actually launch the game."""
        try:
            command = config.get_launch_command()

            if self.config.exit_after_launch:
                self._exec_launch(game_title, command)
            else:
                self._spawn_launch(game_title, command)

        except ValueError as e:
            log.error(f"Launch failed for {game_title}: {e}")
            self.launch_failed.emit(game_title, str(e))

    def _spawn_launch(self, game_title: str, command: str):
        """Launch game as subprocess (normal mode)."""
        launch_config = LaunchConfig(command=command)
        if self.process.launch_game(game_title, launch_config):
            log.info(f"Launched: {game_title}")
            self.launch_started.emit(game_title)

    def _exec_launch(self, game_title: str, command: str):
        """Replace process with game (exit_after_launch mode)."""
        log.info(f"Exec launching (exit_after_launch): {game_title}")

        # Cleanup before exec
        if self._cleanup_hook:
            self._cleanup_hook()

        # Flush logs
        logging.shutdown()

        # Create restart marker
        open("/tmp/game_launcher_restart", "w").close()

        # Save game title for backup on next start
        (get_config_dir() / "pending_backup_game.txt").write_text(game_title)

        # Replace process
        os.execvp("/bin/sh", ["/bin/sh", "-c", command])
