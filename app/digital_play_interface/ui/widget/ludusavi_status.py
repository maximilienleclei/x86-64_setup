"""Ludusavi save backup status indicator."""

from datetime import datetime
from enum import Enum, auto

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QLabel

from ..theme import TEXT_SECONDARY

MAX_HISTORY = 5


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
        self._history: list[tuple[str, str]] = []
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._update_display()

    def set_history(self, history: list[tuple[str, str]]):
        """Load history from storage. Entries are (iso_timestamp, status_text)."""
        self._history = history[-MAX_HISTORY:]
        self._update_display()

    def set_status(self, status: LudusaviStatus) -> str | None:
        """Update status. Returns status text if a new entry was added."""
        self._status = status
        _, text = STATUS_STYLES[status]
        added = None
        if not self._history or self._history[-1][1] != text:
            self._history.append((datetime.now().isoformat(), text))
            self._history = self._history[-MAX_HISTORY:]
            added = text
        self._update_display()
        return added

    def _format_timestamp(self, iso_ts: str) -> str:
        try:
            dt = datetime.fromisoformat(iso_ts)
            return dt.strftime("%b %d %H:%M")
        except (ValueError, TypeError):
            return iso_ts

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

        if self._history:
            tooltip_lines = [
                f"{self._format_timestamp(ts)}  {status}"
                for ts, status in reversed(self._history)
            ]
            self.setToolTip("\n".join(tooltip_lines))
        else:
            self.setToolTip("")

    def activate(self):
        """Trigger the status action (retry or conflict resolution)."""
        if self._status == LudusaviStatus.FAILED:
            self.retry_requested.emit()
        elif self._status == LudusaviStatus.CONFLICT:
            self.conflict_clicked.emit()

    def mousePressEvent(self, event):
        self.activate()
        super().mousePressEvent(event)
