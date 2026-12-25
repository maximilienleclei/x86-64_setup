"""The controllers connected, P1, P2, ... in a line from the Play button's left edge to the right, and over each
the glyph of the button its player last pressed, popping up and fading away over FADE_MS.

Fed by the controller reader (ui/input/gamepad.py, through NavigationManager): set_players() with who is connected,
press() for each press, walk() for a player's d-pad or left stick. Painted (no graphics effect: they break in the
scaled interface), and ticking only while a glyph is fading. Each label is its player's colour (ControllerStage).

Only P1 moves through the interface (gamepad.NAVIGATING_PLAYERS); the others walk their label about the page
(ControllerStage: its place in the row is left empty meanwhile, its glyph pops up over it there). The order is the
reader's: a controller connecting is the next player, the combo makes one P1 (its label, walking, runs back).
"""

from PyQt6.QtCore import QElapsedTimer, QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

from ..input.gamepad import KIND_NINTENDO, KIND_PLAYSTATION
from ..theme import FONT_FAMILY
from .controller_stage import LABEL_HEIGHT, LABEL_WIDTH, ControllerStage, paint_label

SPACING = 6  # Between two labels
GLYPH = 22  # A glyph's size at rest
GLYPH_GAP = 4  # Between a glyph and its label
GAP_ABOVE_PLAY = 4  # Between the labels and the Play button
MARGIN = 42  # Each side of the labels: room for a wide glyph (a face button's three looks, popped up) over the first or last one
POP_SCALE = 1.35  # A glyph's size when it appears, shrinking to 1 over POP_MS
POP_MS = 180
FADE_MS = 3000  # From fully there to gone
FRAME_MS = 16
HEIGHT = LABEL_HEIGHT + GLYPH_GAP + round(GLYPH * POP_SCALE)

GLYPH_BACK = QColor(30, 30, 30, 235)
GLYPH_EDGE = QColor(255, 255, 255, 70)  # Its outline: seen on the dark bottom of the art too
GLYPH_LIGHT = QColor("#e8e8e8")
# Xbox's face buttons: their letters' colours; PlayStation's: their shapes' (by place: A is the bottom one)
XBOX_FACE = {"A": "#6cc04a", "B": "#e0533d", "X": "#3d8fe0", "Y": "#f0c330"}
PLAYSTATION_FACE = {"A": "#8fb8ec", "B": "#f06a6a", "X": "#e98cc4", "Y": "#4fd1a5"}
FACE = ("A", "B", "X", "Y")
DPAD = {"UP": 0, "RIGHT": 90, "DOWN": 180, "LEFT": 270}  # Its arrow's turn from pointing up
# The shoulders', triggers' and sticks' labels, by kind (in a pill); the menu buttons are drawn (_paint_icon)
LABELS = {
    "xbox": {"LB": "LB", "RB": "RB", "LT": "LT", "RT": "RT", "LS": "LS", "RS": "RS"},
    KIND_PLAYSTATION: {"LB": "L1", "RB": "R1", "LT": "L2", "RT": "R2", "LS": "L3", "RS": "R3"},
    KIND_NINTENDO: {"LB": "L", "RB": "R", "LT": "ZL", "RT": "ZR", "LS": "LS", "RS": "RS"},
}
ICONS = ("START", "BACK", "GUIDE", "SHARE", "TOUCHPAD")
KINDS = ("xbox", KIND_PLAYSTATION, KIND_NINTENDO)  # A glyph's looks, in this order
# A face button's: Nintendo's games read it by the Xbox layout's letters too (RetroArch's remaps put Nintendo's A on
# the bottom button), so its letter is Xbox's
FACE_KINDS = ("xbox", KIND_PLAYSTATION)
# The kinds a menu button looks different in (Start: three lines on Xbox and PlayStation, + on Nintendo; the guide
# button: a house, PS on PlayStation; Share and the touchpad: one look)
ICON_KINDS = {"START": ("xbox", KIND_NINTENDO), "BACK": KINDS, "GUIDE": ("xbox", KIND_PLAYSTATION),
              "SHARE": ("xbox",), "TOUCHPAD": ("xbox",)}
