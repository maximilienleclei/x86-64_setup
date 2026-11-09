"""Dropbox sync status: the backup table's whole header row is coloured by it.

The saves backed up in that table live in Dropbox. Green: synced, blue (pulsing):
syncing, yellow: paused, red: error, the header's normal grey: Dropbox not
running (or unknown). Hovering the header shows the status as text.
"""

from PyQt6.QtCore import QRect, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath
from PyQt6.QtWidgets import QHeaderView

from save.dropbox import SyncStatus
from ..theme import SYNC_BLUE, TEXT
from .info_table import CORNER_RADIUS, LIT, NORMAL

# Deep enough for the white header text; None: the header's normal grey
STATUS_COLORS = {
    SyncStatus.OK: "#2e7d32",       # Green - synced (the Play button's green)
    SyncStatus.SYNC: SYNC_BLUE,     # Blue - syncing
    SyncStatus.PAUSED: "#a8860b",   # Yellow - paused
    SyncStatus.ERROR: "#b03a2e",    # Red - error
    SyncStatus.OFFLINE: None,       # Grey - Dropbox not running
    SyncStatus.UNKNOWN: None,       # Grey - unknown
}

STATUS_TOOLTIPS = {
    SyncStatus.OK: "Dropbox: Synced",
    SyncStatus.SYNC: "Dropbox: Syncing...",
    SyncStatus.PAUSED: "Dropbox: Paused",
    SyncStatus.ERROR: "Dropbox: Sync Error",
    SyncStatus.OFFLINE: "Dropbox: Not running",
    SyncStatus.UNKNOWN: "Dropbox: Unknown",
}

PULSE_INTERVAL_MS = 50
PULSE_MIN = 0.35  # Opacity of the colour (over the normal grey) at the bottom of a pulse


def _rgba(css: str) -> QColor:
    """'rgba(64, 64, 64, 230)' -> QColor."""
    r, g, b, a = (int(v) for v in css[css.index("(") + 1:css.index(")")].split(","))
    return QColor(r, g, b, a)


class DropboxHeader(QHeaderView):
    """Horizontal header whose whole row takes the Dropbox status colour."""

    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._status = SyncStatus.OFFLINE
        self._pulse_opacity = 1.0
        self._pulse_direction = -1
        self._pulse_timer_id = None
        self.setToolTip(STATUS_TOOLTIPS[self._status])

    @property
    def status(self) -> SyncStatus:
        return self._status

    def set_status(self, status: SyncStatus):
        if status == self._status:
            return
        self._status = status
        self.setToolTip(STATUS_TOOLTIPS.get(status, "Dropbox"))
        if status == SyncStatus.SYNC and self._pulse_timer_id is None:
            self._pulse_timer_id = self.startTimer(PULSE_INTERVAL_MS)
        elif status != SyncStatus.SYNC and self._pulse_timer_id is not None:
            self.killTimer(self._pulse_timer_id)
            self._pulse_timer_id = None
            self._pulse_opacity = 1.0
        self.viewport().update()

    def timerEvent(self, event):
        if event.timerId() != self._pulse_timer_id:
            return super().timerEvent(event)
        # Pulse between PULSE_MIN and full colour while syncing
        self._pulse_opacity += self._pulse_direction * 0.05
        if self._pulse_opacity <= PULSE_MIN:
            self._pulse_opacity, self._pulse_direction = PULSE_MIN, 1
        elif self._pulse_opacity >= 1.0:
            self._pulse_opacity, self._pulse_direction = 1.0, -1
        self.viewport().update()

    def paintSection(self, painter: QPainter, rect: QRect, index: int):
        """The normal header background, the status colour over it, then the title.
        The row's top corners are rounded like the buttons (as in info_table)."""
        table = self.parentWidget()
        lit = getattr(table, "lit", False)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        row = QRectF(self.viewport().rect())
        path = QPainterPath()
        path.addRoundedRect(row.adjusted(0, 0, 0, CORNER_RADIUS), CORNER_RADIUS, CORNER_RADIUS)
        painter.setClipPath(path)
        painter.setClipRect(rect, Qt.ClipOperation.IntersectClip)

        painter.fillRect(rect, _rgba((LIT if lit else NORMAL)[0]))
        css = STATUS_COLORS.get(self._status)
        if css:
            color = QColor(css)
            if lit:
                color = color.lighter(120)
            color.setAlphaF(self._pulse_opacity if self._status == SyncStatus.SYNC else 1.0)
            painter.fillRect(rect, color)

        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(TEXT))
        text = self.model().headerData(index, self.orientation(), Qt.ItemDataRole.DisplayRole)
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(text or ""))
        painter.restore()
