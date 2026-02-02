"""Ludusavi backup status indicator widget."""

import math
import time
from enum import Enum, auto

from PyQt6.QtCore import Qt, QSize, pyqtSignal, QTimer
from PyQt6.QtGui import QPainter, QColor, QBrush, QFont, QPen
from PyQt6.QtWidgets import QWidget


class LudusaviStatus(Enum):
    """Ludusavi backup status states."""
    NO_BACKUP = auto()    # No backup exists for this game (grey)
    SYNCED = auto()       # Local matches backup (green)
    BACKUP_NEWER = auto() # Backup is ahead (yellow)
    LOCAL_NEWER = auto()  # Local is ahead (yellow-green)
    CONFLICT = auto()     # Divergence, needs resolution (orange)
    BACKING_UP = auto()   # Backup in progress (light blue)
    RESTORING = auto()    # Restore in progress (dark blue)
    FAILED = auto()       # Operation failed (red, clickable)


# Status colors
STATUS_COLORS = {
    LudusaviStatus.NO_BACKUP: "#9E9E9E",    # Grey
    LudusaviStatus.SYNCED: "#4CAF50",       # Green
    LudusaviStatus.BACKUP_NEWER: "#FFB347", # Orange-yellow
    LudusaviStatus.LOCAL_NEWER: "#bfff1b",  # Yellow-green
    LudusaviStatus.CONFLICT: "#FF9800",     # Orange
    LudusaviStatus.BACKING_UP: "#90CAF9",   # Very light blue
    LudusaviStatus.RESTORING: "#7B1FA2",    # Dark purple
    LudusaviStatus.FAILED: "#F44336",       # Red
}

STATUS_TOOLTIPS = {
    LudusaviStatus.NO_BACKUP: "No save backup for this game",
    LudusaviStatus.SYNCED: "Save files synced with backup",
    LudusaviStatus.BACKUP_NEWER: "Newer backup available - restoring...",
    LudusaviStatus.LOCAL_NEWER: "Local saves ahead - backing up...",
    LudusaviStatus.CONFLICT: "Save conflict detected - click to resolve",
    LudusaviStatus.BACKING_UP: "Backing up save files...",
    LudusaviStatus.RESTORING: "Restoring save files...",
    LudusaviStatus.FAILED: "Operation failed - click to retry",
}

# Short labels shown on the indicator
STATUS_LABELS = {
    LudusaviStatus.NO_BACKUP: "No backup",
    LudusaviStatus.SYNCED: "Synced",
    LudusaviStatus.BACKUP_NEWER: "Backup newer",
    LudusaviStatus.LOCAL_NEWER: "Local newer",
    LudusaviStatus.CONFLICT: "Conflict!",
    LudusaviStatus.BACKING_UP: "Backing up...",
    LudusaviStatus.RESTORING: "Restoring...",
    LudusaviStatus.FAILED: "Failed",
}

# Indicator dimensions
INDICATOR_SIZE = 10
TEXT_COLOR = "#c7d5e0"


class LudusaviStatusIndicator(QWidget):
    """Indicator showing Ludusavi backup status with label."""

    retry_requested = pyqtSignal()      # Emitted when clicked in failed state
    conflict_clicked = pyqtSignal()     # Emitted when clicked in conflict state

    def __init__(self, parent=None):
        super().__init__(parent)
        self._status = LudusaviStatus.NO_BACKUP
        self._animation_start_time: float | None = None
        self._animation_timer = QTimer(self)
        self._animation_timer.timeout.connect(self._on_animation_tick)

        self.setFixedHeight(24)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)
        self._update_size()

    def set_status(self, status: LudusaviStatus):
        """Update the displayed status."""
        if status == self._status:
            return

        old_status = self._status
        self._status = status
        self.setToolTip(STATUS_TOOLTIPS.get(status, "Ludusavi"))

        # Start/stop pulse animation for backup/restore states
        pulse_states = (LudusaviStatus.BACKING_UP, LudusaviStatus.RESTORING)
        if status in pulse_states and old_status not in pulse_states:
            self._start_pulse_animation()
        elif status not in pulse_states and old_status in pulse_states:
            self._stop_pulse_animation()

        self._update_size()
        self.update()

    def _update_size(self):
        """Update widget size based on current status label."""
        from PyQt6.QtGui import QFontMetrics
        label = STATUS_LABELS.get(self._status, "Saves")
        font = QFont()
        font.setPointSize(9)
        fm = QFontMetrics(font)
        text_width = fm.horizontalAdvance(label)
        # circle (8 padding + 10 size + 6 gap) + text + 8 right padding
        total_width = 8 + INDICATOR_SIZE + 6 + text_width + 8
        self.setFixedWidth(total_width)

    def status(self) -> LudusaviStatus:
        """Get current status."""
        return self._status

    def _start_pulse_animation(self):
        """Start pulsing animation for backup state."""
        if not self._animation_timer.isActive():
            self._animation_start_time = time.perf_counter()
            self._animation_timer.start(16)  # ~60fps

    def _stop_pulse_animation(self):
        """Stop pulsing animation."""
        self._animation_timer.stop()
        self._animation_start_time = None

    def _get_pulse_opacity(self) -> float:
        """Calculate current pulse opacity based on elapsed time."""
        if self._animation_start_time is None:
            return 1.0
        # Use sine wave for smooth pulsing, starts at 1.0 and fades down
        # Period of ~700ms for a nice pulse speed
        elapsed = time.perf_counter() - self._animation_start_time
        # Phase shift by +π/2 so it starts at 1.0 and goes down
        sine_val = math.sin(elapsed * 9.0 + math.pi / 2)
        return 0.5 + 0.5 * sine_val  # Range: 0.0 to 1.0

    def _on_animation_tick(self):
        """Handle animation timer tick."""
        self.update()

    def mousePressEvent(self, event):
        """Handle click - retry if failed, show dialog if conflict."""
        if self._status == LudusaviStatus.FAILED:
            self.retry_requested.emit()
        elif self._status == LudusaviStatus.CONFLICT:
            self.conflict_clicked.emit()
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

        # Apply pulse opacity for backup/restore states
        if self._status in (LudusaviStatus.BACKING_UP, LudusaviStatus.RESTORING):
            color.setAlphaF(self._get_pulse_opacity())

        # Draw status circle on the left
        painter.setBrush(QBrush(color))
        circle_x = 8
        circle_y = (self.height() - INDICATOR_SIZE) // 2
        painter.drawEllipse(circle_x, circle_y, INDICATOR_SIZE, INDICATOR_SIZE)

        # Draw status label text
        painter.setPen(QPen(QColor(TEXT_COLOR)))
        font = QFont()
        font.setPointSize(9)
        painter.setFont(font)
        text_x = circle_x + INDICATOR_SIZE + 6
        label = STATUS_LABELS.get(self._status, "Saves")
        painter.drawText(text_x, 0, self.width() - text_x, self.height(),
                        Qt.AlignmentFlag.AlignVCenter, label)

    def sizeHint(self):
        return QSize(self.width(), 24)
