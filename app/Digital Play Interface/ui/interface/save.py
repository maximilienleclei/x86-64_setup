"""Qt wrapper for save backup/restore - runs in background, emits signals.

The newest backup wins (save/backup.py): a game's saves are backed up when it
ends, and a machine whose saves don't match the backup restores it.
"""

import logging

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from paths import PROTON_PREFIXES, SAVE_BACKUPS, STEAM_SANDBOXED
from save.backup import Backup, BackupStore, SyncState, machine_name
from save.ludusavi import (
    is_available,
    backup_game,
    restore_game,
    find_name,
    OperationResult,
    ensure_config,
)

log = logging.getLogger("ui.interface.saves")

BACKUP_PATH = SAVE_BACKUPS
PREFIXES_PATH = PROTON_PREFIXES
STEAM_PATH = STEAM_SANDBOXED
NOT_ALL_HERE = "The backup isn't all here yet"  # A restore's error while Proton Drive still brings it


class _BackupWorker(QThread):
    """Backs up one game's saves; on success, they are the backup."""

    finished = pyqtSignal(str, object)  # game_title, OperationResult

    def __init__(self, game_title: str, store: BackupStore,
                 steam_id: int | None = None, name: str | None = None):
        super().__init__()
        self.game_title = game_title
        self._store = store
        self._steam_id = steam_id
        self._name = name

    def run(self):
        try:
            self._store.convert(self.game_title)  # (A folder from before: Ludusavi's files where it backs up)
            ludusavi_name = find_name(self.game_title, self._steam_id, self._name)
            result = backup_game(self.game_title, backup_base_path=BACKUP_PATH, ludusavi_name=ludusavi_name)
            if result.success:
                # No saves found: no backup (an empty one would be "restored" by the other machines)
                if result.games_processed > 0:
                    self._store.backed_up(self.game_title)
                self._store.clear_needs_backup(self.game_title)
        except Exception as e:  # Never leave the game stuck on "Backing up..."
            log.exception(f"Backup of '{self.game_title}' failed")
            result = OperationResult(success=False, error_message=str(e))
        self.finished.emit(self.game_title, result)


class _RestoreWorker(QThread):
    """Restores one game's saves from its backup."""

    finished = pyqtSignal(str, object)  # game_title, OperationResult

    def __init__(self, game_title: str, store: BackupStore, backup: Backup,
                 steam_id: int | None = None, name: str | None = None):
        super().__init__()
        self.game_title = game_title
        self._store = store
        self._backup = backup
        self._steam_id = steam_id
        self._name = name

    def run(self):
        try:
            self._store.convert(self.game_title)
            if not self._store.all_here(self.game_title, self._backup):
                result = OperationResult(success=False, error_message=NOT_ALL_HERE)
            else:
                ludusavi_name = find_name(self.game_title, self._steam_id, self._name)
                result = restore_game(self.game_title, ludusavi_name=ludusavi_name)
                if result.success:
                    self._store.restored(self.game_title, self._backup)
        except Exception as e:
            log.exception(f"Restore of '{self.game_title}' failed")
            result = OperationResult(success=False, error_message=str(e))
        self.finished.emit(self.game_title, result)


class SavesService(QObject):
    """Save backups and restores, one game at a time each, in threads. The state
    of a game's saves is read from small files (instant: no Ludusavi run)."""

    backup_finished = pyqtSignal(str, object)  # game_title, OperationResult
    restore_finished = pyqtSignal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._workers: list[QThread] = []
        self._busy: dict[str, str] = {}  # Title -> "backup" / "restore" running on its saves
        self._store = BackupStore(BACKUP_PATH, machine_name())

        try:
            ensure_config(BACKUP_PATH, PREFIXES_PATH, STEAM_PATH)
        except Exception as e:
            log.warning(f"Failed to ensure ludusavi config: {e}")

    @property
    def is_available(self) -> bool:
        return is_available()

    def get_sync_state(self, game_title: str) -> SyncState:
        return self._store.state(game_title)

    def backup_of(self, game_title: str) -> Backup | None:
        """The game's backup (which machine made it, when)."""
        return self._store.backup(game_title)

    def load_status_history(self, game_title: str) -> list[tuple[str, str, str]]:
        """This machine's history: (iso_timestamp, status_text, machine), oldest first."""
        return [(e.get("timestamp", ""), e.get("status", ""), e.get("machine", ""))
                for e in self._store.load_status_history(game_title)]

    def append_status_history(self, game_title: str, status_text: str, machine: str = ""):
        """machine: whose saves it's about (the backup's, on a restore)."""
        self._store.append_status_history(game_title, status_text, machine)

    def record_status(self, game_title: str, status_text: str, machine: str = ""):
        """Persist a status entry unless it's what the history already ends with
        (for a game whose page isn't the one shown)."""
        history = self._store.load_status_history(game_title)
        if not history or (history[-1].get("status"), history[-1].get("machine", "")) != (status_text, machine):
            self._store.append_status_history(game_title, status_text, machine)

    def busy_job(self, game_title: str) -> str | None:
        """"backup" / "restore" while that runs on its saves (don't start the game
        meanwhile), else None."""
        return self._busy.get(game_title)

    def mark_needs_backup(self, game_title: str):
        """Played here: backed up when it ends (until then, its saves win over the backup)."""
        self._store.set_needs_backup(game_title)

    def _start_worker(self, worker: QThread, signal: pyqtSignal, job: str):
        """Connect signals, track, and start a background worker."""
        self._busy[worker.game_title] = job
        worker.finished.connect(lambda *_: self._cleanup_worker(worker))  # Before `signal`: no longer busy
        worker.finished.connect(signal)
        self._workers.append(worker)
        worker.start()

    def restore_async(self, game_title: str, backup: Backup,
                      steam_id: int | None = None, name: str | None = None):
        """Restore the game's backup in the background. steam_id, name (games.tsv):
        to find the game's name in Ludusavi."""
        worker = _RestoreWorker(game_title, self._store, backup, steam_id, name)
        self._start_worker(worker, self.restore_finished, "restore")

    def backup_game_async(self, game_title: str, steam_id: int | None = None, name: str | None = None):
        """Back the game's saves up in the background: on success they are the backup.
        steam_id, name (games.tsv): to find the game's name in Ludusavi."""
        worker = _BackupWorker(game_title, self._store, steam_id, name)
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
