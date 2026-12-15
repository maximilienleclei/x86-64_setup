"""The backup table: a game's saves, what is happening to them and what was done.

One look for both kinds of game: date | what | machine, the "what" coloured by
the state of the saves:
  green  up to date (Synced; a RetroArch file Proton Drive isn't moving)
  teal   up to date, brought from another machine (Restored): between the green and the cyan
  pink   leaving this machine (Playing, Backing up..., Uploading...; a file being sent)
  cyan   coming to this machine (Downloading..., Restoring...; a file being brought)
  red    Failed
The machine is whose saves they were; not shown for what is only ever this machine's (Synced, Playing...).
"""

from datetime import datetime
from enum import Enum, auto

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QTableWidgetItem

from ..theme import TEXT, TEXT_SECONDARY
from .info_table import InfoTable
from .sync_status import SyncBorder

GREEN = "#27AE60"
TEAL = "#25BBA0"
PINK = "#F062B0"
CYAN = "#22C7E0"
RED = "#E74C3C"


class LudusaviStatus(Enum):
    """What is happening to a Windows game's saves now (the table's top row), or an
    event of its history."""
    # Events: the history's rows
    SYNCED = auto()       # This machine's saves backed up and uploaded
    RESTORED = auto()     # Another machine's backup restored here
    FAILED = auto()
    # In progress: the top row, while it lasts
    PLAYING = auto()      # Backed up as it's played
    BACKING_UP = auto()   # Ludusavi copying the saves into Proton Drive's folder
    UPLOADING = auto()    # Proton Drive sending them
    LOCAL_NEWER = auto()  # Played here, not backed up yet (its backup failed)
    DOWNLOADING = auto()  # Another machine's newer backup, Proton Drive bringing it
    RESTORING = auto()    # Ludusavi copying it into the game's prefix


STATUS_STYLES = {
    LudusaviStatus.SYNCED: (GREEN, "Synced"),
    LudusaviStatus.RESTORED: (TEAL, "Restored"),
    LudusaviStatus.FAILED: (RED, "Failed"),
    LudusaviStatus.PLAYING: (PINK, "Playing"),
    LudusaviStatus.BACKING_UP: (PINK, "Backing up..."),
    LudusaviStatus.UPLOADING: (PINK, "Uploading..."),
    LudusaviStatus.LOCAL_NEWER: (PINK, "Not backed up"),
    LudusaviStatus.DOWNLOADING: (CYAN, "Downloading..."),
    LudusaviStatus.RESTORING: (CYAN, "Restoring..."),
}
# Only ever about this machine's own saves: its name isn't shown (the others say whose saves they were)
_OWN = {STATUS_STYLES[s][1] for s in (LudusaviStatus.SYNCED, LudusaviStatus.PLAYING, LudusaviStatus.BACKING_UP,
                                      LudusaviStatus.UPLOADING, LudusaviStatus.LOCAL_NEWER)}
_EVENT_COLORS = {text: color for color, text in STATUS_STYLES.values()}


class BackupSection(InfoTable):
    """Save backup table, same format as the rank table: it reaches down to the
    bottom, its rows sharing the whole height (closer together when many), never
    scrolling, never focused nor lit (information only).

    Columns: date | what | machine (whose saves). Border: Proton Drive's sync
    status colour (sync_status.py).
    Windows games: what is happening now as the top row ("Now", set_live), while it
    lasts; then the history's events, newest first (set_history).
    RetroArch games: every change of their save files, newest first, by which machine
    (set_retroarch_files: save/retroarch.py's history()), a file's newest coloured by
    what Proton Drive is doing with it (set_transfers).
    Nothing to show: one blank row. At most MAX_ROWS.
    """

    HIGHLIGHT = False
    FILL = True
    MAX_ROWS = 15  # As many as the rank table can have: fit at 720p

    def __init__(self, parent=None):
        super().__init__([86, 104, 54], parent)  # Date, what, machine ("desktop", "macbook": 46px, and Qt's margins)
        self.sync_border = SyncBorder(self)  # Proton Drive sync status
        self.viewport().setToolTip(self.sync_border.tooltip())
        self._live: tuple[LudusaviStatus, str] | None = None  # (status, machine)
        self._history: list[tuple[str, str, str]] = []  # (iso time, event, machine)
        self._files = None  # RetroArch's (None: a Windows game's table)
        self._uploads: frozenset[str] = frozenset()  # Paths of files being sent / brought
        self._downloads: frozenset[str] = frozenset()
        self._update_display()

    # --- Windows games ---

    def set_history(self, history: list[tuple[str, str, str]]):
        """The events: (iso_timestamp, event, machine), any order."""
        self._files = None
        self._history = sorted(history)
        self._update_display()

    def set_live(self, status: LudusaviStatus | None, machine: str = ""):
        """What is happening now (None: nothing), machine: whose saves."""
        self._live = (status, machine) if status is not None else None
        self._update_display()

    # --- RetroArch games ---

    def set_retroarch_loading(self):
        self._files = []
        self._set_rows([("", "Loading saves…", TEXT_SECONDARY, "", "RetroArch saves in Proton Drive")])

    def set_retroarch_files(self, files):
        """The files' changes (save/retroarch.py's history()), newest first; full paths on hover.
        None: they couldn't be read."""
        if files is None:
            self._files = []
            self._set_rows([("", "Unavailable", TEXT_SECONDARY, "", "Could not read RetroArch saves")])
            return
        self._files = files
        self._update_display()

    def set_transfers(self, uploads: frozenset[str], downloads: frozenset[str]):
        """The files (absolute paths) Proton Drive is sending and bringing now."""
        if (uploads, downloads) != (self._uploads, self._downloads):
            self._uploads, self._downloads = uploads, downloads
            if self._files:
                self._update_display()

    def _file_color(self, path) -> str:
        path = str(path)
        return PINK if path in self._uploads else CYAN if path in self._downloads else GREEN

    # --- Rows ---

    def _update_display(self):
        if self._files is None:
            rows = [(self._format_timestamp(ts), text, _EVENT_COLORS.get(text, TEXT), "" if text in _OWN else machine, "")
                    for ts, text, machine in reversed(self._history)]
            if self._live:
                status, machine = self._live
                color, text = STATUS_STYLES[status]
                rows.insert(0, ("Now", text, color, "" if text in _OWN else machine, ""))
        elif not self._files:
            rows = []
        else:
            rows, seen = [], set()
            for f in self._files:  # Its newest change is the file as it is: the one Proton Drive moves
                color = GREEN if f.path in seen else self._file_color(f.path)
                seen.add(f.path)
                rows.append((datetime.fromtimestamp(f.modified).strftime("%b %d %H:%M"), f.label,
                             color, f.machine or "?", str(f.path)))
        if not rows:
            self.clearContents()
            self.set_empty_row()
            self.rows_changed()
            return
        self._set_rows(rows[:self.MAX_ROWS])

    def _set_rows(self, rows):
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
                elif column == 2:
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.setItem(row, column, item)
        self.rows_changed()

    @staticmethod
    def _format_timestamp(iso_ts: str) -> str:
        try:
            return datetime.fromisoformat(iso_ts).strftime("%b %d %H:%M")
        except (ValueError, TypeError):
            return iso_ts

    def set_sync_status(self, status):
        self.sync_border.set_status(status)
        self.viewport().setToolTip(self.sync_border.tooltip())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.sync_border.place()
