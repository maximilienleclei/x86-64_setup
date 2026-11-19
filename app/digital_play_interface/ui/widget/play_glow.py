"""Animated highlight for the Play button while it has controller/keyboard focus:
a pulsing green glow around it and a light sheen sweeping across it (blue ones
while it reads Install: set_install()).

The glow is painted by a widget behind the button (_Halo), not a
QGraphicsDropShadowEffect: graphics effects break inside the scaled interface
(ScaledHost's graphics scene)."""

from PyQt6.QtCore import QEasingCurve, QEvent, QObject, QRectF, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QPushButton, QWidget

from ..theme import INSTALL_BUTTON_BLUE_HOVER, PLAY_BUTTON_GREEN_HOVER, set_style

GLOW_COLOR = (76, 255, 110)      # RGB of the glow
GLOW_PULSE_MS = 1400             # One breath in and out
GLOW_BLUR = (10, 26)             # Blur radius range
GLOW_ALPHA = (110, 230)          # Opacity range
SHEEN_CYCLE_MS = 2600            # Sweep + pause
SHEEN_SWEEP_PART = 0.45          # Fraction of the cycle spent sweeping
SHEEN_WIDTH = 0.22               # Half-width of the light band (fraction of button width)
SHEEN_LIGHT = "#8be08f"
BASE = PLAY_BUTTON_GREEN_HOVER
# The same, blue, while Play reads Install
INSTALL_GLOW_COLOR = (71, 191, 255)
INSTALL_SHEEN_LIGHT = "#8fd3ff"
INSTALL_BASE = INSTALL_BUTTON_BLUE_HOVER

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


def sheen_style(pos: float, base: str = BASE, light: str = SHEEN_LIGHT) -> str:
    """Button stylesheet with a light band centred at `pos` (0..1 = across the button;
    outside that range the band is partly or fully off the button)."""
    xs = sorted({min(1.0, max(0.0, x)) for x in (0.0, pos - SHEEN_WIDTH, pos, pos + SHEEN_WIDTH, 1.0)})
    intensity = [max(0.0, 1.0 - abs(x - pos) / SHEEN_WIDTH) for x in xs]
    if max(intensity) == 0.0:
        return _STYLE.format(bg=base)
    grad = ", ".join(f"stop:{x:.4f} {_mix(base, light, i)}" for x, i in zip(xs, intensity))
    return _STYLE.format(bg=f"qlineargradient(x1:0, y1:0, x2:1, y2:0, {grad})")


class _Halo(QWidget):
    """Soft glow around a button: rings fading outwards, painted just behind it."""

    MARGIN = GLOW_BLUR[1]

    def __init__(self, button: QPushButton):
        super().__init__(button.parentWidget())
        self._button = button
        self._radius = float(GLOW_BLUR[0])
        self._color = QColor(*GLOW_COLOR, GLOW_ALPHA[0])
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        button.installEventFilter(self)
        self._follow()
        self.show()

    def set_glow(self, radius: float, color: QColor):
        self._radius, self._color = radius, color
        self.update()

    def _follow(self):
        m = self.MARGIN
        self.setGeometry(self._button.geometry().adjusted(-m, -m, m, m))
        self.stackUnder(self._button)

    def eventFilter(self, obj, event):
        if obj is self._button and event.type() in (QEvent.Type.Move, QEvent.Type.Resize):
            self._follow()
        elif obj is self._button and event.type() == QEvent.Type.Hide:
            self.hide()
        elif obj is self._button and event.type() == QEvent.Type.Show:
            self.show()
            self._follow()
        return False

    def paintEvent(self, event):
        steps = max(1, int(self._radius))
        button = QRectF(self.MARGIN, self.MARGIN, self._button.width(), self._button.height())
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for i in range(steps, 0, -1):  # Outer (faint) to inner (strong) rings
                d = i * self._radius / steps
                fade = (1.0 - (i - 0.5) / steps) ** 2
                color = QColor(self._color)
                color.setAlphaF(self._color.alphaF() * fade)
                p.setPen(QPen(color, self._radius / steps + 0.5))
                p.drawRoundedRect(button.adjusted(-d, -d, d, d), 4 + d, 4 + d)


class PlayButtonGlow(QObject):
    def __init__(self, button: QPushButton):
        super().__init__(button)
        self._button = button
        self._effect: _Halo | None = None
        self._install = False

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

    def set_install(self, install: bool):
        """Blue (Play reads Install) or green."""
        if install == self._install:
            return
        self._install = install
        if self.active:
            self._on_pulse(self._pulse.currentValue() or 0.0)
            self._on_sheen(self._sheen.currentValue() if self._sheen.state() else -1.0)

    @property
    def active(self) -> bool:
        return self._effect is not None

    def start(self):
        if self.active:
            return
        self._effect = _Halo(self._button)
        self._on_pulse(0.0)
        self._on_sheen(-1.0)
        self._pulse.start()
        self._sheen.start()

    def stop(self):
        """Stop animating; the caller restores the button's normal style."""
        if not self.active:
            return
        self._pulse.stop()
        self._sheen.stop()
        self._button.removeEventFilter(self._effect)
        self._effect.hide()
        self._effect.deleteLater()
        self._effect = None

    def _on_pulse(self, t):
        if self._effect is None:
            return
        t = float(t)
        alpha = int(GLOW_ALPHA[0] + (GLOW_ALPHA[1] - GLOW_ALPHA[0]) * t)
        # A drop shadow's blur radius spreads about half as far visibly
        radius = (GLOW_BLUR[0] + (GLOW_BLUR[1] - GLOW_BLUR[0]) * t) / 2
        self._effect.set_glow(radius, QColor(*(INSTALL_GLOW_COLOR if self._install else GLOW_COLOR), alpha))

    def _on_sheen(self, pos):
        if self._effect is not None:
            colors = (INSTALL_BASE, INSTALL_SHEEN_LIGHT) if self._install else (BASE, SHEEN_LIGHT)
            set_style(self._button, sheen_style(float(pos), *colors))  # (The same during the pause between sweeps)
