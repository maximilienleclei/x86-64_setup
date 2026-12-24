"""The controllers' labels off their row (ControllerBar): picked up, dragged, running back.

A label picked up to be moved (A on it, from a controller or the keyboard) stands in its place on little legs in red
sneakers, wiggling. One dragged with the mouse follows the pointer, legs wiggling; let go away from the row, it runs
back to its place in a straight line, leaning along it (its legs always under it: running left it is mirrored, never
upside down), collecting the rings laid along the way (the last one on its place), then straightens up like the others and is back in its row.

A layer over the whole interface (a child of its root, the 1280x720 page), letting the mouse through; it ticks only
while a label is off its row. Painted: graphics effects break in the scaled interface.
"""

import math
from dataclasses import dataclass, field

from PyQt6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from ..theme import BACKGROUND_LIGHT, FONT_FAMILY, OUTLINE, TEXT, TEXT_SECONDARY

LABEL_WIDTH = 28
LABEL_HEIGHT = 18
FRAME_MS = 16

LEG_LENGTH = 7
HIP_SPREAD = 3.5  # Each leg's hip, from the label's middle
SWING_DEG = 38  # A leg's swing, each way
WIGGLE_HZ = 6  # Its legs' pace standing (picked up, dragged)
RUN_HZ = 11  # Running
LEG_COLOR = QColor("#2459d6")
SHOE_COLOR = QColor("#e0301e")
SHOE_STRAP = QColor("#f4f4f4")
SHOE_SOLE = QColor("#7a1a10")

RUN_SPEED = 650  # px a second
RING_SPACING = 34  # Between two rings along the way
RING_CLEAR = 22  # No ring this near where it starts or ends
RING_RADIUS = 6
RING_SPIN_HZ = 1.6
RING_GOLD = QColor("#f7c21b")
RING_LIGHT = QColor("#fff2a8")
SPARKLE_MS = 320  # A ring collected: its sparkle
SETTLE_MS = 180  # Arrived: back upright
HELD_LIFT = LEG_LENGTH + 3  # Picked up in its row: raised so its sneakers stand on the row's baseline


# A controller's charge (gamepad.BATTERY_LEVELS): how much of its label's bottom edge it fills, and its colour
BATTERY_BARS = {"empty": (0.12, "#e0533d"), "low": (0.33, "#e0533d"), "medium": (0.66, "#f0c330"),
                "full": (1.0, "#6cc04a"), "wired": (1.0, "#7fb2e6")}


def paint_label(p: QPainter, rect: QRectF, text: str, navigates: bool, focused: bool = False, mirrored: bool = False,
                battery: str | None = None):
    """A player's label: P1, P2, ... (white: it moves through the interface; grey: it doesn't); focused: outlined.
    mirrored: drawn in a mirrored frame (the text is turned back, so it still reads). battery: its controller's
    charge, a thin bar along its bottom (none when it says nothing of it)."""
    back = QColor(BACKGROUND_LIGHT)
    back.setAlpha(225)
    p.setPen(QPen(QColor(OUTLINE), 1.5) if focused else Qt.PenStyle.NoPen)
    p.setBrush(back)
    p.drawRoundedRect(rect, 4, 4)
    font = QFont(FONT_FAMILY)
    font.setPixelSize(11)
    font.setBold(True)
    p.setFont(font)
    p.setPen(QColor(TEXT if navigates else TEXT_SECONDARY))
    bar = BATTERY_BARS.get(battery)
    text_rect = rect.adjusted(0, 0, 0, -2) if bar else rect  # (Up a little, clear of the bar)
    if mirrored:
        p.save()
        p.translate(rect.center())
        p.scale(-1, 1)
        p.translate(-rect.center())
    p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, text)
    if mirrored:
        p.restore()
    if bar:
        share, color = bar
        track = QRectF(rect.left() + 4, rect.bottom() - 3.5, rect.width() - 8, 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(255, 255, 255, 40))
        p.drawRoundedRect(track, 1, 1)
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(track.left(), track.top(), track.width() * share, track.height()), 1, 1)


