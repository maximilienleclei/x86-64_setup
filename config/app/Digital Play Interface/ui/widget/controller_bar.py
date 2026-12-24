"""The controllers connected, P1, P2, ... in a line from the Play button's left edge to the right, and over each
the glyph of the button its player last pressed, popping up and fading away over FADE_MS.

Fed by the controller reader (ui/input/gamepad.py, through NavigationManager): set_players() with who is connected,
press() for each press. Painted (no graphics effect: they break in the scaled interface), and ticking only while a
glyph is fading. Only P1 and P2 move through the interface (gamepad.NAVIGATING_PLAYERS): their labels are white,
the others' grey.

The players are reordered here (order_changed: the controllers, P1 first; the reader numbers them so). With a
controller or the keys (GameDetail's focus: Up from Play): Left / Right along the labels, A picks one up (it stands on
little legs, wiggling: ControllerStage), Left / Right then swap it with the next, A again (or B, or the focus
leaving) puts it down. With the mouse: a label pressed and dragged follows the pointer anywhere; let go on the row it
takes that place, elsewhere it runs back to its own (ControllerStage).
"""

from PyQt6.QtCore import QElapsedTimer, QEvent, QObject, QPoint, QPointF, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import QWidget

from ..input.gamepad import KIND_NINTENDO, KIND_PLAYSTATION, NAVIGATING_PLAYERS
from ..input.input_mode import focus_shown
from ..theme import FONT_FAMILY
from .controller_stage import LABEL_HEIGHT, LABEL_WIDTH, ControllerStage, paint_label

SPACING = 6  # Between two labels
GLYPH = 22  # A glyph's size at rest
GLYPH_GAP = 4  # Between a glyph and its label
GAP_ABOVE_PLAY = 4  # Between the labels and the Play button
MARGIN = 16  # Each side of the labels: room for a wide glyph (OPTIONS) over the first or last one
POP_SCALE = 1.35  # A glyph's size when it appears, shrinking to 1 over POP_MS
POP_MS = 180
FADE_MS = 3000  # From fully there to gone
FRAME_MS = 16
DRAG_START = 4  # The mouse moved this far with a label pressed: it is dragged
DROP_REACH = 14  # Let go this near the row: it takes a place in it
HEIGHT = LABEL_HEIGHT + GLYPH_GAP + round(GLYPH * POP_SCALE)

GLYPH_BACK = QColor(30, 30, 30, 235)
GLYPH_EDGE = QColor(255, 255, 255, 70)  # Its outline: seen on the dark bottom of the art too
GLYPH_LIGHT = QColor("#e8e8e8")
# Xbox's face buttons: their letters' colours; PlayStation's: their shapes' (by place: A is the bottom one)
XBOX_FACE = {"A": "#6cc04a", "B": "#e0533d", "X": "#3d8fe0", "Y": "#f0c330"}
PLAYSTATION_FACE = {"A": "#8fb8ec", "B": "#f06a6a", "X": "#e98cc4", "Y": "#4fd1a5"}
NINTENDO_FACE = {"A": "B", "B": "A", "X": "Y", "Y": "X"}  # A Nintendo controller's labels, by place
FACE = ("A", "B", "X", "Y")
DPAD = {"UP": 0, "RIGHT": 90, "DOWN": 180, "LEFT": 270}  # Its arrow's turn from pointing up
# The shoulders', triggers' and sticks' labels, by kind (in a pill); the menu buttons are drawn (_paint_icon)
LABELS = {
    "xbox": {"LB": "LB", "RB": "RB", "LT": "LT", "RT": "RT", "LS": "LS", "RS": "RS"},
    KIND_PLAYSTATION: {"LB": "L1", "RB": "R1", "LT": "L2", "RT": "R2", "LS": "L3", "RS": "R3"},
    KIND_NINTENDO: {"LB": "L", "RB": "R", "LT": "ZL", "RT": "ZR", "LS": "LS", "RS": "RS"},
}
ICONS = ("START", "BACK", "GUIDE", "SHARE", "TOUCHPAD")

