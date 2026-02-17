"""Qt wrapper for save backup/restore - runs in background, emits signals."""

import logging
from pathlib import Path

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from save.ludusavi import (
    is_available,
    backup_game,
    restore_game,
    backup_all,
    restore_all,
    ensure_config,
)
from save.session import (
    SessionStorage,
    SessionTracker,
    SyncAnalyzer,
    SyncState,
    ConflictInfo,
    get_machine_name,
)

log = logging.getLogger("ui.interface.saves")

BACKUP_PATH = Path.home() / "cloud" / "video_game_interface" / "save" / "data"
PREFIXES_PATH = Path.home() / "local" / "proton_prefixes"
STEAM_PATH = Path.home() / "local" / "app" / "Steam" / ".local" / "share" / "Steam"


class _BackupWorker(QThread):
    """Background worker for backup operations."""

    finished = pyqtSignal(str, object)  # game_title, OperationResult

    def __init__(
        self,
        game_title: str | None = None,
        do_all: bool = False,
        session_tracker: SessionTracker | None = None,
        storage: SessionStorage | None = None,
    ):
        super().__init__()
        self.game_title = game_title
        self.do_all = do_all
        self._session_tracker = session_tracker
        self._storage = storage

    def run(self):
        if self.do_all:
            result = backup_all()
            self.finished.emit("__all__", result)
        elif self.game_title:
            result = backup_game(self.game_title, backup_base_path=BACKUP_PATH)
            if result.success and self._session_tracker and self._storage:
                self._session_tracker.create_session(self.game_title)
                self._storage.clear_needs_backup(self.game_title)
            self.finished.emit(self.game_title, result)


class _RestoreWorker(QThread):
    """Background worker for restore operations."""

    finished = pyqtSignal(str, object)  # game_title, OperationResult

    def __init__(
        self,
        game_title: str | None = None,
        do_all: bool = False,
        session_tracker: SessionTracker | None = None,
        session_id: str | None = None,
    ):
        super().__init__()
        self.game_title = game_title
        self.do_all = do_all
        self._session_tracker = session_tracker
        self._session_id = session_id

    def run(self):
        if self.do_all:
            result = restore_all()
            self.finished.emit("__all__", result)
        elif self.game_title:
            result = restore_game(self.game_title)
            if result.success and self._session_tracker and self._session_id:
                self._session_tracker.update_local_session_to(self.game_title, self._session_id)
            self.finished.emit(self.game_title, result)


class SavesService(QObject):
    """Manages save backup/restore with Qt signals.

    Status is determined from the session system only (dirty flags + session
    comparison) — no ludusavi subprocess on game selection.
    """

    backup_finished = pyqtSignal(str, object)  # game_title, OperationResult
    restore_finished = pyqtSignal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._workers: list[QThread] = []

        machine_name = get_machine_name()
        self._storage = SessionStorage(BACKUP_PATH, machine_name)
        self._tracker = SessionTracker(self._storage)
        self._analyzer = SyncAnalyzer(self._storage, machine_name)

        try:
            ensure_config(BACKUP_PATH, PREFIXES_PATH, STEAM_PATH)
        except Exception as e:
            log.warning(f"Failed to ensure ludusavi config: {e}")

    @property
    def is_available(self) -> bool:
        return is_available()

    def get_sync_state(self, game_title: str) -> tuple[SyncState, ConflictInfo | None]:
        """Get sync state using session system only (instant, no subprocess).

        Uses the dirty flag (needs_backup) as the local changes indicator
        instead of running ludusavi preview.
        """
        has_local_changes = self._storage.needs_backup(game_title)
        return self._analyzer.get_sync_state(game_title, has_local_changes)

    def get_backup_session_id(self, game_title: str) -> str | None:
        """Get the latest backup session ID from other machines."""
        return self._analyzer.get_backup_session_id(game_title)

    def load_status_history(self, game_title: str) -> list[tuple[str, str]]:
        """Load persisted status history as (iso_timestamp, status_text) tuples."""
        entries = self._storage.load_status_history(game_title)
        return [(e["timestamp"], e["status"]) for e in entries]

    def append_status_history(self, game_title: str, status_text: str):
        """Persist a new status entry (keeps last 5)."""
        self._storage.append_status_history(game_title, status_text)

    def mark_needs_backup(self, game_title: str):
        """Mark game as having unsaved local changes (dirty flag)."""
        self._storage.set_needs_backup(game_title)

    def resolve_conflict(self, game_title: str, chosen_id: str, discarded_id: str):
        """Resolve a conflict by choosing one session."""
        self._tracker.resolve_conflict(game_title, chosen_id, discarded_id)

    def restore_and_update_session(self, game_title: str, session_id: str):
        """Restore session files then run ludusavi restore, updating local session on finish."""
        self._tracker.restore_session_files(game_title, session_id)
        worker = _RestoreWorker(
            game_title=game_title,
            session_tracker=self._tracker,
            session_id=session_id,
        )
        worker.finished.connect(self.restore_finished)
        worker.finished.connect(lambda: self._cleanup_worker(worker))
        self._workers.append(worker)
        worker.start()

    def backup_game_async(self, game_title: str):
        """Backup a game in background. On success: creates session + clears dirty flag."""
        worker = _BackupWorker(
            game_title=game_title,
            session_tracker=self._tracker,
            storage=self._storage,
        )
        worker.finished.connect(self.backup_finished)
        worker.finished.connect(lambda: self._cleanup_worker(worker))
        self._workers.append(worker)
        worker.start()

    def restore_all_async(self):
        """Restore all games in background."""
        worker = _RestoreWorker(do_all=True)
        worker.finished.connect(self.restore_finished)
        worker.finished.connect(lambda: self._cleanup_worker(worker))
        self._workers.append(worker)
        worker.start()

    def restore_game_async(self, game_title: str):
        """Restore a game in background."""
        worker = _RestoreWorker(game_title=game_title)
        worker.finished.connect(self.restore_finished)
        worker.finished.connect(lambda: self._cleanup_worker(worker))
        self._workers.append(worker)
        worker.start()

    def _cleanup_worker(self, worker: QThread):
        if worker in self._workers:
            self._workers.remove(worker)

    def cancel_all(self):
        """Cancel all pending operations."""
        for worker in self._workers:
            worker.terminate()
            worker.wait(1000)
        self._workers.clear()
