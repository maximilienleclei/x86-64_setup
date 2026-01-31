"""Ludusavi backup status indicator widget."""

from enum import Enum, auto

from PyQt6.QtCore import Qt, QSize, pyqtSignal
from PyQt6.QtGui import QPainter, QColor, QBrush, QFont, QPen
from PyQt6.QtWidgets import QWidget


class LudusaviStatus(Enum):
    """Ludusavi backup status states."""
    UNKNOWN = auto()      # Not yet checked
    SYNCED = auto()       # Local matches backup (green)
    BACKUP_NEWER = auto() # Backup has newer data (orange)
    BACKING_UP = auto()   # Backup in progress (blue)
    FAILED = auto()       # Backup failed (red, clickable)


# Status colors
STATUS_COLORS = {
    LudusaviStatus.UNKNOWN: "#9E9E9E",      # Grey
    LudusaviStatus.SYNCED: "#4CAF50",       # Green
    LudusaviStatus.BACKUP_NEWER: "#FF9800", # Orange
    LudusaviStatus.BACKING_UP: "#2196F3",   # Blue
    LudusaviStatus.FAILED: "#F44336",       # Red
}

STATUS_TOOLTIPS = {
    LudusaviStatus.UNKNOWN: "Ludusavi: Unknown status",
    LudusaviStatus.SYNCED: "Ludusavi: Saves synced",
    LudusaviStatus.BACKUP_NEWER: "Ludusavi: Backup is newer than local",
    LudusaviStatus.BACKING_UP: "Ludusavi: Backing up...",
    LudusaviStatus.FAILED: "Ludusavi: Backup failed - click to retry",
}

# Indicator dimensions
INDICATOR_SIZE = 10
TEXT_COLOR = "#c7d5e0"


class LudusaviStatusIndicator(QWidget):
    """Indicator showing Ludusavi backup status with label."""

    retry_requested = pyqtSignal()  # Emitted when clicked in failed state

    def __init__(self, parent=None):
        super().__init__(parent)
        self._status = LudusaviStatus.UNKNOWN
        self._pulse_opacity = 1.0
        self._pulse_direction = -1
        self._animation_timer_id = None

        self.setFixedSize(88, 24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

    def set_status(self, status: LudusaviStatus):
        """Update the displayed status."""
        if status == self._status:
            return

        old_status = self._status
        self._status = status
        self.setToolTip(STATUS_TOOLTIPS.get(status, "Ludusavi"))

        # Start/stop pulse animation for backing up state
        if status == LudusaviStatus.BACKING_UP and old_status != LudusaviStatus.BACKING_UP:
            self._start_pulse_animation()
        elif status != LudusaviStatus.BACKING_UP and old_status == LudusaviStatus.BACKING_UP:
            self._stop_pulse_animation()

        self.update()

    def status(self) -> LudusaviStatus:
        """Get current status."""
        return self._status

    def _start_pulse_animation(self):
        """Start pulsing animation for backup state."""
        if self._animation_timer_id is None:
            self._animation_timer_id = self.startTimer(50)

    def _stop_pulse_animation(self):
        """Stop pulsing animation."""
        if self._animation_timer_id is not None:
            self.killTimer(self._animation_timer_id)
            self._animation_timer_id = None
            self._pulse_opacity = 1.0

    def timerEvent(self, event):
        """Handle animation timer."""
        if event.timerId() == self._animation_timer_id:
            self._pulse_opacity += self._pulse_direction * 0.05
            if self._pulse_opacity <= 0.3:
                self._pulse_opacity = 0.3
                self._pulse_direction = 1
            elif self._pulse_opacity >= 1.0:
                self._pulse_opacity = 1.0
                self._pulse_direction = -1
            self.update()

    def mousePressEvent(self, event):
        """Handle click - retry if in failed state."""
        if self._status == LudusaviStatus.FAILED:
            self.retry_requested.emit()
        super().mousePressEvent(event)

    def paintEvent(self, event):
        """Draw the status indicator with label."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Draw background
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(QColor(0, 0, 0, 153)))
        painter.drawRoundedRect(self.rect(), 4, 4)

        # Get color for current status
        color = QColor(STATUS_COLORS.get(self._status, "#9E9E9E"))

        # Apply pulse opacity for backing up state
        if self._status == LudusaviStatus.BACKING_UP:
            color.setAlphaF(self._pulse_opacity)

        # Draw status circle on the left
        painter.setBrush(QBrush(color))
        circle_x = 8
        circle_y = (self.height() - INDICATOR_SIZE) // 2
        painter.drawEllipse(circle_x, circle_y, INDICATOR_SIZE, INDICATOR_SIZE)

        # Draw "Ludusavi" text
        painter.setPen(QPen(QColor(TEXT_COLOR)))
        font = QFont()
        font.setPointSize(9)
        painter.setFont(font)
        text_x = circle_x + INDICATOR_SIZE + 6
        painter.drawText(text_x, 0, self.width() - text_x, self.height(),
                        Qt.AlignmentFlag.AlignVCenter, "Ludusavi")

    def sizeHint(self):
        return QSize(88, 24)
