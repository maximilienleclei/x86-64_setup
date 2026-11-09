"""Ludusavi save backup status section (current status + history)."""

from datetime import datetime
from enum import Enum, auto

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QTableWidgetItem

from ..theme import TEXT, TEXT_SECONDARY
from .info_table import InfoTable
from .dropbox_status import DropboxHeader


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


class BackupSection(InfoTable):
    """Save backup table, same format as the rank table (header, rows, scrolling).

    Header: "Date" | "Backup", the whole row coloured by Dropbox's sync status (dropbox_status.py).
    Rows: the full status history, newest first. The current status is the top
    row ("Now") when it isn't already the latest history entry; "No backup" is
    never a row (no backup: just the header).
    Information only: a save conflict is resolved when pressing Play; a failed
    backup is retried after the game is next played.
    """

    def __init__(self, parent=None):
        super().__init__(["Date", "Backup"], [86, 106], parent)
        # Dropbox sync status: the colour of the whole header row
        self.dropbox_header = DropboxHeader(self)
        self.setHorizontalHeader(self.dropbox_header)
        self._setup_header()
        self._status = LudusaviStatus.NO_BACKUP
        self._history: list[tuple[str, str]] = []
        self._update_display()

    def set_history(self, history: list[tuple[str, str]]):
        """Load history from storage. Entries are (iso_timestamp, status_text), oldest first."""
        self._history = list(history)
        self._update_display()

    def set_status(self, status: LudusaviStatus) -> str | None:
        """Update status. Returns status text if a new history entry was added."""
        self._status = status
        _, text = STATUS_STYLES[status]
        added = None
        # "No backup" is a state, not an event worth listing in the history
        if status != LudusaviStatus.NO_BACKUP and (not self._history or self._history[-1][1] != text):
            self._history.append((datetime.now().isoformat(), text))
            added = text
        self._update_display()
        return added

    @staticmethod
    def _format_timestamp(iso_ts: str) -> str:
        try:
            return datetime.fromisoformat(iso_ts).strftime("%b %d %H:%M")
        except (ValueError, TypeError):
            return iso_ts

    def _update_display(self):
        _, current = STATUS_STYLES[self._status]
        rows = [(self._format_timestamp(ts), text) for ts, text in reversed(self._history)]
        if self._status != LudusaviStatus.NO_BACKUP and (not rows or rows[0][1] != current):
            rows.insert(0, ("Now", current))

        status_colors = {t: c for c, t in STATUS_STYLES.values()}
        self.setRowCount(len(rows))
        for row, (when, text) in enumerate(rows):
            when_item = QTableWidgetItem(when)
            when_item.setForeground(QColor(TEXT_SECONDARY))
            when_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setItem(row, 0, when_item)
            status_item = QTableWidgetItem(f"● {text}")
            status_item.setForeground(QColor(status_colors.get(text, TEXT)))
            self.setItem(row, 1, status_item)
        self._update_height()
