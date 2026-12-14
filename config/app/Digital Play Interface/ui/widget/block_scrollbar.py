"""The game list's scrollbar, as falling blocks: its track an empty well (a faint grid three squares
wide), its handle a stack of tetrominoes in their usual colours, the seven pieces mixed at random and
fitted together with no gap, as many rows as its length holds (the more games, the fewer), a multiple
of four (three columns of pieces of four squares: only then can they fill it).

A QScrollBar (its own position, length and dragging: the style's), only drawn differently, in whole
screen pixels (the interface is drawn stretched by ScaledHost, by a factor that isn't a whole number
in most windows: every square the same size, sharp).
"""

import random
from functools import cache

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QScrollBar, QStyle, QStyleOptionSlider

COLUMNS = 3
WIDTH = 10  # The bar's (layout px): squares of 2.67 (4 screen px in a 1920-wide window)
MARGIN = 1  # Between the bar's edges and the squares (layout px)
BEVEL = 0.18  # A square's lit and shaded edges, as a fraction of its side
WELL = QColor(255, 255, 255, 16)  # The grid's lines
HOVER_LIGHTER = 120  # The handle under the mouse or being dragged: this much lighter (%)

# The seven pieces, each as its squares (row, column), and its usual colour
PIECES = {
    "I": ((0, 0), (0, 1), (0, 2), (0, 3)),
    "O": ((0, 0), (0, 1), (1, 0), (1, 1)),
    "T": ((0, 0), (0, 1), (0, 2), (1, 1)),
    "S": ((0, 1), (0, 2), (1, 0), (1, 1)),
    "Z": ((0, 0), (0, 1), (1, 1), (1, 2)),
    "J": ((0, 0), (1, 0), (1, 1), (1, 2)),
    "L": ((0, 2), (1, 0), (1, 1), (1, 2)),
}
COLORS = {
    "I": QColor("#00f0f0"), "O": QColor("#f0f000"), "T": QColor("#a000f0"), "S": QColor("#00f000"),
    "Z": QColor("#f00000"), "J": QColor("#0000f0"), "L": QColor("#f0a000"),
}
CANDIDATES = 12  # Stacks tried for one length, until one has all seven kinds: the one with the most is kept
BUDGET = 4000  # Pieces tried for one stack before it gives up on its rule (no two of a kind touching)


def _turns(squares) -> list[tuple[tuple[int, int], ...]]:
    """A piece's distinct turns, each sorted (its first square: its top row's leftmost)."""
    turns = set()
    for _ in range(4):
        top, left = min(r for r, _ in squares), min(c for _, c in squares)
        turns.add(tuple(sorted((r - top, c - left) for r, c in squares)))
        squares = [(c, -r) for r, c in squares]
    return sorted(turns)


TURNS = {kind: _turns(squares) for kind, squares in PIECES.items()}


def _stack(rows: int, rng: random.Random, apart: bool) -> list[list[str]] | None:
    """rows x COLUMNS squares filled with pieces (their kinds), chosen at random; apart: no two of a
    kind touching. None if apart and BUDGET runs out."""
    grid: list[list[str | None]] = [[None] * COLUMNS for _ in range(rows)]
    budget = [BUDGET if apart else float("inf")]

    def fits(cells, kind) -> bool:
        if not all(0 <= r < rows and 0 <= c < COLUMNS and grid[r][c] is None for r, c in cells):
            return False
        return not apart or all(
            not (0 <= r + dr < rows and 0 <= c + dc < COLUMNS) or grid[r + dr][c + dc] != kind
            for r, c in cells for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)))

    def fill(start: int) -> bool:
        # The first empty square (row by row): some piece's first square must go there
        empty = next(((i // COLUMNS, i % COLUMNS) for i in range(start, rows * COLUMNS)
                      if grid[i // COLUMNS][i % COLUMNS] is None), None)
        if empty is None:
            return True
        kinds = list(TURNS)
        rng.shuffle(kinds)
        for kind in kinds:
            for turn in TURNS[kind]:
                budget[0] -= 1
                if budget[0] < 0:
                    return False
                first_r, first_c = turn[0]
                cells = [(empty[0] + r - first_r, empty[1] + c - first_c) for r, c in turn]
                if fits(cells, kind):
                    for r, c in cells:
                        grid[r][c] = kind
                    if fill(empty[0] * COLUMNS + empty[1] + 1):
                        return True
                    for r, c in cells:
                        grid[r][c] = None
        return False

    return grid if fill(0) else None  # type: ignore[return-value]


@cache
def stack(rows: int) -> tuple[tuple[str, ...], ...]:
    """The handle's pieces for a length of rows (a multiple of 4): each square's kind, row by row.
    The same for the same length (it changes only when the length does, not while scrolling)."""
    rng = random.Random(rows)
    best, kinds = None, 0
    for _ in range(CANDIDATES):  # Until one has all seven
        tried = _stack(rows, rng, apart=True)
        if tried and len({k for row in tried for k in row}) > kinds:
            best, kinds = tried, len({k for row in tried for k in row})
            if kinds == len(PIECES):
                break
    if best is None:  # (Never seen: fitting them with no rule always works)
        best = _stack(rows, rng, apart=False)
    return tuple(tuple(row) for row in best)


class BlockScrollBar(QScrollBar):
    def __init__(self, orientation=Qt.Orientation.Vertical, parent=None):
        super().__init__(orientation, parent)
        self.setMouseTracking(True)
        self.setFixedWidth(WIDTH)
        self._hover = False  # The mouse over the handle

    def sizeHint(self) -> QSize:
        return QSize(WIDTH, super().sizeHint().height())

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
            # Everything in screen pixels: one square's side, the columns' left edge (centred)
            room = round((self.width() - 2 * MARGIN) * transform.m11())
            side = max(2, room // COLUMNS)
            left = round(transform.map(QPointF(MARGIN, 0)).x()) + (room - COLUMNS * side) // 2
            top = round(transform.map(QPointF(0, 0)).y())
            bottom = round(transform.map(QPointF(0, self.height())).y())
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            p.setWorldTransform(inverse, True)  # From here, screen pixels (map back what the transform does)
            # The well
            p.setPen(WELL)
            y = top
            while y + side <= bottom:
                for column in range(COLUMNS):
                    p.drawRect(left + column * side, y, side - 1, side - 1)
                y += side
            # The pieces: as many rows as the handle's length holds (a multiple of 4), from its top
            slider = transform.mapRect(self._slider())
            fits = (bottom - top) // side // 4 * 4
            rows = min(max(4, round(slider.height() / side / 4) * 4), max(4, fits))
            first = round(slider.top())
            first = min(max(first, top), max(top, bottom - rows * side))
            lit = self.isSliderDown() or self._hover
            bevel = max(1, round(side * BEVEL))
            p.setPen(Qt.PenStyle.NoPen)
            for r, row in enumerate(stack(rows)):
                for column, kind in enumerate(row):
                    color = COLORS[kind]
                    if lit:
                        color = color.lighter(HOVER_LIGHTER)
                    x, y = left + column * side, first + r * side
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