def glyph_opacity(elapsed_ms: float) -> float:
    """1 when pressed, down to 0 at FADE_MS, evenly."""
    return max(0.0, 1.0 - elapsed_ms / FADE_MS)


def glyph_scale(elapsed_ms: float) -> float:
    """POP_SCALE when pressed, easing back to 1 over POP_MS."""
    t = min(1.0, max(0.0, elapsed_ms / POP_MS))
    return 1 + (POP_SCALE - 1) * (1 - t) ** 2


def paint_glyph(p: QPainter, center: QPointF, size: float, button: str, kind: str):
    """A button's glyph, as its controller's kind shows it: a face button as a coloured letter (Xbox), a shape
    (PlayStation) or a white letter (Nintendo) in a dark circle; the d-pad as an arrow; the rest as a labelled pill."""
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    r = size / 2
    if button in FACE or button in DPAD:
        p.setPen(QPen(GLYPH_EDGE, 1))
        p.setBrush(GLYPH_BACK)
        if button in DPAD:
            p.drawRoundedRect(QRectF(center.x() - r, center.y() - r, size, size), size * 0.22, size * 0.22)
        else:
            p.drawEllipse(center, r, r)
    if button in DPAD:
        p.save()
        p.translate(center)
        p.rotate(DPAD[button])
        p.setBrush(GLYPH_LIGHT)
        p.drawPolygon(QPolygonF([QPointF(0, -r * 0.55), QPointF(r * 0.5, r * 0.3), QPointF(-r * 0.5, r * 0.3)]))
        p.restore()
        return
    if button in FACE:
        if kind == KIND_PLAYSTATION:
            _paint_shape(p, center, r * 0.48, button, QColor(PLAYSTATION_FACE[button]))
            return
        letter = NINTENDO_FACE[button] if kind == KIND_NINTENDO else button
        color = GLYPH_LIGHT if kind == KIND_NINTENDO else QColor(XBOX_FACE[button])
        _paint_text(p, QRectF(center.x() - r, center.y() - r, size, size), letter, size * 0.6, color)
        return
    if button in ICONS:
        p.setPen(QPen(GLYPH_EDGE, 1))
        p.setBrush(GLYPH_BACK)
        p.drawRoundedRect(QRectF(center.x() - r, center.y() - r, size, size), size * 0.22, size * 0.22)
        _paint_icon(p, center, r, button, kind)
        return
    label = LABELS.get(kind, LABELS["xbox"]).get(button, button)
    width = size * 1.3
    height = size * 0.78
    rect = QRectF(center.x() - width / 2, center.y() - height / 2, width, height)
    p.setPen(QPen(GLYPH_EDGE, 1))
    p.setBrush(GLYPH_BACK)
    p.drawRoundedRect(rect, height / 2, height / 2)
    _paint_text(p, rect, label, size * 0.42, GLYPH_LIGHT)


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
    """P1, P2, ... above the Play button, each with its controller's last press fading over it; the players reordered
    from here (see the module's docstring): order_changed with the controllers, P1 first."""

    order_changed = pyqtSignal(list)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self._order: list[int] = []  # The controllers (SDL instance ids), as shown: P1 first
        self._kinds: dict[int, str] = {}  # Controller -> its glyphs' kind
        self._batteries: dict[int, str] = {}  # Controller -> its charge (set_battery)
        self._numbered: list[int] = []  # The controllers as the reader numbers them, P1 first
        self._pressed: dict[int, tuple[str, int]] = {}  # Controller -> (button, when: the clock's ms)
        self._focused = False  # The controller's / keyboard's focus is on the row
        self._cursor = 0  # On which label
        self._picked: int | None = None  # The label picked up (A), moved by Left / Right until A again
        self._mouse: tuple[int, QPointF] | None = None  # Pressed on: (its controller, where)
        self._stage: ControllerStage | None = None
        self._clock = QElapsedTimer()
        self._clock.start()
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)
        self._anchor: QWidget | None = None
        self._fit()

    # --- what it shows ---

    def set_players(self, players: list[tuple[int, str, int]]):
        """The controllers connected: (player, kind, controller), any order. Whatever was being moved is put back."""
        numbered = [c for _, _, c in sorted(players)]
        kinds = {c: kind for _, kind, c in players}
        if numbered == self._numbered and kinds == self._kinds:
            return
        self._numbered, self._kinds = numbered, kinds
        self._order = list(numbered)
        self._picked, self._mouse = None, None
        if self._stage is not None:
            self._stage.clear()
        self._pressed = {c: press for c, press in self._pressed.items() if c in kinds}
        self._batteries = {c: level for c, level in self._batteries.items() if c in kinds}
        self._cursor = min(self._cursor, max(0, len(numbered) - 1))
        self._fit()
        self.update()

    def set_battery(self, controller: int, level: str):
        """A controller's charge (gamepad.BATTERY_LEVELS, or "unknown"): a thin bar along its label's bottom."""
        if self._batteries.get(controller) != level:
            self._batteries[controller] = level
            self.update()

    def battery(self, controller: int) -> str | None:
        return self._batteries.get(controller)

    def press(self, player: int, button: str):
        """A button its player pressed: its glyph pops up over the controller's label, fading out over FADE_MS."""
        if not 1 <= player <= len(self._numbered):
            return
        self._pressed[self._numbered[player - 1]] = (button, self._clock.elapsed())
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def players(self) -> list[int]:
        return list(range(1, len(self._order) + 1))

    def order(self) -> list[int]:
        return list(self._order)

    def shown_glyphs(self) -> dict[int, str]:
        """The glyphs still showing: player (as shown) -> button."""
        now = self._clock.elapsed()
        return {self._order.index(c) + 1: button for c, (button, at) in self._pressed.items()
                if c in self._order and glyph_opacity(now - at) > 0}

    def label_of(self, controller: int) -> tuple[str, bool]:
        """Its label's text where it stands now, and whether that player moves through the interface."""
        n = self._order.index(controller) + 1
        return f"P{n}", n in NAVIGATING_PLAYERS

    def slot_center(self, controller: int) -> QPointF:
        """The middle of its label's place in the row."""
        i = self._order.index(controller)
        return QPointF(MARGIN + i * (LABEL_WIDTH + SPACING) + LABEL_WIDTH / 2, HEIGHT - LABEL_HEIGHT / 2)

    # --- the controller's and keyboard's focus: Up from Play, Left / Right along it, A picks one up ---

    def has_players(self) -> bool:
        return bool(self._order)

    def enter(self):
        self._focused = True
        self._cursor = min(self._cursor, max(0, len(self._order) - 1))
        self.update()

    def leave(self):
        """The focus elsewhere: a label picked up is put down where it is."""
        if self._picked is not None:
            self.put_down()
        self._focused = False
        self.update()

    def set_focus_shown(self, shown: bool):
        if shown != self._focused:
            self._focused = shown
            self.update()

    def picked(self) -> int | None:
        return self._picked

    def step(self, by: int) -> bool:
        """Left (-1) / Right (+1): the focus to the next label; one picked up swaps with the next instead."""
        i = self._cursor + by
        if not 0 <= i < len(self._order):
            return False
        if self._picked is not None:
            self._order[self._cursor], self._order[i] = self._order[i], self._order[self._cursor]
        self._cursor = i
        self.update()
        return True

    def activate(self):
        """A: pick up the label under the focus (it stands on its legs), or put down the one picked up."""
        if self._picked is not None:
            self.put_down()
        elif self._order:
            self._picked = self._order[self._cursor]
            self._stage_for().hold(self._picked)
            self.update()

    def put_down(self):
        """The label picked up stays where it is now: the players are numbered so."""
        self._picked = None
        if self._stage is not None:
            self._stage.clear()
        self._order_settled()
        self.update()

    def _order_settled(self):
        if self._order != self._numbered:
            self._numbered = list(self._order)
            self.order_changed.emit(list(self._order))

    # --- the mouse: a label dragged anywhere; let go on the row it goes there, elsewhere it runs back ---

    def _label_at(self, x: float, y: float) -> int | None:
        top = HEIGHT - LABEL_HEIGHT
        for i in range(len(self._order)):
            left = MARGIN + i * (LABEL_WIDTH + SPACING)
            if left <= x <= left + LABEL_WIDTH and top <= y <= HEIGHT:
                return i
        return None

    def drop_index(self, x: float, y: float) -> int | None:
        """The place a label let go at (x, y) takes in the row; None: away from it (it runs back)."""
        n = len(self._order)
        top = HEIGHT - LABEL_HEIGHT
        if not (top - DROP_REACH <= y <= HEIGHT + DROP_REACH and MARGIN - DROP_REACH <= x
                <= MARGIN + n * LABEL_WIDTH + (n - 1) * SPACING + DROP_REACH):
            return None
        return max(0, min(n - 1, round((x - MARGIN - LABEL_WIDTH / 2) / (LABEL_WIDTH + SPACING))))

    def mousePressEvent(self, event):
        i = self._label_at(event.position().x(), event.position().y())
        if i is None or event.button() != Qt.MouseButton.LeftButton or self._picked is not None:
            event.ignore()
            return
        if self._stage is not None and self._stage.mode == "run":
            self._stage.clear()  # Running back: caught
        self._mouse = (self._order[i], event.position())
        event.accept()

    def mouseMoveEvent(self, event):
        if self._mouse is None:
            return
        controller, at = self._mouse
        stage = self._stage_for()
        where = QPointF(self.mapTo(stage.parentWidget(), event.position().toPoint()))
        if stage.mode == "drag":
            stage.drag_to(where)
        elif (event.position() - at).manhattanLength() >= DRAG_START:
            stage.drag(controller, where)
            self.update()

    def mouseReleaseEvent(self, event):
        if self._mouse is None:
            return
        controller, _ = self._mouse
        self._mouse = None
        stage = self._stage_for()
        if stage.mode != "drag":
            return  # A click: nothing
        i = self.drop_index(event.position().x(), event.position().y())
        if i is None:
            stage.run_home()
            return
        stage.clear()
        self._order.remove(controller)
        self._order.insert(i, controller)
        self._order_settled()
        self.update()

    def _stage_for(self) -> ControllerStage:
        if self._stage is None:
            self._stage = ControllerStage(self.window(), self)
            self._stage.on_home = lambda controller: self.update()
        return self._stage

    def _off_row(self) -> int | None:
        """The label drawn off its row (picked up, dragged, running back): its place is left empty."""
        stage = self._stage
        return stage.controller if stage is not None and stage.mode is not None else None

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

    # --- painting ---

    def paintEvent(self, event):
        if not self._order:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        now = self._clock.elapsed()
        label_top = HEIGHT - LABEL_HEIGHT
        off_row = self._off_row()
        for i, controller in enumerate(self._order):
            x = MARGIN + i * (LABEL_WIDTH + SPACING)
            if controller != off_row:
                rect = QRectF(x, label_top, LABEL_WIDTH, LABEL_HEIGHT)
                paint_label(p, rect, f"P{i + 1}", i + 1 in NAVIGATING_PLAYERS,
                            focused=self._focused and focus_shown() and i == self._cursor,
                            battery=self._batteries.get(controller))
            pressed = self._pressed.get(controller)
            if pressed is None:
                continue
            button, at = pressed
            opacity = glyph_opacity(now - at)
            if opacity <= 0:
                continue
            size = GLYPH * glyph_scale(now - at)
            center = QPointF(x + LABEL_WIDTH / 2, label_top - GLYPH_GAP - GLYPH / 2)
            p.save()
            p.setOpacity(opacity)
            paint_glyph(p, center, size, button, self._kinds.get(controller, "xbox"))
            p.restore()
        p.end()
