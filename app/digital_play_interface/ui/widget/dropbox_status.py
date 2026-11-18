"""Dropbox sync status: the colour of the border around the backup table.

The saves backed up in that table live in Dropbox. Green: synced, blue (pulsing):
syncing, yellow: paused, red: error, no border: Dropbox not running (or
unknown). Hovering the table's header shows the status as text.
"""

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from save.dropbox import SyncStatus
from ..theme import SYNC_BLUE
from .info_table import CORNER_RADIUS

# None: no border
STATUS_COLORS = {
    SyncStatus.OK: "#2e7d32",       # Green - synced (the Play button's green)
    SyncStatus.SYNC: SYNC_BLUE,     # Blue - syncing
    SyncStatus.PAUSED: "#a8860b",   # Yellow - paused
    SyncStatus.ERROR: "#b03a2e",    # Red - error
    SyncStatus.OFFLINE: None,       # Dropbox not running
    SyncStatus.UNKNOWN: None,       # Unknown
}

STATUS_TOOLTIPS = {
    SyncStatus.OK: "Dropbox: Synced",
    SyncStatus.SYNC: "Dropbox: Syncing...",
    SyncStatus.PAUSED: "Dropbox: Paused",
    SyncStatus.ERROR: "Dropbox: Sync Error",
    SyncStatus.OFFLINE: "Dropbox: Not running",
    SyncStatus.UNKNOWN: "Dropbox: Unknown",
}

BORDER_PIXELS = 1  # Physical pixels: a hairline at any screen scale
PULSE_INTERVAL_MS = 50
PULSE_MIN = 0.35  # Opacity of the colour at the bottom of a pulse


class DropboxBorder(QWidget):
    """Laid over a table (same size, mouse passes through): a rounded border in
    the Dropbox status colour. The table keeps it sized (place())."""

    def __init__(self, table: QWidget):
        super().__init__(table)
        self._table = table
        self._status = SyncStatus.OFFLINE
        self._pulse_opacity = 1.0
        self._pulse_direction = -1
        self._pulse_timer_id = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.place()

    @property
    def status(self) -> SyncStatus:
        return self._status

    def tooltip(self) -> str:
        return STATUS_TOOLTIPS.get(self._status, "Dropbox")

    def color(self) -> QColor | None:
        """Current border colour (None: no border)."""
        css = STATUS_COLORS.get(self._status)
        if not css:
            return None
        color = QColor(css)
        color.setAlphaF(self._pulse_opacity if self._status == SyncStatus.SYNC else 1.0)
        return color

    def place(self):
        self.setGeometry(self._table.rect())
        self.raise_()

    def set_status(self, status: SyncStatus):
        if status == self._status:
            return
        self._status = status
        if status == SyncStatus.SYNC and self._pulse_timer_id is None:
            self._pulse_timer_id = self.startTimer(PULSE_INTERVAL_MS)
        elif status != SyncStatus.SYNC and self._pulse_timer_id is not None:
            self.killTimer(self._pulse_timer_id)
            self._pulse_timer_id = None
            self._pulse_opacity = 1.0
        self.update()

    def timerEvent(self, event):
        if event.timerId() != self._pulse_timer_id:
            return super().timerEvent(event)
        # Pulse between PULSE_MIN and full colour while syncing
        self._pulse_opacity += self._pulse_direction * 0.05
        if self._pulse_opacity <= PULSE_MIN:
            self._pulse_opacity, self._pulse_direction = PULSE_MIN, 1
        elif self._pulse_opacity >= 1.0:
            self._pulse_opacity, self._pulse_direction = 1.0, -1
        self.update()

    def paintEvent(self, event):
        color = self.color()
        if color is None:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            width = BORDER_PIXELS / self.devicePixelRatioF()  # Logical width of one screen pixel
            p.setPen(QPen(color, width))
            p.setBrush(Qt.BrushStyle.NoBrush)
            half = width / 2
            p.drawRoundedRect(QRectF(self.rect()).adjusted(half, half, -half, -half),
                              CORNER_RADIUS, CORNER_RADIUS)