CELL = 0.82  # A face or menu button's look, of the glyph's size
CELL_GAP = 0.12  # Between two of them

def glyph_opacity(elapsed_ms: float) -> float:
    """1 when pressed, down to 0 at FADE_MS, evenly."""
    return max(0.0, 1.0 - elapsed_ms / FADE_MS)


def glyph_scale(elapsed_ms: float) -> float:
    """POP_SCALE when pressed, easing back to 1 over POP_MS."""
    t = min(1.0, max(0.0, elapsed_ms / POP_MS))
    return 1 + (POP_SCALE - 1) * (1 - t) ** 2


def paint_glyph(p: QPainter, center: QPointF, size: float, button: str):
    """A button's glyph as games show it, whatever controller pressed it (they read every one by its buttons'
    places, as an Xbox controller's: gamepad.py): a face button as Xbox's coloured letter and PlayStation's shape side
    by side, each in a dark circle (the bottom one: A, cross; Nintendo's games too go by the Xbox letters); the menu buttons
    each way they look; a shoulder, trigger or stick as each kind names it, one glyph each, side by side: a bumper
    (LB, L1, L), a trigger (LT, L2, ZL), a stick (LS, L3); the d-pad as an arrow."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = size / 2
    if button in DPAD:
        p.setPen(QPen(GLYPH_EDGE, 1))
        p.setBrush(GLYPH_BACK)
        p.drawRoundedRect(QRectF(center.x() - r, center.y() - r, size, size), size * 0.22, size * 0.22)
        p.save()
        p.translate(center)
        p.rotate(DPAD[button])
        p.setBrush(GLYPH_LIGHT)
        p.drawPolygon(QPolygonF([QPointF(0, -r * 0.55), QPointF(r * 0.5, r * 0.3), QPointF(-r * 0.5, r * 0.3)]))
        p.restore()
        return
    if button in FACE or button in ICONS:
        kinds = ICON_KINDS.get(button, FACE_KINDS)
        cell, gap = size * CELL, size * CELL_GAP
        left = center.x() - (len(kinds) * cell + (len(kinds) - 1) * gap) / 2 + cell / 2
        for i, kind in enumerate(kinds):
            _paint_cell(p, QPointF(left + i * (cell + gap), center.y()), cell, button, kind)
        return
    names = _glyph_names(button)
    widths = [_named_width(size, button, name) for name in names]
    x = center.x() - (sum(widths) + (len(names) - 1) * size * CELL_GAP) / 2
    for name, width in zip(names, widths):
        _paint_named(p, QPointF(x + width / 2, center.y()), size, button, name)
        x += width + size * CELL_GAP


def glyph_width(size: float, button: str) -> float:
    """How wide paint_glyph draws a button's glyph at this size."""
    if button in DPAD:
        return size
    if button in FACE or button in ICONS:
        n = len(ICON_KINDS.get(button, FACE_KINDS))
        return n * size * CELL + (n - 1) * size * CELL_GAP
    names = _glyph_names(button)
    return sum(_named_width(size, button, name) for name in names) + (len(names) - 1) * size * CELL_GAP


def _glyph_names(button: str) -> list[str]:
    """A shoulder's, trigger's or stick's names, each kind's once: LB, L1, L."""
    names = []
    for kind in KINDS:
        name = LABELS[kind].get(button, button)
        if name not in names:
            names.append(name)
    return names


STICKS = ("LS", "RS")
TRIGGERS = ("LT", "RT")


