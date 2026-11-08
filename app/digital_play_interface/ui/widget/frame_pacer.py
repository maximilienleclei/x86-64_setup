"""Keeps the window presenting frames at a fixed rate.

With VRR (FreeSync/Adaptive Sync), an idle fullscreen window makes the
compositor drop to the monitor's minimum refresh rate, and many panels
flicker in brightness when the rate swings. Repainting an invisible 1x1
pixel every frame keeps the refresh rate pinned at the screen's nominal rate.
"""

import logging

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtWidgets import QWidget

log = logging.getLogger("ui.frame_pacer")

DEFAULT_REFRESH_HZ = 60.0


class FramePacer(QWidget):
    """Invisible 1x1 widget that forces a repaint every frame while running."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setFixedSize(1, 1)
        self.move(0, 0)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self.update)

    def start(self):
        if self._timer.isActive():
            return
        screen = self.screen()
        hz = screen.refreshRate() if screen else 0
        if not hz or hz < 1:
            hz = DEFAULT_REFRESH_HZ
        self._timer.setInterval(max(1, int(1000 / hz)))
        self._timer.start()
        log.info("Frame pacer started at %.1f Hz", hz)

    def stop(self):
        if self._timer.isActive():
            self._timer.stop()
            log.info("Frame pacer stopped")

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    def paintEvent(self, event):
        pass  # Damage alone is enough to make the compositor present a frame
