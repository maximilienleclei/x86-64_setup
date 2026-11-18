"""Keeps the window presenting frames at a fixed rate.

With VRR (FreeSync/Adaptive Sync), an idle fullscreen window makes the
compositor drop to the monitor's minimum refresh rate, and many panels
flicker in brightness when the rate swings. Repainting an invisible 1x1
pixel every frame keeps the refresh rate pinned at the screen's nominal rate.
"""

import logging

from PyQt6.QtCore import QElapsedTimer, Qt, QTimer
from PyQt6.QtWidgets import QWidget

from .scaled_host import host_window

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
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._tick)
        self._clock = QElapsedTimer()
        self._hz = 0.0
        self._ticks = 0  # Since the clock was (re)started

    def _refresh_hz(self) -> float:
        screen = host_window(self).screen()
        hz = screen.refreshRate() if screen else 0
        return hz if hz >= 1 else DEFAULT_REFRESH_HZ

    def start(self):
        if self._timer.isActive():
            return
        self._hz = 0.0  # Read at the first tick
        self._tick()

    def stop(self):
        if self._timer.isActive():
            self._timer.stop()
            log.info("Frame pacer stopped")

    def _tick(self):
        # The screen is read on every tick (of the real window: the pacer, inside the
        # scaled scene, keeps reporting the screen it started on): the window may
        # be on a 180 Hz monitor, or be dragged to another one
        hz = self._refresh_hz()
        if hz != self._hz:
            self._hz = hz
            self._ticks = 0
            self._clock.start()
            log.info("Frame pacer at %.1f Hz", hz)
        self.update()
        # Scheduled against the exact period: whole milliseconds alone can't match
        # 59.96 or 180 Hz, and the beat against the screen makes the rate swing
        self._ticks += 1
        due = self._ticks * 1000 / hz - self._clock.nsecsElapsed() / 1e6
        self._timer.start(max(1, round(due)))

    @property
    def running(self) -> bool:
        return self._timer.isActive()

    def paintEvent(self, event):
        pass  # Damage alone is enough to make the compositor present a frame
