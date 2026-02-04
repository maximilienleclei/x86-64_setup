"""Qt wrapper for save backup/restore - runs in background, emits signals."""

from PyQt6.QtCore import QObject, QThread, pyqtSignal

from saves.ludusavi import (
    is_available,
    backup_game,
    restore_game,
    backup_all,
    restore_all,
    has_local_changes,
    OperationResult,
)


class _BackupWorker(QThread):
    """Background worker for backup operations."""

    finished = pyqtSignal(str, object)  # game_title, OperationResult

    def __init__(self, game_title: str | None = None, backup_all: bool = False):
        super().__init__()
        self.game_title = game_title
        self.backup_all = backup_all

    def run(self):
        if self.backup_all:
            result = backup_all()
            self.finished.emit("__all__", result)
        elif self.game_title:
            result = backup_game(self.game_title)
            self.finished.emit(self.game_title, result)


class _RestoreWorker(QThread):
    """Background worker for restore operations."""

    finished = pyqtSignal(str, object)  # game_title, OperationResult

    def __init__(self, game_title: str | None = None, restore_all: bool = False):
        super().__init__()
        self.game_title = game_title
        self.restore_all = restore_all

    def run(self):
        if self.restore_all:
            result = restore_all()
            self.finished.emit("__all__", result)
        elif self.game_title:
            result = restore_game(self.game_title)
            self.finished.emit(self.game_title, result)


class SavesService(QObject):
    """Manages save backup/restore with Qt signals."""

    backup_finished = pyqtSignal(str, object)  # game_title, OperationResult
    restore_finished = pyqtSignal(str, object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._workers: list[QThread] = []

    @property
    def is_available(self) -> bool:
        return is_available()

    def check_local_changes(self, game_title: str) -> bool:
        """Check if game has local changes (synchronous)."""
        return has_local_changes(game_title)

    def backup_game_async(self, game_title: str):
        """Backup a game in background."""
        worker = _BackupWorker(game_title=game_title)
        worker.finished.connect(self.backup_finished)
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

    def backup_all_async(self):
        """Backup all games in background."""
        worker = _BackupWorker(backup_all=True)
        worker.finished.connect(self.backup_finished)
        worker.finished.connect(lambda: self._cleanup_worker(worker))
        self._workers.append(worker)
        worker.start()

    def restore_all_async(self):
        """Restore all games in background."""
        worker = _RestoreWorker(restore_all=True)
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