def paint_legs(p: QPainter, hips: QPointF, phase: float):
    """Two legs from under a label, swinging opposite ways (phase: radians), each in a red sneaker pointing
    forward (+x)."""
    swing = math.sin(phase) * SWING_DEG
    for side, sign in ((-1, 1), (1, -1)):
        hip = QPointF(hips.x() + side * HIP_SPREAD, hips.y())
        a = math.radians(sign * swing)
        foot = QPointF(hip.x() - math.sin(a) * LEG_LENGTH, hip.y() + math.cos(a) * LEG_LENGTH)
        pen = QPen(LEG_COLOR, 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(hip, foot)
        shoe = QRectF(foot.x() - 2.5, foot.y() - 2, 8.5, 4.6)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(SHOE_SOLE)
        p.drawRoundedRect(shoe.translated(0, 0.9), 2.3, 2.3)
        p.setBrush(SHOE_COLOR)
        p.drawRoundedRect(shoe, 2.3, 2.3)
        p.setPen(QPen(SHOE_STRAP, 1.3))
        p.drawLine(QPointF(shoe.center().x(), shoe.top() + 0.6), QPointF(shoe.center().x(), shoe.bottom() - 0.6))


def paint_figure(p: QPainter, center: QPointF, text: str, navigates: bool, phase: float,
                 angle: float = 0.0, mirrored: bool = False, battery: str | None = None):
    """A label on its legs: centered on center, leaning by angle (degrees, clockwise), mirrored running left."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(center)
    if mirrored:
        p.scale(-1, 1)
    p.rotate(angle)
    paint_legs(p, QPointF(0, LABEL_HEIGHT / 2 - 1), phase)
    paint_label(p, QRectF(-LABEL_WIDTH / 2, -LABEL_HEIGHT / 2, LABEL_WIDTH, LABEL_HEIGHT), text, navigates,
                mirrored=mirrored, battery=battery)
    p.restore()


def paint_ring(p: QPainter, center: QPointF, t: float):
    """A ring, spinning (t: seconds)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    width = RING_RADIUS * max(0.18, abs(math.cos(t * RING_SPIN_HZ * math.pi)))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(RING_GOLD, 2.4))
    p.drawEllipse(center, width, RING_RADIUS)
    p.setPen(QPen(RING_LIGHT, 0.9))
    p.drawEllipse(center, max(0.5, width - 1.2), RING_RADIUS - 1.2)
    p.restore()


