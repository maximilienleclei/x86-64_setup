"""Ludusavi save backup status section (current status + history)."""

from datetime import datetime
from enum import Enum, auto

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QTableWidgetItem

from ..theme import TEXT, TEXT_SECONDARY
from .info_table import InfoTable
from .dropbox_status import DropboxBorder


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
    """Save backup table, same format as the rank table: it reaches down to the
    bottom, its rows sharing the whole height (closer together when many), never
    scrolling, never focused nor lit (information only).

    Columns: date | backup status. Border: Dropbox's sync status colour (dropbox_status.py).
    Rows: the status history, newest first (the MAX_ROWS latest). The current
    status is the top row ("Now") when it isn't already the latest history entry;
    "No backup" is never a row (no backup: one blank row).
    A save conflict is resolved when pressing Play; a failed backup is retried
    after the game is next played.
    """

    HIGHLIGHT = False
    FILL = True
    MAX_ROWS = 15  # As many as the rank table can have: fit at 720p

    def __init__(self, parent=None):
        super().__init__([86, 106], parent)
        self.dropbox_border = DropboxBorder(self)  # Dropbox sync status
        self.viewport().setToolTip(self.dropbox_border.tooltip())
        self._status = LudusaviStatus.NO_BACKUP
        self._history: list[tuple[str, str]] = []
        self._update_display()

    def set_retroarch_loading(self):
        self._history = []
        self._status = LudusaviStatus.NO_BACKUP
        self._set_file_rows([("", "Loading saves…", "RetroArch saves and states in Dropbox")])

    def set_retroarch_files(self, files):
        """Live files, not backup events; full filenames are available on hover."""
        if files is None:
            rows = [("", "Unavailable", "Could not read RetroArch saves and states")]
        elif not files:
            rows = [("", "No saves/states", "No matching per-ROM files in RetroArch's Dropbox folders. "
                     "Shared memory cards and emulator-internal saves are not listed.")]
        else:
            rows = [(datetime.fromtimestamp(f.modified).strftime("%b %d %H:%M"),
                     f.label, str(f.path)) for f in files[:self.MAX_ROWS]]
        self._set_file_rows(rows)

    def _set_file_rows(self, rows):
        self.setRowCount(len(rows))
        for row, (when, label, tooltip) in enumerate(rows):
            for column, text in enumerate((when, label)):
                item = QTableWidgetItem(text)
                item.setForeground(QColor(TEXT_SECONDARY if column == 0 else TEXT))
                item.setToolTip(tooltip)
                if column == 0:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.setItem(row, column, item)
        self.rows_changed()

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

        rows = rows[:self.MAX_ROWS]
        if not rows:
            self.clearContents()
            self.set_empty_row()
            self.rows_changed()
            return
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
        self.rows_changed()

    def set_dropbox_status(self, status):
        self.dropbox_border.set_status(status)
        self.viewport().setToolTip(self.dropbox_border.tooltip())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.dropbox_border.place()
