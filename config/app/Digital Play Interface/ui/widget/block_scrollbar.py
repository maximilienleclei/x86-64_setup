"""The game list's scrollbar, as falling blocks: its track an empty well (a faint grid of squares),
its handle a stack of bevelled squares, as many as its length holds (the more games, the fewer),
coloured four by four like the pieces of a falling-block game, no colour twice.

A QScrollBar (its own position, length and dragging: the style's), only drawn differently, in whole
screen pixels (the interface is drawn stretched by ScaledHost, by a factor that isn't a whole number
in most windows: every square the same size, sharp).
"""

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QScrollBar, QStyle, QStyleOptionSlider

MARGIN = 2  # Between the bar's edges and the squares (layout px)
BEVEL = 0.18  # A square's lit and shaded edges, as a fraction of its side
WELL = QColor(255, 255, 255, 16)  # The grid's lines
# The pieces' colours, four squares each, none twice: each piece's hue the golden angle on from the one
# before (any two far apart however many), the first cyan
FIRST_HUE = 0.525
GOLDEN = 0.381966  # 1 - 1/phi, of a turn
SATURATION, VALUE = 0.85, 0.92
HOVER_LIGHTER = 120  # The handle under the mouse or being dragged: this much lighter (%)


def piece_color(n: int) -> QColor:
    """The nth piece's colour (from 0)."""
    return QColor.fromHsvF((FIRST_HUE + n * GOLDEN) % 1.0, SATURATION, VALUE)


class BlockScrollBar(QScrollBar):
    def __init__(self, orientation=Qt.Orientation.Vertical, parent=None):
        super().__init__(orientation, parent)
        self.setMouseTracking(True)
        self._hover = False  # The mouse over the handle

    def _slider(self) -> QRectF:
        option = QStyleOptionSlider()
        self.initStyleOption(option)
        return QRectF(self.style().subControlRect(
            QStyle.ComplexControl.CC_ScrollBar, option, QStyle.SubControl.SC_ScrollBarSlider, self))

    def paintEvent(self, event):
        with QPainter(self) as p:
            transform = p.deviceTransform()
            inverse, invertible = transform.inverted()
            if not invertible:
                return
            # Everything in screen pixels: one square's side, the column's left edge
            side = max(2, round((self.width() - 2 * MARGIN) * transform.m11()))
            left = round(transform.map(QPointF(MARGIN, 0)).x())
            top = round(transform.map(QPointF(0, 0)).y())
            bottom = round(transform.map(QPointF(0, self.height())).y())
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            p.setWorldTransform(inverse, True)  # From here, screen pixels (map back what the transform does)
            # The well
            p.setPen(WELL)
            y = top
            while y + side <= bottom:
                p.drawRect(left, y, side - 1, side - 1)
                y += side
            # The piece: as many squares as the handle's length holds, from its top
            slider = transform.mapRect(self._slider())
            count = max(1, round(slider.height() / side))
            first = round(slider.top())
            first = min(max(first, top), max(top, bottom - count * side))
            lit = self.isSliderDown() or self._hover
            bevel = max(1, round(side * BEVEL))
            p.setPen(Qt.PenStyle.NoPen)
            for i in range(count):
                color = piece_color(i // 4)
                if lit:
                    color = color.lighter(HOVER_LIGHTER)
                x, y = left, first + i * side
                p.fillRect(x, y, side, side, color)
                p.fillRect(x, y, side, bevel, color.lighter(160))  # Lit top
                p.fillRect(x, y, bevel, side, color.lighter(140))  # Lit left
                p.fillRect(x, y + side - bevel, side, bevel, color.darker(180))  # Shaded bottom
                p.fillRect(x + side - bevel, y, bevel, side, color.darker(150))  # Shaded right

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        hover = self._slider().contains(event.position())
        if hover != self._hover:
            self._hover = hover
            self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._hover = False
        self.update()