def _named_width(size: float, button: str, name: str) -> float:
    """A bumper's, trigger's or stick's glyph's width: a stick a circle, the others as wide as their name."""
    if button in STICKS:
        return size * CELL
    text = QFontMetricsF(_font(size * 0.42)).horizontalAdvance(name)
    return max(size * (0.95 if button in TRIGGERS else 1.05), text + size * 0.5)


def _paint_named(p: QPainter, center: QPointF, size: float, button: str, name: str):
    """One kind's glyph of a shoulder (a bumper: a wide pill), a trigger (rounded on top, flatter below, as its
    shape on the controller) or a stick's click (a stick: a circle, a ring inside), its name on it."""
    width = _named_width(size, button, name)
    p.setPen(QPen(GLYPH_EDGE, 1))
    p.setBrush(GLYPH_BACK)
    if button in STICKS:
        r = width / 2
        p.drawEllipse(center, r, r)
        p.setPen(QPen(QColor(255, 255, 255, 60), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(center, r * 0.72, r * 0.72)
        rect = QRectF(center.x() - r, center.y() - r, 2 * r, 2 * r)
        _paint_text(p, rect, name, size * 0.36, GLYPH_LIGHT)
        return
    height = size * (0.86 if button in TRIGGERS else 0.62)
    rect = QRectF(center.x() - width / 2, center.y() - height / 2, width, height)
    if button in TRIGGERS:
        top, bottom = height * 0.5, height * 0.18
        path = QPainterPath(QPointF(rect.left(), rect.bottom() - bottom))
        path.lineTo(rect.left(), rect.top() + top)
        path.quadTo(rect.left(), rect.top(), rect.left() + top, rect.top())
        path.lineTo(rect.right() - top, rect.top())
        path.quadTo(rect.right(), rect.top(), rect.right(), rect.top() + top)
        path.lineTo(rect.right(), rect.bottom() - bottom)
        path.quadTo(rect.right(), rect.bottom(), rect.right() - bottom, rect.bottom())
        path.lineTo(rect.left() + bottom, rect.bottom())
        path.quadTo(rect.left(), rect.bottom(), rect.left(), rect.bottom() - bottom)
        p.drawPath(path)
    else:
        p.drawRoundedRect(rect, height / 2, height / 2)
    _paint_text(p, rect, name, size * 0.42, GLYPH_LIGHT)


def _paint_cell(p: QPainter, center: QPointF, size: float, button: str, kind: str):
    """One kind's look of a face button (in a dark circle) or a menu button (in a dark square)."""
    r = size / 2
    p.setPen(QPen(GLYPH_EDGE, 1))
    p.setBrush(GLYPH_BACK)
    if button in ICONS:
        p.drawRoundedRect(QRectF(center.x() - r, center.y() - r, size, size), size * 0.22, size * 0.22)
        _paint_icon(p, center, r, button, kind)
        return
    p.drawEllipse(center, r, r)
    if kind == KIND_PLAYSTATION:
        _paint_shape(p, center, r * 0.48, button, QColor(PLAYSTATION_FACE[button]))
        return
    _paint_text(p, QRectF(center.x() - r, center.y() - r, size, size), button, size * 0.6, QColor(XBOX_FACE[button]))


def _paint_icon(p: QPainter, c: QPointF, r: float, button: str, kind: str):
    """The menu buttons, light on the dark square: Start as three lines (Nintendo's +), Back as two windows
    (PlayStation's Create as three slanted lines, Nintendo's -), the guide button as PS or a house, Share as a
    dot in a frame, the touchpad as a wide pad."""
    pen = QPen(GLYPH_LIGHT, max(1.2, r * 0.16))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    x, y, k = c.x(), c.y(), r * 0.5
    if kind == KIND_NINTENDO and button in ("START", "BACK"):
        p.drawLine(QPointF(x - k, y), QPointF(x + k, y))
        if button == "START":
            p.drawLine(QPointF(x, y - k), QPointF(x, y + k))
    elif button == "START":
        for dy in (-k * 0.75, 0, k * 0.75):
            p.drawLine(QPointF(x - k, y + dy), QPointF(x + k, y + dy))
    elif button == "BACK" and kind == KIND_PLAYSTATION:
        for dx in (-k * 0.7, 0, k * 0.7):
            p.drawLine(QPointF(x + dx - k * 0.25, y + k * 0.75), QPointF(x + dx + k * 0.25, y - k * 0.75))
    elif button == "BACK":
        p.drawRoundedRect(QRectF(x - k, y - k * 0.4, k * 1.3, k * 1.3), 1.5, 1.5)
        p.drawRoundedRect(QRectF(x - k * 0.3, y - k, k * 1.3, k * 1.3), 1.5, 1.5)
    elif button == "GUIDE" and kind == KIND_PLAYSTATION:
        _paint_text(p, QRectF(x - r, y - r, 2 * r, 2 * r), "PS", r * 0.85, GLYPH_LIGHT)
    elif button == "GUIDE":
        path = QPainterPath(QPointF(x, y - k))
        path.lineTo(QPointF(x + k, y - k * 0.05))
        path.lineTo(QPointF(x + k * 0.7, y - k * 0.05))
        path.lineTo(QPointF(x + k * 0.7, y + k))
        path.lineTo(QPointF(x - k * 0.7, y + k))
        path.lineTo(QPointF(x - k * 0.7, y - k * 0.05))
        path.lineTo(QPointF(x - k, y - k * 0.05))
        path.closeSubpath()
        p.drawPath(path)
    elif button == "SHARE":
        p.drawRoundedRect(QRectF(x - k, y - k * 0.8, 2 * k, 1.6 * k), 2, 2)
        p.setBrush(GLYPH_LIGHT)
        p.drawEllipse(c, k * 0.35, k * 0.35)
    else:  # The touchpad
        p.drawRoundedRect(QRectF(x - k * 1.2, y - k * 0.6, 2.4 * k, 1.2 * k), 2, 2)

def _font(px: float) -> QFont:
    font = QFont(FONT_FAMILY)
    font.setPixelSize(max(1, round(px)))
    font.setBold(True)
    return font


def _paint_text(p: QPainter, rect: QRectF, text: str, px: float, color: QColor):
    p.setFont(_font(px))
    p.setPen(color)
    p.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


def _paint_shape(p: QPainter, c: QPointF, r: float, button: str, color: QColor):
    """PlayStation's cross (A), circle (B), square (X) and triangle (Y), outlined."""
    pen = QPen(color, max(1.5, r * 0.32))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    if button == "A":
        p.drawLine(QPointF(c.x() - r, c.y() - r), QPointF(c.x() + r, c.y() + r))
        p.drawLine(QPointF(c.x() - r, c.y() + r), QPointF(c.x() + r, c.y() - r))
    elif button == "B":
        p.drawEllipse(c, r, r)
    elif button == "X":
        p.drawRect(QRectF(c.x() - r * 0.9, c.y() - r * 0.9, r * 1.8, r * 1.8))
    else:
        path = QPainterPath(QPointF(c.x(), c.y() - r))
        path.lineTo(QPointF(c.x() + r * 1.05, c.y() + r * 0.75))
        path.lineTo(QPointF(c.x() - r * 1.05, c.y() + r * 0.75))
        path.closeSubpath()
        p.drawPath(path)


class ControllerBar(QWidget):
    """P1, P2, ... above the Play button, each with its controller's last press fading over it; the players but P1
    walk theirs about the page (see the module's docstring)."""

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._order: list[int] = []  # The controllers (SDL instance ids), as the reader numbers them: P1 first
        self._batteries: dict[int, str] = {}  # Controller -> its charge (set_battery)
        self._pressed: dict[int, tuple[str, int]] = {}  # Controller -> (button, when: the clock's ms)
        self._stage: ControllerStage | None = None
        self._clock = QElapsedTimer()
        self._clock.start()
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)
        self._anchor: QWidget | None = None
        self._fit()

    # --- what it shows ---

    def set_players(self, players: list[tuple]):
        """The controllers connected: (player, kind, controller, ...), any order. An unplugged one's label is gone,
        even walking. A controller that became P1 by the combo swaps places with the one that was (each takes the
        other's, wherever it was: in the row, or on the page, kicked there); one that became P1 because P1
        unplugged runs back to its place."""
        order = [p[2] for p in sorted(players)]
        if order == self._order:
            return
        before = self._order[0] if self._order else None
        swapping = bool(order) and order[0] != before and before in order and order[0] in self._order
        if swapping:  # The combo: where the two stand now, before the row is renumbered
            stage = self._stage_for()
            was = {c: (stage.position(c) or stage._home(c), stage.off_row(c)) for c in (before, order[0])}
        self._order = order
        self._pressed = {c: press for c, press in self._pressed.items() if c in order}
        self._batteries = {c: level for c, level in self._batteries.items() if c in order}
        if self._stage is not None:
            self._stage.keep(set(order))
            if swapping:
                (a_was, a_off), (b_was, b_off) = was[before], was[order[0]]
                self._stage.swap(before, order[0], a_was, b_was, a_off, b_off)
            elif order and order[0] != before:
                self._stage.run_home(order[0])  # P1 unplugged: the next one back to the row
        self._fit()
        self.update()

    def set_battery(self, controller: int, level: str):
        """A controller's charge (gamepad.BATTERY_LEVELS, or "unknown"): a thin bar along its label's bottom."""
        if self._batteries.get(controller) != level:
            self._batteries[controller] = level
            self.update()
            if self._stage is not None:
                self._stage.update()

    def battery(self, controller: int) -> str | None:
        return self._batteries.get(controller)

    def press(self, player: int, button: str):
        """A button its player pressed: its glyph pops up over the controller's label, fading out over FADE_MS.
        P1's never: P1 moves through the interface, its presses show there."""
        if not 2 <= player <= len(self._order):
            return
        self._pressed[self._order[player - 1]] = (button, self._clock.elapsed())
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def walk(self, controller: int, x: float, y: float):
        """A player's d-pad or left stick (the reader's walked): its label walks that way (ControllerStage).
        P1's never: P1 moves through the interface."""
        if controller not in self._order[1:]:
            return
        self._stage_for().walk(controller, x, y)
        self.update()

    def aim(self, controller: int, x: float, y: float):
        """A player's right stick (the reader's aimed): its label faces and leans that way (ControllerStage).
        P1's never."""
        if controller not in self._order[1:]:
            return
        self._stage_for().aim(controller, x, y)
        self.update()

    def kick(self, controller: int):
        """A player's two triggers (the reader's kicked): its label kicks, and the one it faces, near enough, flies
        off (ControllerStage.kick). P1's never kicks; it can be kicked."""
        if controller in self._order[1:]:
            self._stage_for().kick(controller)
            self.update()

    def dash(self, controller: int):
        """A player's two shoulder buttons (the reader's dashed): its label dashes forward (ControllerStage).
        P1's never."""
        if controller in self._order[1:]:
            self._stage_for().dash(controller)
            self.update()

    def players(self) -> list[int]:
        return list(range(1, len(self._order) + 1))

    def order(self) -> list[int]:
        return list(self._order)

    def shown_glyphs(self) -> dict[int, str]:
        """The glyphs still showing: player -> button."""
        now = self._clock.elapsed()
        return {self._order.index(c) + 1: button for c, (button, at) in self._pressed.items()
                if c in self._order and glyph_opacity(now - at) > 0}

    def player_of(self, controller: int) -> int:
        """Its player: 1, 2, ..."""
        return self._order.index(controller) + 1

    def label_of(self, controller: int) -> str:
        """Its label's text."""
        return f"P{self.player_of(controller)}"

    def slot_center(self, controller: int) -> QPointF:
        """The middle of its label's place in the row."""
        i = self._order.index(controller)
        return QPointF(MARGIN + i * (LABEL_WIDTH + SPACING) + LABEL_WIDTH / 2, HEIGHT - LABEL_HEIGHT / 2)

    def has_players(self) -> bool:
        return bool(self._order)

    def walking(self, controller: int) -> bool:
        """Off its place in the row (walking, standing where it was left, running back)."""
        return self._stage is not None and self._stage.off_row(controller)

    def stage(self) -> ControllerStage:
        return self._stage_for()

    def paint_glyph_over(self, p: QPainter, controller: int, bottom: QPointF):
        """Its last press's glyph, fading, its bottom at bottom (ControllerStage: over a label off its row)."""
        pressed = self._pressed.get(controller)
        if pressed is None:
            return
        button, at = pressed
        elapsed = self._clock.elapsed() - at
        opacity = glyph_opacity(elapsed)
        if opacity <= 0:
            return
        p.save()
        p.setOpacity(opacity)
        paint_glyph(p, QPointF(bottom.x(), bottom.y() - GLYPH / 2), GLYPH * glyph_scale(elapsed), button)
        p.restore()

    def _stage_for(self) -> ControllerStage:
        if self._stage is None:
            self._stage = ControllerStage(self.window(), self)
        return self._stage

    # --- where it is: on top of the Play button, from its left edge ---

    def follow(self, anchor: QWidget):
        """Stay above this widget (the Play button) as it moves."""
        self._anchor = anchor
        anchor.installEventFilter(self)
        self._place()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._anchor and event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show):
            self._place()
        return False

    def _place(self):
        parent = self.parentWidget()
        if self._anchor is None or parent is None or not parent.isAncestorOf(self._anchor):
            return  # (Not in the page yet: placed once it is, by its Move)
        at = self._anchor.mapTo(self.parentWidget(), QPoint(0, 0))
        self.move(at.x() - MARGIN, at.y() - GAP_ABOVE_PLAY - HEIGHT)  # P1 at Play's left edge
        self.raise_()

    def _fit(self):
        n = len(self._order)
        width = n * LABEL_WIDTH + max(0, n - 1) * SPACING + 2 * MARGIN
        self.setFixedSize(max(1, width), HEIGHT)
        self.setVisible(n > 0)
        self._place()

    def _tick(self):
        if not self.shown_glyphs():
            self._timer.stop()
            self._pressed.clear()
        self.update()
        if self._stage is not None and self._stage.isVisible():
            self._stage.update()  # (A glyph fading over a label off its row)

    # --- painting ---

    def paintEvent(self, event):
        if not self._order:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        now = self._clock.elapsed()
        label_top = HEIGHT - LABEL_HEIGHT
        for i, controller in enumerate(self._order):
            if self.walking(controller):
                continue  # Drawn where it is (ControllerStage), its place left empty
            x = MARGIN + i * (LABEL_WIDTH + SPACING)
            paint_label(p, QRectF(x, label_top, LABEL_WIDTH, LABEL_HEIGHT), i + 1,
                        battery=self._batteries.get(controller))
            pressed = self._pressed.get(controller)
            if pressed is None:
                continue
            button, at = pressed
            opacity = glyph_opacity(now - at)
            if opacity <= 0:
                continue
            size = GLYPH * glyph_scale(now - at)
            # Over its label, kept inside the page's panel and the bar (the first one's three looks would spill)
            half = glyph_width(size, button) / 2 + 1
            low, high = max(0, -self.x()) + half, self.width() - half
            center = QPointF(min(max(x + LABEL_WIDTH / 2, low), high), label_top - GLYPH_GAP - GLYPH / 2)
            p.save()
            p.setOpacity(opacity)
            paint_glyph(p, center, size, button)
            p.restore()
        p.end()
