"""Save sync controller - handles backup, restore, and conflict resolution."""

import logging
from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from ..core.data import Config, get_config_dir
from ..core.integrations import LudusaviManager
from ..core.save_sessions import SessionManager, SyncState
from ..ui.widgets.ludusavi_status import LudusaviStatus
from ..ui.widgets.ludusavi_progress_dialog import LudusaviWorker, OperationType

log = logging.getLogger("launcher.save_sync")


class SaveSyncController(QObject):
    """Handles all save backup/restore/conflict logic."""

    # Signals to update UI
    status_changed = pyqtSignal(str, LudusaviStatus)  # (game_title, status)
    conflict_detected = pyqtSignal(str, object)  # (game_title, conflict_info)
    sync_finished = pyqtSignal()  # Startup sync complete

    def __init__(self, config: Config, parent=None):
        super().__init__(parent)
        self.config = config
        self.ludusavi = LudusaviManager(config)
        self.sessions = SessionManager(config)

        # Worker references (prevent garbage collection)
        self._worker = None
        self._pending_conflict = None

    # --- Public API ---

    def get_sync_state(self, game_title: str) -> tuple[SyncState, object]:
        """Get sync state for a game."""
        return self.sessions.get_sync_state(game_title)

    def check_status_and_sync(self, game_title: str, auto_sync: bool = True):
        """Check sync status and optionally trigger auto-backup/restore.

        Args:
            game_title: Game to check
            auto_sync: If True, trigger backup/restore automatically
        """
        if not LudusaviManager.is_available():
            self.status_changed.emit(game_title, LudusaviStatus.NO_BACKUP)
            return

        sync_state, conflict_info = self.sessions.get_sync_state(game_title)
        log.debug(f"Sync state for {game_title}: {sync_state.name}")

        if sync_state == SyncState.CONFLICT:
            self.status_changed.emit(game_title, LudusaviStatus.CONFLICT)
            self.conflict_detected.emit(game_title, conflict_info)
        elif sync_state == SyncState.NO_BACKUP:
            self.status_changed.emit(game_title, LudusaviStatus.NO_BACKUP)
        elif sync_state == SyncState.LOCAL_AHEAD:
            self.status_changed.emit(game_title, LudusaviStatus.LOCAL_NEWER)
            if auto_sync:
                QTimer.singleShot(500, lambda: self.backup_game(game_title))
        elif sync_state == SyncState.BACKUP_AHEAD:
            self.status_changed.emit(game_title, LudusaviStatus.BACKUP_NEWER)
            if auto_sync:
                QTimer.singleShot(1500, lambda: self.restore_game(game_title))
        else:
            self.status_changed.emit(game_title, LudusaviStatus.SYNCED)

    def backup_game(self, game_title: str):
        """Backup a single game (async)."""
        self.status_changed.emit(game_title, LudusaviStatus.BACKING_UP)

        self._worker = LudusaviWorker(self.ludusavi, OperationType.BACKUP_GAME, game_title)
        self._worker.finished.connect(lambda r: self._on_backup_finished(game_title, r))
        self._worker.start()

    def restore_game(self, game_title: str):
        """Restore a single game (async)."""
        backup_session_id = self.sessions.get_backup_session_id(game_title)
        if not backup_session_id:
            log.warning(f"No backup session for {game_title}")
            self.status_changed.emit(game_title, LudusaviStatus.SYNCED)
            return

        # Copy session files to backup folder
        if not self.sessions.restore_session_files(game_title, backup_session_id):
            self.status_changed.emit(game_title, LudusaviStatus.FAILED)
            return

        self.status_changed.emit(game_title, LudusaviStatus.RESTORING)

        self._worker = LudusaviWorker(self.ludusavi, OperationType.RESTORE_GAME, game_title)
        self._worker.finished.connect(
            lambda r: self._on_restore_finished(game_title, backup_session_id, r)
        )
        self._worker.start()

    def mark_needs_backup(self, game_title: str):
        """Mark game as needing backup (call before launching)."""
        self.sessions.set_needs_backup(game_title)

    def run_startup_sync(self) -> dict:
        """Run sync on startup. Returns counts of actions taken."""
        if not self.config.ludusavi_restore_on_startup:
            return {"skipped": True}

        if not LudusaviManager.is_available():
            return {"skipped": True, "reason": "ludusavi unavailable"}

        # Categorize games
        local_ahead = []
        backup_ahead = []
        conflicts = []

        for game_title in self.sessions.get_games_with_backups():
            state, _ = self.sessions.get_sync_state(game_title)
            if state == SyncState.LOCAL_AHEAD:
                local_ahead.append(game_title)
            elif state == SyncState.BACKUP_AHEAD:
                backup_ahead.append(game_title)
            elif state == SyncState.CONFLICT:
                conflicts.append(game_title)

        log.info(f"Startup sync: {len(local_ahead)} backup, {len(backup_ahead)} restore, {len(conflicts)} conflicts")

        # Backup LOCAL_AHEAD games (synchronous for startup)
        for title in local_ahead:
            result = self.ludusavi.backup_game(title)
            if result.success:
                self.sessions.create_session(title)
                self.sessions.clear_needs_backup(title)

        # Restore BACKUP_AHEAD games
        for title in backup_ahead:
            session_id = self.sessions.get_backup_session_id(title)
            if session_id:
                self.sessions.restore_session_files(title, session_id)

        if backup_ahead:
            result = self.ludusavi.restore_all(skip_games=conflicts + local_ahead)
            if result.success:
                for title in backup_ahead:
                    session_id = self.sessions.get_backup_session_id(title)
                    if session_id:
                        self.sessions.update_local_session_to(title, session_id)

        self.sync_finished.emit()
        return {
            "backed_up": len(local_ahead),
            "restored": len(backup_ahead),
            "conflicts": conflicts,
        }

    def has_pending_backup(self) -> bool:
        """Check if there's a pending backup from exit_after_launch."""
        return (get_config_dir() / "pending_backup_game.txt").exists()

    def run_pending_backup(self) -> str | None:
        """Run pending backup, return game title or None."""
        pending_file = get_config_dir() / "pending_backup_game.txt"
        if not pending_file.exists():
            return None

        game_title = pending_file.read_text().strip()
        pending_file.unlink()

        if game_title and LudusaviManager.is_available() and self.config.ludusavi_auto_backup:
            self.backup_game(game_title)
            return game_title
        return None

    # --- Private handlers ---

    def _on_backup_finished(self, game_title: str, result):
        """Handle backup completion."""
        self._worker = None
        if result.success:
            self.sessions.create_session(game_title)
            self.sessions.clear_needs_backup(game_title)
            log.info(f"Backup complete for {game_title}")
            QTimer.singleShot(1000, lambda: self.status_changed.emit(game_title, LudusaviStatus.SYNCED))
        else:
            log.error(f"Backup failed for {game_title}: {result.error_message}")
            self.status_changed.emit(game_title, LudusaviStatus.FAILED)

    def _on_restore_finished(self, game_title: str, session_id: str, result):
        """Handle restore completion."""
        self._worker = None
        if result.success:
            self.sessions.update_local_session_to(game_title, session_id)
            log.info(f"Restore complete for {game_title}")
            QTimer.singleShot(1000, lambda: self.status_changed.emit(game_title, LudusaviStatus.SYNCED))
        else:
            log.error(f"Restore failed for {game_title}: {result.error_message}")
            self.status_changed.emit(game_title, LudusaviStatus.FAILED)