def paint_sparkle(p: QPainter, center: QPointF, t: float):
    """A ring just collected: four glints flying out and fading (t: 0 .. 1)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setOpacity(1 - t)
    p.setPen(QPen(RING_LIGHT, 1.6))
    reach = 3 + 9 * t
    for k in range(4):
        a = math.pi / 4 + k * math.pi / 2
        d = QPointF(math.cos(a), math.sin(a))
        p.drawLine(center + d * reach, center + d * (reach + 3))
    p.restore()


def ring_distances(length: float) -> list[float]:
    """Where along a run of this length its rings are: the last one on its place (length), the others every
    RING_SPACING back from there, none within RING_CLEAR of where it starts."""
    if length <= 0:
        return []
    count = int(max(0.0, length - RING_CLEAR) // RING_SPACING) + 1
    return [length - i * RING_SPACING for i in reversed(range(count))]


def pose(start: QPointF, end: QPointF, traveled: float) -> tuple[QPointF, float, bool]:
    """Where a runner is having run this far from start to end, its lean (degrees: along the line) and whether it
    runs left (mirrored, so its legs stay under it)."""
    dx, dy = end.x() - start.x(), end.y() - start.y()
    length = math.hypot(dx, dy)
    k = 1.0 if length == 0 else min(1.0, traveled / length)
    at = QPointF(start.x() + dx * k, start.y() + dy * k)
    if length == 0:
        return at, 0.0, False
    return at, math.degrees(math.atan2(dy, abs(dx))), dx < 0


@dataclass
class _Run:
    start: QPointF
    end: QPointF
    began: int  # The clock's ms
    rings: list[float] = field(default_factory=list)  # Distances along the way
    collected: dict[float, int] = field(default_factory=dict)  # Ring -> when (ms)
    arrived: int | None = None  # When it got there (ms)

    @property
    def length(self) -> float:
        return math.hypot(self.end.x() - self.start.x(), self.end.y() - self.start.y())

    def point(self, distance: float) -> QPointF:
        k = distance / self.length if self.length else 0
        return QPointF(self.start.x() + (self.end.x() - self.start.x()) * k,
                       self.start.y() + (self.end.y() - self.start.y()) * k)


class ControllerStage(QWidget):
    """The layer the labels off their row are drawn on (see the module's docstring). bar: the ControllerBar, asked
    for a label's text and its place in the row."""

    def __init__(self, root: QWidget, bar):
        super().__init__(root)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._bar = bar
        self.controller: int | None = None  # The label off its row
        self.mode: str | None = None  # "held" (picked up), "drag", "run"
        self._at = QPointF()  # Dragged: where
        self._run: _Run | None = None
        self.on_home = None  # Called with the controller once a run back is over
        self._clock = QElapsedTimer()
        self._clock.start()
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)
        self.hide()

    # --- what's off the row ---

    def hold(self, controller: int):
        """Picked up in its row: standing in its place, wiggling."""
        self._begin(controller, "held")

    def drag(self, controller: int, at: QPointF):
        self._at = QPointF(at)
        self._begin(controller, "drag")

    def drag_to(self, at: QPointF):
        self._at = QPointF(at)
        self.update()

    def run_home(self):
        """Let go away from the row: from where it is, running back to its place."""
        if self.controller is None:
            return
        start, end = QPointF(self._at), self._home()
        self._run = _Run(start, end, self._clock.elapsed())
        self._run.rings = ring_distances(self._run.length)
        self._begin(self.controller, "run")

    def clear(self):
        """Back in its row, at once."""
        self.controller, self.mode, self._run = None, None, None
        self._timer.stop()
        self.hide()

    def rings_left(self) -> int:
        run = self._run
        return 0 if run is None else len([d for d in run.rings if d not in run.collected])

    def _begin(self, controller: int, mode: str):
        self.controller, self.mode = controller, mode
        root = self.parentWidget()
        self.setGeometry(root.rect())
        self.show()
        self.raise_()
        if not self._timer.isActive():
            self._timer.start()
        self.update()

    def _home(self) -> QPointF:
        """Its place in the row, here."""
        return QPointF(self._bar.mapTo(self.parentWidget(), self._bar.slot_center(self.controller).toPoint()))

    # --- time ---

    def _tick(self):
        run = self._run
        if self.mode == "run" and run is not None:
            now = self._clock.elapsed()
            traveled = (now - run.began) / 1000 * RUN_SPEED
            for d in run.rings:
                if d <= traveled and d not in run.collected:
                    run.collected[d] = now
            if traveled >= run.length and run.arrived is None:
                run.arrived = now
            if run.arrived is not None and now - run.arrived >= max(SETTLE_MS, SPARKLE_MS):
                controller = self.controller
                self.clear()
                if self.on_home is not None:
                    self.on_home(controller)
                return
        self.update()

    # --- painting ---

    def paintEvent(self, event):
        if self.controller is None or self.mode is None:
            return
        p = QPainter(self)
        now = self._clock.elapsed()
        seconds = now / 1000
        text, navigates = self._bar.label_of(self.controller)
        battery = self._bar.battery(self.controller)
        if self.mode == "held":
            paint_figure(p, self._home() - QPointF(0, HELD_LIFT), text, navigates, seconds * WIGGLE_HZ * 2 * math.pi,
                         battery=battery)
        elif self.mode == "drag":
            paint_figure(p, self._at, text, navigates, seconds * WIGGLE_HZ * 2 * math.pi, battery=battery)
        elif self.mode == "run" and self._run is not None:
            run = self._run
            for d in run.rings:
                if d not in run.collected:
                    paint_ring(p, run.point(d), seconds)
                elif now - run.collected[d] < SPARKLE_MS:
                    paint_sparkle(p, run.point(d), (now - run.collected[d]) / SPARKLE_MS)
            traveled = (now - run.began) / 1000 * RUN_SPEED
            at, angle, mirrored = pose(run.start, run.end, traveled)
            phase = seconds * RUN_HZ * 2 * math.pi
            if run.arrived is not None:  # There: straightening up, legs still
                k = min(1.0, (now - run.arrived) / SETTLE_MS)
                angle *= 1 - k
                phase = 0.0
            paint_figure(p, at, text, navigates, phase, angle, mirrored, battery)
        p.end()
