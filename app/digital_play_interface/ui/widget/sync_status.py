"""Proton Drive sync status: the colour of the border around the backup table.

The saves backed up in that table live in Proton Drive. Green: synced, blue (pulsing):
syncing, yellow: paused, red: error, no border: Proton Drive not running (or
unknown). Hovering the table's header shows the status as text.
"""

import math

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from save.proton_drive import SyncStatus
from ..theme import SYNC_BLUE
from .info_table import CORNER_RADIUS

# None: no border
STATUS_COLORS = {
    SyncStatus.OK: "#2e7d32",       # Green - synced (the Play button's green)
    SyncStatus.SYNC: SYNC_BLUE,     # Blue - syncing
    SyncStatus.PAUSED: "#a8860b",   # Yellow - paused
    SyncStatus.ERROR: "#b03a2e",    # Red - error
    SyncStatus.OFFLINE: None,       # Proton Drive not running
    SyncStatus.UNKNOWN: None,       # Unknown
}

STATUS_TOOLTIPS = {
    SyncStatus.OK: "Proton Drive: Synced",
    SyncStatus.SYNC: "Proton Drive: Syncing...",
    SyncStatus.PAUSED: "Proton Drive: Paused",
    SyncStatus.ERROR: "Proton Drive: Sync Error",
    SyncStatus.OFFLINE: "Proton Drive: Not running",
    SyncStatus.UNKNOWN: "Proton Drive: Unknown",
}

BORDER_PIXELS = 1  # At the 1280x720 layout, stretched with the page
PULSE_INTERVAL_MS = 50
PULSE_MIN = 0.35  # Opacity of the colour at the bottom of a pulse


class SyncBorder(QWidget):
    """Laid over a table (same size, mouse passes through): a rounded border in
    the Proton Drive status colour. The table keeps it sized (place())."""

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
        return STATUS_TOOLTIPS.get(self._status, "Proton Drive")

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
            # Drawn in screen pixels: ScaledHost stretches the page (1.5x at 1080p),
            # which would make a 1px line 1.5px wide at half-pixel positions: one
            # sharp pixel on some sides, a pixel and a half on others. So the
            # border's outer edges go on whole screen pixels (inside the table,
            # which may itself start half-way into a pixel), its width staying in
            # proportion to the screen (1.5px at 1080p: a full pixel and a
            # half-blended one inside it, the same on every side; 2px at 1440p).
            device = p.deviceTransform()
            scale = min(abs(device.m11()), abs(device.m22()))
            width = max(1.0, BORDER_PIXELS * scale)
            r = device.mapRect(QRectF(self.rect()))
            left, top = math.ceil(r.left() - 0.01), math.ceil(r.top() - 0.01)
            right, bottom = math.floor(r.right() + 0.01), math.floor(r.bottom() + 0.01)
            p.setWorldTransform(device.inverted()[0])  # World coordinates = screen pixels
            p.setPen(QPen(color, width))
            p.setBrush(Qt.BrushStyle.NoBrush)
            half = width / 2
            p.drawRoundedRect(QRectF(left + half, top + half,
                                     right - left - width, bottom - top - width),
                              CORNER_RADIUS * abs(device.m11()), CORNER_RADIUS * abs(device.m22()))
