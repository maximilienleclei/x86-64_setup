"""Animated highlight for the Play button while it has controller/keyboard focus:
a pulsing green glow around it and a light sheen sweeping across it."""

from PyQt6.QtCore import QEasingCurve, QObject, QVariantAnimation
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QGraphicsDropShadowEffect, QPushButton

from ..theme import PLAY_BUTTON_GREEN_HOVER

GLOW_COLOR = (76, 255, 110)      # RGB of the glow
GLOW_PULSE_MS = 1400             # One breath in and out
GLOW_BLUR = (10, 26)             # Blur radius range
GLOW_ALPHA = (110, 230)          # Opacity range
SHEEN_CYCLE_MS = 2600            # Sweep + pause
SHEEN_SWEEP_PART = 0.45          # Fraction of the cycle spent sweeping
SHEEN_WIDTH = 0.22               # Half-width of the light band (fraction of button width)
SHEEN_LIGHT = "#8be08f"
BASE = PLAY_BUTTON_GREEN_HOVER

_STYLE = """
    QPushButton {{
        background-color: {bg};
        color: white; border: none; border-radius: 4px;
        padding: 6px 12px; font-size: 11px; font-weight: bold;
    }}
"""


def _mix(a: str, b: str, t: float) -> str:
    ca, cb = QColor(a), QColor(b)
    return QColor(
        round(ca.red() + (cb.red() - ca.red()) * t),
        round(ca.green() + (cb.green() - ca.green()) * t),
        round(ca.blue() + (cb.blue() - ca.blue()) * t),
    ).name()


def sheen_style(pos: float) -> str:
    """Button stylesheet with a light band centred at `pos` (0..1 = across the button;
    outside that range the band is partly or fully off the button)."""
    xs = sorted({min(1.0, max(0.0, x)) for x in (0.0, pos - SHEEN_WIDTH, pos, pos + SHEEN_WIDTH, 1.0)})
    intensity = [max(0.0, 1.0 - abs(x - pos) / SHEEN_WIDTH) for x in xs]
    if max(intensity) == 0.0:
        return _STYLE.format(bg=BASE)
    grad = ", ".join(f"stop:{x:.4f} {_mix(BASE, SHEEN_LIGHT, i)}" for x, i in zip(xs, intensity))
    return _STYLE.format(bg=f"qlineargradient(x1:0, y1:0, x2:1, y2:0, {grad})")


class PlayButtonGlow(QObject):
    def __init__(self, button: QPushButton):
        super().__init__(button)
        self._button = button
        self._effect: QGraphicsDropShadowEffect | None = None

        self._pulse = QVariantAnimation(self)
        self._pulse.setDuration(GLOW_PULSE_MS)
        self._pulse.setStartValue(0.0)
        self._pulse.setKeyValueAt(0.5, 1.0)
        self._pulse.setEndValue(0.0)
        self._pulse.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._pulse.setLoopCount(-1)
        self._pulse.valueChanged.connect(self._on_pulse)

        self._sheen = QVariantAnimation(self)
        self._sheen.setDuration(SHEEN_CYCLE_MS)
        start, end = -SHEEN_WIDTH, 1.0 + SHEEN_WIDTH
        self._sheen.setStartValue(start)
        self._sheen.setKeyValueAt(SHEEN_SWEEP_PART, end)
        self._sheen.setEndValue(end)  # Pause off the button until the next sweep
        self._sheen.setLoopCount(-1)
        self._sheen.valueChanged.connect(self._on_sheen)

    @property
    def active(self) -> bool:
        return self._effect is not None

    def start(self):
        if self.active:
            return
        self._effect = QGraphicsDropShadowEffect(self._button)
        self._effect.setOffset(0, 0)
        self._button.setGraphicsEffect(self._effect)
        self._on_pulse(0.0)
        self._button.setStyleSheet(sheen_style(-1.0))
        self._pulse.start()
        self._sheen.start()

    def stop(self):
        """Stop animating; the caller restores the button's normal style."""
        if not self.active:
            return
        self._pulse.stop()
        self._sheen.stop()
        self._button.setGraphicsEffect(None)  # Deletes the effect
        self._effect = None

    def _on_pulse(self, t):
        if self._effect is None:
            return
        t = float(t)
        self._effect.setBlurRadius(GLOW_BLUR[0] + (GLOW_BLUR[1] - GLOW_BLUR[0]) * t)
        alpha = int(GLOW_ALPHA[0] + (GLOW_ALPHA[1] - GLOW_ALPHA[0]) * t)
        self._effect.setColor(QColor(*GLOW_COLOR, alpha))

    def _on_sheen(self, pos):
        if self._effect is not None:
            self._button.setStyleSheet(sheen_style(float(pos)))
