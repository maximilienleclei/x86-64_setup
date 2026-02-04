"""Ludusavi save backup status indicator."""

from enum import Enum, auto

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QLabel

from ..theme import TEXT, TEXT_SECONDARY


class LudusaviStatus(Enum):
    """Save backup status states."""
    NO_BACKUP = auto()
    SYNCED = auto()
    LOCAL_NEWER = auto()
    BACKUP_NEWER = auto()
    CONFLICT = auto()
    BACKING_UP = auto()
    RESTORING = auto()
    FAILED = auto()


STATUS_STYLES = {
    LudusaviStatus.NO_BACKUP: (TEXT_SECONDARY, "No backup"),
    LudusaviStatus.SYNCED: ("#27AE60", "Synced"),
    LudusaviStatus.LOCAL_NEWER: ("#F39C12", "Local newer"),
    LudusaviStatus.BACKUP_NEWER: ("#3498DB", "Backup newer"),
    LudusaviStatus.CONFLICT: ("#E74C3C", "Conflict"),
    LudusaviStatus.BACKING_UP: ("#F39C12", "Backing up..."),
    LudusaviStatus.RESTORING: ("#3498DB", "Restoring..."),
    LudusaviStatus.FAILED: ("#E74C3C", "Failed"),
}


class LudusaviStatusIndicator(QLabel):
    """Shows save backup status with colored text."""

    retry_requested = pyqtSignal()
    conflict_clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._status = LudusaviStatus.NO_BACKUP
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_display()

    def set_status(self, status: LudusaviStatus):
        self._status = status
        self._update_display()

    def _update_display(self):
        color, text = STATUS_STYLES[self._status]
        self.setText(f"● {text}")
        self.setStyleSheet(f"""
            QLabel {{
                color: {color};
                font-size: 11px;
                padding: 4px 8px;
                background-color: rgba(0, 0, 0, 0.3);
                border-radius: 4px;
            }}
        """)

    def mousePressEvent(self, event):
        if self._status == LudusaviStatus.FAILED:
            self.retry_requested.emit()
        elif self._status == LudusaviStatus.CONFLICT:
            self.conflict_clicked.emit()
        super().mousePressEvent(event)
