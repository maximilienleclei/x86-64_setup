"""Dropbox sync status, shown in the backup table's header ("Backup ● Dropbox").

The saves backed up in that table live in Dropbox, so the header names where
they're synced and whether that's working: the dot is coloured by the Dropbox
status and pulses while syncing; hovering it shows the status as text.
"""

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QBrush, QColor, QFontMetrics, QPainter
from PyQt6.QtWidgets import QHeaderView

from save.dropbox import SyncStatus

STATUS_COLORS = {
    SyncStatus.OK: "#4CAF50",       # Green - synced
    SyncStatus.SYNC: "#2196F3",     # Blue - syncing
    SyncStatus.PAUSED: "#FF9800",   # Orange - paused
    SyncStatus.ERROR: "#F44336",    # Red - error
    SyncStatus.OFFLINE: "#9E9E9E",  # Grey - offline
    SyncStatus.UNKNOWN: "#9E9E9E",  # Grey - unknown
}

STATUS_TOOLTIPS = {
    SyncStatus.OK: "Dropbox: Synced",
    SyncStatus.SYNC: "Dropbox: Syncing...",
    SyncStatus.PAUSED: "Dropbox: Paused",
    SyncStatus.ERROR: "Dropbox: Sync Error",
    SyncStatus.OFFLINE: "Dropbox: Offline",
    SyncStatus.UNKNOWN: "Dropbox: Unknown",
}

DOT_SIZE = 8
PULSE_INTERVAL_MS = 50


class DropboxHeader(QHeaderView):
    """Horizontal header whose `section` is drawn as "<label> ● Dropbox"."""

    def __init__(self, section: int, label: str, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._section = section
        self._label = label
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
        # Pulse between 0.3 and 1.0 opacity while syncing
        self._pulse_opacity += self._pulse_direction * 0.05
        if self._pulse_opacity <= 0.3:
            self._pulse_opacity, self._pulse_direction = 0.3, 1
        elif self._pulse_opacity >= 1.0:
            self._pulse_opacity, self._pulse_direction = 1.0, -1
        self.viewport().update()

    def paintSection(self, painter: QPainter, rect: QRect, index: int):
        super().paintSection(painter, rect, index)  # Background (this section's text is empty)
        if index != self._section:
            return
        painter.save()
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        label, dropbox, gap = f"{self._label} ", " Dropbox", 4
        width = metrics.horizontalAdvance(label) + DOT_SIZE + gap + metrics.horizontalAdvance(dropbox)
        x = rect.left() + max(0, (rect.width() - width) // 2)

        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(QRect(x, rect.top(), rect.width(), rect.height()),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
        x += metrics.horizontalAdvance(label)

        color = QColor(STATUS_COLORS.get(self._status, "#9E9E9E"))
        if self._status == SyncStatus.SYNC:
            color.setAlphaF(self._pulse_opacity)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(color))
        painter.drawEllipse(x, rect.center().y() - DOT_SIZE // 2 + 1, DOT_SIZE, DOT_SIZE)
        x += DOT_SIZE + gap

        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(QRect(x, rect.top(), rect.right() - x, rect.height()),
                         Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, dropbox.strip())
        painter.restore()
