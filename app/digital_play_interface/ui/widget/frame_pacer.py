"""Keeps the window presenting frames at a fixed rate.

With VRR (FreeSync/Adaptive Sync), an idle fullscreen window makes the
compositor drop to the monitor's minimum refresh rate, and many panels
flicker in brightness when the rate swings. Repainting an invisible 1x1
pixel every frame keeps the refresh rate pinned at the screen's nominal rate.
"""

import logging

from PyQt6.QtCore import QElapsedTimer, Qt, QTimer
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QWidget

log = logging.getLogger("ui.frame_pacer")

DEFAULT_REFRESH_HZ = 60.0
SIZE = 4  # px


class FramePacer(QWidget):
    """Invisible 4x4 widget that forces a repaint every frame while running."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setFixedSize(SIZE, SIZE)
        self._odd = False
        self.move(0, 0)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._tick)
        self._clock = QElapsedTimer()
        self._period = 1000 / DEFAULT_REFRESH_HZ  # ms (fractional)
        self._ticks = 0

    def start(self):
        if self._timer.isActive():
            return
        screen = self.screen()
        hz = screen.refreshRate() if screen else 0
        if not hz or hz < 1:
            hz = DEFAULT_REFRESH_HZ
        # Whole-millisecond timers can't match 59.96 Hz (16 ms = 62.5 Hz beats against
        # the screen): each tick is scheduled against the exact period instead
        self._period = 1000 / hz
        self._ticks = 0
        self._clock.start()
        self._timer.start(max(1, round(self._period)))
        log.info("Frame pacer started at %.1f Hz", hz)

    def _tick(self):
        self.update()
        self._ticks += 1
        wait = self._ticks * self._period - self._clock.nsecsElapsed() / 1e6
        self._timer.start(max(1, round(wait)))

    def stop(self):
        if self._timer.isActive():
            self._timer.stop()
            log.info("Frame pacer stopped")

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    def paintEvent(self, event):
        # Damage whose pixels don't change can be dropped (by Qt or the compositor)
        # without presenting a frame: alternate between two alphas (1/255, 2/255:
        # invisible) so every frame really differs from the last
        self._odd = not self._odd
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(self.rect(), QColor(0, 0, 0, 2 if self._odd else 1))
