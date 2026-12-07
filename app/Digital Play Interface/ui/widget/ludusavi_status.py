"""Ludusavi save backup status section (current status + history)."""

from datetime import datetime
from enum import Enum, auto

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QTableWidgetItem

from ..theme import TEXT, TEXT_SECONDARY
from .info_table import InfoTable
from .sync_status import SyncBorder


class LudusaviStatus(Enum):
    """Save backup status states."""
    NO_BACKUP = auto()
    SYNCED = auto()
    LOCAL_NEWER = auto()
    BACKUP_NEWER = auto()
    BACKING_UP = auto()
    RESTORING = auto()
    FAILED = auto()


STATUS_STYLES = {
    LudusaviStatus.NO_BACKUP: (TEXT_SECONDARY, "No backup"),
    LudusaviStatus.SYNCED: ("#27AE60", "Synced"),
    LudusaviStatus.LOCAL_NEWER: ("#F39C12", "Local newer"),
    LudusaviStatus.BACKUP_NEWER: ("#3498DB", "Backup newer"),
    LudusaviStatus.BACKING_UP: ("#F39C12", "Backing up..."),
    LudusaviStatus.RESTORING: ("#3498DB", "Restoring..."),
    LudusaviStatus.FAILED: ("#E74C3C", "Failed"),
}


SAVE_COLOR = "#27AE60"   # A RetroArch game's save (as "Synced")
STATE_COLOR = "#3498DB"  # A state


def _file_color(label: str) -> str:
    if label.endswith("(bak)"):
        return TEXT_SECONDARY
    return SAVE_COLOR if label.startswith("Save") else STATE_COLOR


class BackupSection(InfoTable):
    """Save backup table, same format as the rank table: it reaches down to the
    bottom, its rows sharing the whole height (closer together when many), never
    scrolling, never focused nor lit (information only).

    Columns: date | ● what | machine (whose saves: the backup's on a restore). Border:
    Proton Drive's sync status colour (sync_status.py). RetroArch games: their save
    and state files in the same columns (set_retroarch_files).
    Rows: the status history, newest first (the MAX_ROWS latest). The current
    status is the top row ("Now") when it isn't already the latest history entry;
    "No backup" is never a row (no backup: one blank row).
    The newest backup wins (save/backup.py); a failed backup is retried after
    the game is next played.
    """

    HIGHLIGHT = False
    FILL = True
    MAX_ROWS = 15  # As many as the rank table can have: fit at 720p

    def __init__(self, parent=None):
        super().__init__([86, 106, 62], parent)
        self.sync_border = SyncBorder(self)  # Proton Drive sync status
        self.viewport().setToolTip(self.sync_border.tooltip())
        self._status = LudusaviStatus.NO_BACKUP
        self._history: list[tuple[str, str, str]] = []  # (iso time, status text, machine)
        self._machine = ""  # The current status's
        self._update_display()

    def set_retroarch_loading(self):
        self._history = []
        self._status = LudusaviStatus.NO_BACKUP
        self._set_file_rows([("", "Loading saves…", TEXT_SECONDARY, "", "RetroArch saves and states in Proton Drive")])

    def set_retroarch_files(self, files):
        """Live files, not backup events; full filenames are available on hover."""
        if files is None:
            rows = [("", "Unavailable", TEXT_SECONDARY, "", "Could not read RetroArch saves and states")]
        elif not files:  # As with no backup: one blank row
            self.clearContents()
            self.set_empty_row()
            self.rows_changed()
            return
        else:
            rows = [(datetime.fromtimestamp(f.modified).strftime("%b %d %H:%M"), f"● {f.label}",
                     _file_color(f.label), f.machine, str(f.path)) for f in files[:self.MAX_ROWS]]
        self._set_file_rows(rows)

    def _set_file_rows(self, rows):
        """rows: (when, text, text colour, machine, tooltip)."""
        self.setRowCount(len(rows))
        for row, (when, text, color, machine, tooltip) in enumerate(rows):
            for column, (cell, cell_color) in enumerate(((when, TEXT_SECONDARY), (text, color),
                                                          (machine, TEXT_SECONDARY))):
                item = QTableWidgetItem(cell)
                item.setForeground(QColor(cell_color))
                if tooltip:
                    item.setToolTip(tooltip)
                if column == 0:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.setItem(row, column, item)
        self.rows_changed()

    def set_history(self, history: list[tuple[str, str, str]]):
        """Load history from storage. Entries are (iso_timestamp, status_text, machine), oldest first."""
        self._history = list(history)
        self._update_display()

    def set_status(self, status: LudusaviStatus, machine: str = "") -> str | None:
        """Update status (machine: whose saves it's about). Returns status text if a new
        history entry was added."""
        self._status = status
        self._machine = machine
        _, text = STATUS_STYLES[status]
        added = None
        # "No backup" is a state, not an event worth listing in the history
        if status != LudusaviStatus.NO_BACKUP and (not self._history or self._history[-1][1:] != (text, machine)):
            self._history.append((datetime.now().isoformat(), text, machine))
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
        rows = [(self._format_timestamp(ts), text, machine) for ts, text, machine in reversed(self._history)]
        if self._status != LudusaviStatus.NO_BACKUP and (not rows or rows[0][1:] != (current, self._machine)):
            rows.insert(0, ("Now", current, self._machine))

        rows = rows[:self.MAX_ROWS]
        if not rows:
            self.clearContents()
            self.set_empty_row()
            self.rows_changed()
            return
        status_colors = {t: c for c, t in STATUS_STYLES.values()}
        self._set_file_rows([(when, f"● {text}", status_colors.get(text, TEXT), machine, "")
                             for when, text, machine in rows])

    def set_sync_status(self, status):
        self.sync_border.set_status(status)
        self.viewport().setToolTip(self.sync_border.tooltip())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_border.place()
