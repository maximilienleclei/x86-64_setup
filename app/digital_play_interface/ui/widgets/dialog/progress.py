"""Progress dialog for Ludusavi backup/restore operations."""

import logging
from enum import Enum

from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog, QVBoxLayout, QLabel, QPushButton, QProgressBar, QHBoxLayout,
)

from saves import ludusavi
from ...theme import BACKGROUND, BACKGROUND_LIGHT, TEXT, TEXT_SECONDARY

log = logging.getLogger(__name__)


class OperationType(Enum):
    """Type of Ludusavi operation."""

    BACKUP_GAME = "backup_game"
    BACKUP_ALL = "backup_all"
    RESTORE_GAME = "restore_game"
    RESTORE_ALL = "restore_all"


class LudusaviWorker(QThread):
    """Worker thread for running Ludusavi operations."""

    progress = pyqtSignal(str)  # Current game being processed
    finished = pyqtSignal(ludusavi.OperationResult)

    def __init__(
        self,
        operation: OperationType,
        game_title: str | None = None,
        skip_games: list[str] | None = None,
        pre_operation: callable = None,
    ):
        super().__init__()
        self.operation = operation
        self.game_title = game_title
        self.skip_games = skip_games or []
        self.pre_operation = pre_operation
        self._cancelled = False

    def cancel(self):
        """Request cancellation of the operation."""
        self._cancelled = True

    def run(self):
        """Run the Ludusavi operation."""
        try:
            if self.pre_operation:
                self.pre_operation()

            if self.operation == OperationType.BACKUP_GAME:
                self.progress.emit(self.game_title or "Unknown")
                result = ludusavi.backup_game(self.game_title or "")
            elif self.operation == OperationType.BACKUP_ALL:
                self.progress.emit("Scanning games...")
                result = ludusavi.backup_all()
            elif self.operation == OperationType.RESTORE_GAME:
                self.progress.emit(self.game_title or "Unknown")
                result = ludusavi.restore_game(self.game_title or "")
            elif self.operation == OperationType.RESTORE_ALL:
                self.progress.emit("Scanning backups...")
                # Filter out skip_games
                games = None
                if self.skip_games:
                    # For restore_all with skip_games, we'd need to list games first
                    # For now, just call restore_all
                    pass
                result = ludusavi.restore_all(games=games)
            else:
                result = ludusavi.OperationResult(
                    success=False, error_message="Unknown operation"
                )

            if not self._cancelled:
                self.finished.emit(result)

        except Exception as e:
            log.exception(f"Ludusavi operation failed: {e}")
            if not self._cancelled:
                self.finished.emit(
                    ludusavi.OperationResult(success=False, error_message=str(e))
                )


class ProgressDialog(QDialog):
    """Modal dialog showing progress of backup/restore operations."""

    operation_finished = pyqtSignal(ludusavi.OperationResult)

    def __init__(
        self,
        operation: OperationType,
        game_title: str | None = None,
        allow_skip: bool = False,
        skip_games: list[str] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.operation = operation
        self.game_title = game_title
        self.allow_skip = allow_skip
        self.skip_games = skip_games or []
        self._worker: LudusaviWorker | None = None
        self._result: ludusavi.OperationResult | None = None

        self.setWindowTitle(self._get_title())
        self.setModal(True)
        self.setMinimumWidth(400)
        self.setMinimumHeight(150)
        self.setWindowFlag(Qt.WindowType.WindowCloseButtonHint, False)

        self._setup_ui()
        self._apply_style()

    def _get_title(self) -> str:
        """Get dialog title based on operation type."""
        if self.operation in (OperationType.BACKUP_GAME, OperationType.BACKUP_ALL):
            return "Backing Up Saves"
        return "Restoring Saves"

    def _get_operation_label(self) -> str:
        """Get operation description label."""
        if self.operation == OperationType.BACKUP_GAME:
            return f"Backing up saves for {self.game_title}"
        elif self.operation == OperationType.BACKUP_ALL:
            return "Backing up all game saves"
        elif self.operation == OperationType.RESTORE_GAME:
            return f"Restoring saves for {self.game_title}"
        return "Restoring all game saves"

    def _setup_ui(self):
        """Set up the dialog UI."""
        layout = QVBoxLayout(self)
        layout.setSpacing(16)
        layout.setContentsMargins(24, 24, 24, 24)

        # Operation label
        self.operation_label = QLabel(self._get_operation_label())
        self.operation_label.setStyleSheet(f"""
            font-size: 14px;
            font-weight: bold;
            color: {TEXT};
        """)
        layout.addWidget(self.operation_label)

        # Progress bar (indeterminate)
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 0)  # Indeterminate
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setStyleSheet(f"""
            QProgressBar {{
                background-color: {BACKGROUND_LIGHT};
                border: none;
                border-radius: 4px;
                height: 8px;
            }}
            QProgressBar::chunk {{
                background-color: #4a9eff;
                border-radius: 4px;
            }}
        """)
        layout.addWidget(self.progress_bar)

        # Current game label
        self.current_game_label = QLabel("Initializing...")
        self.current_game_label.setStyleSheet(f"""
            font-size: 12px;
            color: {TEXT_SECONDARY};
        """)
        layout.addWidget(self.current_game_label)

        # Button row
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        if self.allow_skip:
            self.skip_btn = QPushButton("Skip")
            self.skip_btn.setStyleSheet(f"""
                QPushButton {{
                    background-color: {BACKGROUND_LIGHT};
                    color: {TEXT};
                    border: none;
                    border-radius: 4px;
                    padding: 8px 20px;
                }}
                QPushButton:hover {{
                    background-color: #3d3d3d;
                }}
            """)
            self.skip_btn.clicked.connect(self._on_skip)
            btn_layout.addWidget(self.skip_btn)

        layout.addLayout(btn_layout)

    def _apply_style(self):
        """Apply dark theme styling."""
        self.setStyleSheet(f"""
            QDialog {{
                background-color: {BACKGROUND};
                color: {TEXT};
            }}
        """)

    def start(self):
        """Start the operation in a background thread."""
        self._worker = LudusaviWorker(
            self.operation,
            self.game_title,
            self.skip_games,
        )
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.start()

    def _on_progress(self, game: str):
        """Handle progress update from worker."""
        self.current_game_label.setText(f"Processing: {game}")

    def _on_finished(self, result: ludusavi.OperationResult):
        """Handle operation completion."""
        self._result = result
        self.operation_finished.emit(result)
        self.accept()

    def _on_skip(self):
        """Handle skip button click."""
        if self._worker:
            self._worker.cancel()
        self._result = ludusavi.OperationResult(
            success=True,
            error_message="Skipped by user",
        )
        self.reject()

    def get_result(self) -> ludusavi.OperationResult | None:
        """Get the operation result after dialog closes."""
        return self._result

    def closeEvent(self, event):
        """Handle dialog close - wait for worker to finish."""
        if self._worker and self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(1000)
        super().closeEvent(event)

    def exec(self) -> int:
        """Show dialog and run operation."""
        self.start()
        return super().exec()
