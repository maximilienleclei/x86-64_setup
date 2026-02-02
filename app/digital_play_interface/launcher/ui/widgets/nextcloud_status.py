"""Nextcloud sync status indicator widget."""

from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QPainter, QColor, QBrush, QFont, QPen
from PyQt6.QtWidgets import QWidget

from ...core.integrations import SyncStatus


# Status colors
STATUS_COLORS = {
    SyncStatus.OK: "#4CAF50",       # Green - synced
    SyncStatus.SYNC: "#2196F3",     # Blue - syncing
    SyncStatus.PAUSED: "#FF9800",   # Orange - paused
    SyncStatus.ERROR: "#F44336",    # Red - error
    SyncStatus.OFFLINE: "#9E9E9E",  # Grey - offline
    SyncStatus.UNKNOWN: "#9E9E9E",  # Grey - unknown
}

STATUS_TOOLTIPS = {
    SyncStatus.OK: "Nextcloud: Synced",
    SyncStatus.SYNC: "Nextcloud: Syncing...",
    SyncStatus.PAUSED: "Nextcloud: Paused",
    SyncStatus.ERROR: "Nextcloud: Sync Error",
    SyncStatus.OFFLINE: "Nextcloud: Offline",
    SyncStatus.UNKNOWN: "Nextcloud: Unknown",
}

# Indicator dimensions
INDICATOR_SIZE = 10
TEXT_COLOR = "#c7d5e0"
BG_COLOR = "rgba(0, 0, 0, 0.6)"


class NextcloudStatusIndicator(QWidget):
    """Indicator showing Nextcloud sync status with label."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._status = SyncStatus.UNKNOWN
        self._pulse_opacity = 1.0
        self._pulse_direction = -1
        self._animation_timer_id = None

        self.setFixedSize(88, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

    def set_status(self, status: SyncStatus):
        """Update the displayed status."""
        if status == self._status:
            return  # No change, skip update

        old_status = self._status
        self._status = status
        self.setToolTip(STATUS_TOOLTIPS.get(status, "Nextcloud"))

        # Start/stop pulse animation for syncing state
        if status == SyncStatus.SYNC and old_status != SyncStatus.SYNC:
            self._start_pulse_animation()
        elif status != SyncStatus.SYNC and old_status == SyncStatus.SYNC:
            self._stop_pulse_animation()

        self.update()

    def _start_pulse_animation(self):
        """Start pulsing animation for sync state."""
        if self._animation_timer_id is None:
            self._animation_timer_id = self.startTimer(50)  # 20 FPS

    def _stop_pulse_animation(self):
        """Stop pulsing animation."""
        if self._animation_timer_id is not None:
            self.killTimer(self._animation_timer_id)
            self._animation_timer_id = None
            self._pulse_opacity = 1.0

    def timerEvent(self, event):
        """Handle animation timer."""
        if event.timerId() == self._animation_timer_id:
            # Pulse between 0.3 and 1.0 opacity
            self._pulse_opacity += self._pulse_direction * 0.05
            if self._pulse_opacity <= 0.3:
                self._pulse_opacity = 0.3
                self._pulse_direction = 1
            elif self._pulse_opacity >= 1.0:
                self._pulse_opacity = 1.0
                self._pulse_direction = -1
            self.update()

    def paintEvent(self, event):
        """Draw the status indicator with label."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Draw background
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(0, 0, 0, 153)))  # 60% opacity black
        painter.drawRoundedRect(self.rect(), 4, 4)

        # Get color for current status
        color = QColor(STATUS_COLORS.get(self._status, "#9E9E9E"))

        # Apply pulse opacity for syncing state
        if self._status == SyncStatus.SYNC:
            color.setAlphaF(self._pulse_opacity)

        # Draw status circle on the left
        painter.setBrush(QBrush(color))
        circle_x = 8
        circle_y = (self.height() - INDICATOR_SIZE) // 2
        painter.drawEllipse(circle_x, circle_y, INDICATOR_SIZE, INDICATOR_SIZE)

        # Draw "Nextcloud" text
        painter.setPen(QPen(QColor(TEXT_COLOR)))
        font = QFont()
        font.setPointSize(9)
        painter.setFont(font)
        text_x = circle_x + INDICATOR_SIZE + 6
        painter.drawText(text_x, 0, self.width() - text_x, self.height(),
                        Qt.AlignmentFlag.AlignVCenter, "Nextcloud")

    def sizeHint(self):
        return QSize(88, 24)
