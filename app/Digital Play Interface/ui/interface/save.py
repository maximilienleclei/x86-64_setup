"""Qt wrapper for save backup/restore - runs in background, emits signals."""

import logging

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from paths import PROTON_PREFIXES, SAVE_BACKUPS, STEAM_SANDBOXED
from save.ludusavi import (
    is_available,
    backup_game,
    restore_game,
    find_name,
    OperationResult,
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

BACKUP_PATH = SAVE_BACKUPS
PREFIXES_PATH = PROTON_PREFIXES
STEAM_PATH = STEAM_SANDBOXED


class _BackupWorker(QThread):
    """Backs up one game's saves; on success, they become a new session."""

    finished = pyqtSignal(str, object)  # game_title, OperationResult

    def __init__(self, game_title: str, session_tracker: SessionTracker, storage: SessionStorage,
                 steam_id: int | None = None, name: str | None = None):
        super().__init__()
        self.game_title = game_title
        self._session_tracker = session_tracker
        self._storage = storage
        self._steam_id = steam_id
        self._name = name

    def run(self):
        try:
            ludusavi_name = find_name(self.game_title, self._steam_id, self._name)
            result = backup_game(self.game_title, backup_base_path=BACKUP_PATH, ludusavi_name=ludusavi_name)
            if result.success:
                if result.games_processed > 0:  # (No saves found: nothing to make a session of)
                    self._session_tracker.create_session(self.game_title)
                self._storage.clear_needs_backup(self.game_title)
        except Exception as e:  # Never leave the game stuck on "Backing up..."
            log.exception(f"Backup of '{self.game_title}' failed")
            result = OperationResult(success=False, error_message=str(e))
        self.finished.emit(self.game_title, result)


class _RestoreWorker(QThread):
    """Restores one game's saves from a session: its files are put back where
    Ludusavi restores from, then Ludusavi restores them."""

    finished = pyqtSignal(str, object)  # game_title, OperationResult

    def __init__(self, game_title: str, session_tracker: SessionTracker, session_id: str,
                 steam_id: int | None = None, name: str | None = None):
        super().__init__()
        self.game_title = game_title
        self._session_tracker = session_tracker
        self._session_id = session_id
        self._steam_id = steam_id
        self._name = name

    def run(self):
        try:
            if not self._session_tracker.restore_session_files(self.game_title, self._session_id):
                # (E.g. Proton Drive hasn't brought its files yet)
                result = OperationResult(success=False, error_message="The backup's files aren't there")
            else:
                ludusavi_name = find_name(self.game_title, self._steam_id, self._name)
                result = restore_game(self.game_title, ludusavi_name=ludusavi_name)
                if result.success:
                    self._session_tracker.update_local_session_to(self.game_title, self._session_id)
        except Exception as e:
            log.exception(f"Restore of '{self.game_title}' failed")
            result = OperationResult(success=False, error_message=str(e))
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
        self._busy: dict[str, str] = {}  # Title -> "backup" / "restore" running on its saves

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
        """Persist a new status entry (the whole history is kept)."""
        self._storage.append_status_history(game_title, status_text)

    def record_status(self, game_title: str, status_text: str):
        """Persist a status entry unless it's what the history already ends with
        (for a game whose page isn't the one shown)."""
        history = self._storage.load_status_history(game_title)
        if not history or history[-1].get("status") != status_text:
            self._storage.append_status_history(game_title, status_text)

    def busy_job(self, game_title: str) -> str | None:
        """"backup" / "restore" while that runs on its saves (don't start the game
        meanwhile), else None."""
        return self._busy.get(game_title)

    def mark_needs_backup(self, game_title: str):
        """Mark game as having unsaved local changes (dirty flag)."""
        self._storage.set_needs_backup(game_title)

    def resolve_conflict(self, game_title: str, chosen_id: str, discarded_id: str):
        """Resolve a conflict by choosing one session."""
        self._tracker.resolve_conflict(game_title, chosen_id, discarded_id)

    def _start_worker(self, worker: QThread, signal: pyqtSignal, job: str):
        """Connect signals, track, and start a background worker."""
        self._busy[worker.game_title] = job
        worker.finished.connect(lambda *_: self._cleanup_worker(worker))  # Before `signal`: no longer busy
        worker.finished.connect(signal)
        self._workers.append(worker)
        worker.start()

    def restore_and_update_session(self, game_title: str, session_id: str,
                                   steam_id: int | None = None, name: str | None = None):
        """Restore a session's saves in the background; on success it becomes
        this machine's current session. steam_id, name (games.tsv): to find the
        game's name in Ludusavi."""
        worker = _RestoreWorker(game_title, self._tracker, session_id, steam_id, name)
        self._start_worker(worker, self.restore_finished, "restore")

    def backup_game_async(self, game_title: str, steam_id: int | None = None, name: str | None = None):
        """Backup a game in background. On success: creates session + clears dirty flag.
        steam_id, name (games.tsv): to find the game's name in Ludusavi."""
        worker = _BackupWorker(game_title, self._tracker, self._storage, steam_id, name)
        self._start_worker(worker, self.backup_finished, "backup")

    def _cleanup_worker(self, worker: QThread):
        if worker in self._workers:
            self._workers.remove(worker)
            self._busy.pop(worker.game_title, None)

    def cancel_all(self):
        """On quit: let running backups/restores finish (never killed half-way,
        which could leave a broken backup or save)."""
        for worker in self._workers:
            if worker.isRunning():
                log.info("Waiting for a save backup/restore to finish before quitting")
            worker.wait()
        self._workers.clear()
        self._busy.clear()
