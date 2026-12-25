"""The controllers' labels off their row (ControllerBar): walked about the page by their players, running back.

Every player but P1 (who moves through the interface) walks its label with its d-pad or left stick (the reader's
walked): it steps off its place in the row on little legs in red sneakers, anywhere on the page, its legs going while
it moves, still when it stops; it stays where it was left, and the glyph of its last press pops up over it there. Its
right stick turns it to point where it points, all the way round, and it keeps that angle once let go (aim()). A
label that becomes P1's (the combo) runs back to its place in a straight line, leaning along it (its legs always
under it: running left it is mirrored, never upside down), collecting the rings laid along the way (the last one on
its place), then straightens up like the others and is back in its row; one caught running walks off again.

Both triggers kick (kick()): its front leg snaps out, and the label it faces and touches, P1's too (in its row or
not), flies off away from it, spinning, with a burst of stars where it was hit, bouncing off the page's edges and
landing well inside them (one can get behind it to kick it back: P1's makes a ball), where it stays. Both shoulder
buttons dash it forward, collecting the rings laid along the way (dash()).

Each label is its player's colour (theme.PLAYER_COLORS), with its charge along its bottom.

A layer over the whole interface (a child of its root, the 1280x720 page), letting the mouse through; it ticks only
while a label walks or runs. Painted: graphics effects break in the scaled interface.
"""

import math
from dataclasses import dataclass, field

from PyQt6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QWidget

from ..theme import BACKGROUND, FONT_FAMILY, PLAYER_COLORS

LABEL_WIDTH = 28
LABEL_HEIGHT = 18
FRAME_MS = 16

LEG_LENGTH = 7
HIP_SPREAD = 3.5  # Each leg's hip, from the label's middle
SWING_DEG = 38  # A leg's swing, each way
WALK_HZ = 4  # Its legs' pace walking at full speed
RUN_HZ = 11  # Running back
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
WALK_SPEED = 260  # px a second, the stick pushed all the way (the d-pad: always)
GLYPH_ABOVE = 4  # Between a walking label and its last press's glyph
KICK_MS = 280  # A kick: its leg out and back
KICK_REACH = 48  # Between two labels' middles, at most, for one to kick the other
KICK_CONE = 45  # Degrees, at most, between where a kicker faces and the one it kicks
KNOCK_DISTANCE = 170  # How far a kicked label flies (bouncing off the page's edges)
FLIGHT_MS = 520
HOP = 26  # How high it goes on the way
EDGE_MARGIN = LABEL_WIDTH + 12  # A kicked label lands at least this far inside the page: one can get behind it
IMPACT_MS = 320  # The stars where a kick lands
DASH_DISTANCE = 120  # A dash forward
DASH_MS = 200
DASH_RING_SPACING = 15  # Closer than a run back's: a dash is short, its way full of rings
DASH_RING_CLEAR = 10
STAR_COLOR = QColor("#ffe066")


# A controller's charge (gamepad.BATTERY_LEVELS): how much of its label's bottom edge it fills, and its colour
BATTERY_BARS = {"empty": (0.12, "#e0533d"), "low": (0.33, "#e0533d"), "medium": (0.66, "#f0c330"),
                "full": (1.0, "#6cc04a"), "wired": (1.0, "#7fb2e6")}


def player_color(player: int) -> QColor:
    """Its colour (theme.PLAYER_COLORS: P1 first, starting over after the last)."""
    return QColor(PLAYER_COLORS[(player - 1) % len(PLAYER_COLORS)])


def paint_label(p: QPainter, rect: QRectF, player: int, mirrored: bool = False, battery: str | None = None):
    """A player's label: P1, P2, ... on its colour (its text dark on the light ones). mirrored: drawn in a mirrored
    frame (the text is turned back, so it still reads). battery: its controller's charge, a thin bar along its
    bottom on a dark strip (none when it says nothing of it)."""
    color = player_color(player)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(color)
    p.drawRoundedRect(rect, 4, 4)
    font = QFont(FONT_FAMILY)
    font.setPixelSize(11)
    font.setBold(True)
    p.setFont(font)
    light = 0.299 * color.redF() + 0.587 * color.greenF() + 0.114 * color.blueF() > 0.6
    p.setPen(QColor(BACKGROUND) if light else QColor("#ffffff"))
    bar = BATTERY_BARS.get(battery)
    text_rect = rect.adjusted(0, 0, 0, -2) if bar else rect  # (Up a little, clear of the bar)
    if mirrored:
        p.save()
        p.translate(rect.center())
        p.scale(-1, 1)
        p.translate(-rect.center())
    p.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, f"P{player}")
    if mirrored:
        p.restore()
    if bar:
        share, bar_color = bar
        track = QRectF(rect.left() + 4, rect.bottom() - 4, rect.width() - 8, 2.5)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 120))
        p.drawRoundedRect(track.adjusted(-0.75, -0.75, 0.75, 0.75), 1.5, 1.5)
        p.setBrush(QColor(bar_color))
        p.drawRoundedRect(QRectF(track.left(), track.top(), track.width() * share, track.height()), 1, 1)


def shoe_path(foot: QPointF) -> QPainterPath:
    """A sneaker around its foot (the leg's end), pointing forward (+x): a round heel, a long toe tapering to a
    point that turns up a little."""
    x, y = foot.x(), foot.y()
    path = QPainterPath(QPointF(x - 1.2, y + 2.4))  # The heel's bottom
    path.quadTo(QPointF(x - 3.6, y + 2.4), QPointF(x - 3.4, y))  # Round heel
    path.quadTo(QPointF(x - 3.2, y - 2.4), QPointF(x - 0.6, y - 2.4))  # Up and over its top
    path.quadTo(QPointF(x + 4.0, y - 2.6), QPointF(x + 7.8, y - 1.6))  # The toe, long and level
    path.quadTo(QPointF(x + 10.8, y - 1.0), QPointF(x + 10.0, y + 0.4))  # Its point, turned up
    path.quadTo(QPointF(x + 9.2, y + 2.4), QPointF(x + 6.0, y + 2.4))  # Under the toe
    path.closeSubpath()  # Back along the sole to the heel
    return path


def paint_legs(p: QPainter, hips: QPointF, phase: float, kick: float = 0.0):
    """Two legs from under a label, swinging opposite ways (phase: radians), each in a red sneaker pointing
    forward (+x); kick (0 .. 1): its front leg swung up forward that much, the other a little back."""
    swing = math.sin(phase) * SWING_DEG
    for side, sign in ((-1, 1), (1, -1)):
        hip = QPointF(hips.x() + side * HIP_SPREAD, hips.y())
        a = math.radians(sign * swing)
        if kick:
            a = math.radians(-85 * kick if side > 0 else 14 * kick)
        foot = QPointF(hip.x() - math.sin(a) * LEG_LENGTH, hip.y() + math.cos(a) * LEG_LENGTH)
        pen = QPen(LEG_COLOR, 2.2)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        p.drawLine(hip, foot)
        shoe = shoe_path(foot)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(SHOE_SOLE)
        p.drawPath(shoe.translated(0, 0.9))
        p.setBrush(SHOE_COLOR)
        p.drawPath(shoe)
        p.setPen(QPen(SHOE_STRAP, 1.6))
        p.drawLine(QPointF(foot.x() + 1.2, foot.y() - 2.0), QPointF(foot.x() + 1.6, foot.y() + 2.2))


def paint_figure(p: QPainter, center: QPointF, player: int, phase: float,
                 angle: float = 0.0, mirrored: bool = False, battery: str | None = None, kick: float = 0.0):
    """A label on its legs: centered on center, leaning by angle (degrees, clockwise), mirrored running left;
    kick: its front leg out (paint_legs). P1's has none: it doesn't walk (it's kicked about: the ball)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.translate(center)
    if mirrored:
        p.scale(-1, 1)
    p.rotate(angle)
    if player != 1:
        paint_legs(p, QPointF(0, LABEL_HEIGHT / 2 - 1), phase, kick)
    paint_label(p, QRectF(-LABEL_WIDTH / 2, -LABEL_HEIGHT / 2, LABEL_WIDTH, LABEL_HEIGHT), player,
                mirrored=mirrored, battery=battery)
    p.restore()


def paint_impact(p: QPainter, center: QPointF, t: float):
    """Where a kick lands: a burst of eight rays, growing and fading (t: 0 .. 1)."""
    p.save()
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setOpacity(1 - t)
    pen = QPen(STAR_COLOR, 2.2)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    for k in range(8):
        a = k * math.pi / 4
        d = QPointF(math.cos(a), math.sin(a))
        reach = 4 + 12 * t
        p.drawLine(center + d * reach, center + d * (reach + (5 if k % 2 else 8)))
    p.restore()


def fold(value: float, low: float, high: float) -> float:
    """value kept between low and high by bouncing off them (a ball's way along one axis)."""
    span = high - low
    if span <= 0:
        return low
    m = (value - low) % (2 * span)
    return low + (m if m <= span else 2 * span - m)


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


def ring_distances(length: float, spacing: float = RING_SPACING, clear: float = RING_CLEAR) -> list[float]:
    """Where along a run of this length its rings are: the last one on its place (length), the others every
    spacing back from there, none within clear of where it starts."""
    if length <= 0:
        return []
    count = int(max(0.0, length - clear) // spacing) + 1
    return [length - i * spacing for i in reversed(range(count))]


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
    stays: bool = False  # There, it stays on the page (its place in the row is elsewhere) instead of being back in it

    @property
    def length(self) -> float:
        return math.hypot(self.end.x() - self.start.x(), self.end.y() - self.start.y())

    def point(self, distance: float) -> QPointF:
        k = distance / self.length if self.length else 0
        return QPointF(self.start.x() + (self.end.x() - self.start.x()) * k,
                       self.start.y() + (self.end.y() - self.start.y()) * k)


@dataclass
class _Flight:
    """A kicked label's way: from start along direction (a unit vector), bouncing off bounds' edges."""
    start: QPointF
    direction: QPointF
    bounds: QRectF
    began: int  # The clock's ms
    spin: int  # +1 clockwise, -1 not
    impact: QPointF  # Where the kick landed

    def at(self, k: float) -> QPointF:
        """Where it is k (0 .. 1) of the way, easing out."""
        d = KNOCK_DISTANCE * (1 - (1 - k) ** 2)
        b = self.bounds
        return QPointF(fold(self.start.x() + self.direction.x() * d, b.left(), b.right()),
                       fold(self.start.y() + self.direction.y() * d, b.top(), b.bottom()))


@dataclass
class _Dash:
    """A dash forward, with rings laid along its way (as a run back's: ring_distances), collected as it passes."""
    start: QPointF
    end: QPointF
    began: int
    rings: list[float] = field(default_factory=list)  # Distances along the way
    collected: dict[float, int] = field(default_factory=dict)  # Ring -> when (ms)

    @property
    def length(self) -> float:
        d = self.end - self.start
        return math.hypot(d.x(), d.y())

    def traveled(self, k: float) -> float:
        return self.length * (1 - (1 - k) ** 2)

    def at(self, k: float) -> QPointF:
        return self.point(self.traveled(k))

    def point(self, distance: float) -> QPointF:
        f = distance / self.length if self.length else 0
        return self.start + (self.end - self.start) * f


@dataclass
class _Walker:
    at: QPointF  # Its label's middle
    direction: tuple[float, float] = (0.0, 0.0)  # Where it walks (the reader's walked); 0, 0: it stands
    mirrored: bool = False  # Facing left (its last way, before its right stick turned it)
    angle: float | None = None  # Where its right stick last pointed (degrees, clockwise from facing right: down
    # is 90), kept once let go; None: never turned
    stride: float = 0.0  # Its legs' turns so far
    run: _Run | None = None  # Running back to its place
    kicking: int | None = None  # When it kicked (the clock's ms), while its leg is out
    flight: _Flight | None = None  # Kicked: flying off
    dashing: _Dash | None = None  # Dashing forward

    def facing(self) -> QPointF:
        """Where it faces (a unit vector): where its right stick turned it, else the way it last walked."""
        if self.angle is not None:
            a = math.radians(self.angle)
            return QPointF(math.cos(a), math.sin(a))
        return QPointF(-1.0 if self.mirrored else 1.0, 0.0)


class ControllerStage(QWidget):
    """The layer the labels off their row are drawn on (see the module's docstring). bar: the ControllerBar, asked
    for a label's player, its place in the row and its last press's glyph."""

    def __init__(self, root: QWidget, bar):
        super().__init__(root)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._bar = bar
        self._walkers: dict[int, _Walker] = {}  # Controller -> its label off the row
        self._sparkles: list[tuple[QPointF, int]] = []  # A dash's rings' sparkles left fading (where, when)
        self._clock = QElapsedTimer()
        self._clock.start()
        self._last_tick = 0
        self._timer = QTimer(self)
        self._timer.setInterval(FRAME_MS)
        self._timer.timeout.connect(self._tick)
        self.hide()

    # --- what's off the row ---

    def walk(self, controller: int, x: float, y: float):
        """Its player's direction (x, y: -1 .. 1, down positive; 0, 0: it stands): off its place at the first step.
        One running back is caught and walks from where it is."""
        walker = self._walkers.get(controller)
        if walker is None:
            if (x, y) == (0.0, 0.0):
                return
            walker = self._walkers[controller] = _Walker(self._home(controller))
        elif walker.run is not None:
            walker.at = self._run_at(walker.run)
            walker.run = None
        walker.direction = (x, y)
        if x and walker.angle is None:  # (Turned by its right stick: it keeps pointing that way, walking or not)
            walker.mirrored = x < 0
        self._wake()

    def aim(self, controller: int, x: float, y: float):
        """Its player's right stick (x, y as walk's; 0, 0: let go): its label turns to point where it points, all
        the way round (upside down too), off its place at the first push; let go, it keeps that angle. One running
        back is caught, as by walk()."""
        if (x, y) == (0.0, 0.0):
            return  # (Let go: as it is)
        walker = self._walkers.get(controller)
        if walker is None:
            walker = self._walkers[controller] = _Walker(self._home(controller))
            self._wake()
        elif walker.run is not None:
            walker.at = self._run_at(walker.run)
            walker.run = None
            self._wake()
        walker.angle = math.degrees(math.atan2(y, x))
        walker.mirrored = False
        self.update()

    def run_home(self, controller: int):
        """From where it is, running back to its place (collecting rings), then back in its row."""
        walker = self._walkers.get(controller)
        if walker is None or walker.run is not None:
            return
        walker.direction, walker.angle = (0.0, 0.0), None
        run = _Run(QPointF(walker.at), self._home(controller), self._clock.elapsed())
        run.rings = ring_distances(run.length)
        walker.run = run
        self._wake()

    def angle(self, controller: int) -> float:
        """Its label's turn (degrees, clockwise from facing right; 0: upright, or never turned)."""
        walker = self._walkers.get(controller)
        return walker.angle if walker is not None and walker.angle is not None else 0.0

    def kick(self, controller: int):
        """Its player's two triggers: its label kicks (its front leg out, KICK_MS), and the label it faces
        (within KICK_CONE of where it faces) and touches (within KICK_REACH), P1's too, in its row or not, flies
        off away from it, spinning, bouncing off the page's edges and landing at least EDGE_MARGIN inside them
        (one can get behind it to kick it back: P1's makes a ball), where it stays."""
        now = self._clock.elapsed()
        kicker = self._walkers.get(controller)
        if kicker is None:
            kicker = self._walkers[controller] = _Walker(self._home(controller))
        elif kicker.flight is not None or (kicker.kicking is not None and now - kicker.kicking < KICK_MS):
            return  # (Flying, or its leg still out)
        if kicker.run is not None:
            kicker.at, kicker.run = self._run_at(kicker.run), None
        kicker.kicking = now
        origin, facing = self.position(controller), kicker.facing()
        best = None
        for other in self._bar.order():
            if other == controller:
                continue
            there = self.position(other) or self._home(other)
            d = there - origin
            distance = math.hypot(d.x(), d.y())
            if distance > KICK_REACH:
                continue
            if distance:
                cos = (d.x() * facing.x() + d.y() * facing.y()) / distance
                if cos < math.cos(math.radians(KICK_CONE)):
                    continue
            if best is None or distance < best[0]:
                best = (distance, other, there, d)
        if best is not None:
            distance, other, there, d = best
            target = self._walkers.get(other)
            if target is None:
                target = self._walkers[other] = _Walker(QPointF(there))
            target.run = target.dashing = None
            away = QPointF(d.x() / distance, d.y() / distance) if distance else facing
            inside = self._bounds().adjusted(EDGE_MARGIN, EDGE_MARGIN, -EDGE_MARGIN, -EDGE_MARGIN)
            start = QPointF(min(max(there.x(), inside.left()), inside.right()),
                            min(max(there.y(), inside.top()), inside.bottom()))
            target.flight = _Flight(start, away, inside, now, 1 if away.x() >= 0 else -1, (origin + there) / 2)
            target.at = start
        self._wake()
        self._bar.update()

    def dash(self, controller: int):
        """Its player's two shoulder buttons: its label dashes DASH_DISTANCE forward (where it faces) in
        DASH_MS, kept on the page."""
        walker = self._walkers.get(controller)
        if walker is None:
            walker = self._walkers[controller] = _Walker(self._home(controller))
        elif walker.flight is not None or walker.dashing is not None:
            return
        if walker.run is not None:
            walker.at, walker.run = self._run_at(walker.run), None
        b = self._bounds()
        end = walker.at + walker.facing() * DASH_DISTANCE
        end = QPointF(min(max(end.x(), b.left()), b.right()), min(max(end.y(), b.top()), b.bottom()))
        walker.dashing = _Dash(QPointF(walker.at), end, self._clock.elapsed())
        walker.dashing.rings = ring_distances(walker.dashing.length, DASH_RING_SPACING, DASH_RING_CLEAR)
        self._wake()
        self._bar.update()

    def swap(self, a: int, b: int, a_was: QPointF, b_was: QPointF, a_off_row: bool, b_off_row: bool):
        """Two labels trade places (the combo: one became P1, the other took its number): each dashes to where the
        other was (a_was, b_was: where they stood), collecting the rings along its way (a dash's), and is there:
        back in its row if the other stood in its row (whose place it takes), else standing on the page there."""
        now = self._clock.elapsed()
        for me, start, end, ends_off_row in ((a, a_was, b_was, b_off_row), (b, b_was, a_was, a_off_row)):
            old = self._walkers.get(me)
            walker = _Walker(QPointF(start))
            if old is not None:
                walker.angle, walker.mirrored = old.angle, old.mirrored
            walker.run = _Run(QPointF(start), QPointF(end), now, stays=ends_off_row)
            walker.run.rings = ring_distances(walker.run.length, DASH_RING_SPACING, DASH_RING_CLEAR)
            self._walkers[me] = walker
        self._wake()
        self._bar.update()

    def keep(self, controllers):
        """Only these controllers' labels: the others' (unplugged) are gone at once."""
        for controller in [c for c in self._walkers if c not in controllers]:
            del self._walkers[controller]
        if not self._walkers:
            self._timer.stop()
            self.hide()
        self.update()

    def off_row(self, controller: int) -> bool:
        return controller in self._walkers

    def position(self, controller: int) -> QPointF | None:
        """Where its label's middle is now (None: in its row)."""
        walker = self._walkers.get(controller)
        if walker is None:
            return None
        now = self._clock.elapsed()
        if walker.flight is not None:
            return walker.flight.at(min(1.0, (now - walker.flight.began) / FLIGHT_MS))
        if walker.dashing is not None:
            return walker.dashing.at(min(1.0, (now - walker.dashing.began) / DASH_MS))
        return self._run_at(walker.run) if walker.run is not None else QPointF(walker.at)

    def rings_left(self, controller: int) -> int:
        walker = self._walkers.get(controller)
        run = walker.run if walker is not None else None
        return 0 if run is None else len([d for d in run.rings if d not in run.collected])

    def _wake(self):
        root = self.parentWidget()
        self.setGeometry(root.rect())
        self.show()
        self.raise_()
        if not self._timer.isActive():
            self._last_tick = self._clock.elapsed()
            self._timer.start()
        self.update()

    def _home(self, controller: int) -> QPointF:
        """Its place in the row, here."""
        return QPointF(self._bar.mapTo(self.parentWidget(), self._bar.slot_center(controller).toPoint()))

    def _run_at(self, run: _Run) -> QPointF:
        traveled = (self._clock.elapsed() - run.began) / 1000 * RUN_SPEED
        return pose(run.start, run.end, traveled)[0]

    def _bounds(self) -> QRectF:
        """Where a walking label's middle can be: the whole page, its label and legs inside."""
        return QRectF(self.rect()).adjusted(LABEL_WIDTH / 2, LABEL_HEIGHT / 2, -LABEL_WIDTH / 2,
                                            -(LABEL_HEIGHT / 2 + LEG_LENGTH + 3))

    # --- time ---

    def _tick(self):
        now = self._clock.elapsed()
        seconds, self._last_tick = (now - self._last_tick) / 1000, now
        bounds = self._bounds()
        busy = False
        for controller, walker in list(self._walkers.items()):
            run = walker.run
            if walker.kicking is not None:
                if now - walker.kicking < max(KICK_MS, IMPACT_MS):
                    busy = True
                else:
                    walker.kicking = None
            if walker.flight is not None:
                busy = True
                if now - walker.flight.began >= max(FLIGHT_MS, IMPACT_MS):
                    walker.at, walker.flight = walker.flight.at(1.0), None  # Landed: it stays there
            elif walker.dashing is not None:
                busy = True
                dash = walker.dashing
                k = min(1.0, (now - dash.began) / DASH_MS)
                traveled = dash.traveled(k)
                for d in dash.rings:
                    if d <= traveled + 0.5 and d not in dash.collected:
                        dash.collected[d] = now
                if k < 1:
                    walker.stride += RUN_HZ * seconds
                else:  # There: free to move again at once, the last rings' sparkles left fading on their own
                    self._sparkles += [(dash.point(d), t) for d, t in dash.collected.items() if now - t < SPARKLE_MS]
                    walker.at, walker.dashing = dash.end, None
            elif run is not None:
                busy = True
                traveled = (now - run.began) / 1000 * RUN_SPEED
                for d in run.rings:
                    if d <= traveled and d not in run.collected:
                        run.collected[d] = now
                if traveled >= run.length and run.arrived is None:
                    run.arrived = now
                if run.arrived is not None and now - run.arrived >= max(SETTLE_MS, SPARKLE_MS):
                    if run.stays:  # Where the other stood on the page: it stays there
                        walker.at, walker.run = QPointF(run.end), None
                    else:
                        del self._walkers[controller]  # Back in its row
                    self._bar.update()
            elif walker.direction != (0.0, 0.0):
                busy = True
                x, y = walker.direction
                at = walker.at + QPointF(x, y) * (WALK_SPEED * seconds)
                walker.at = QPointF(min(max(at.x(), bounds.left()), bounds.right()),
                                    min(max(at.y(), bounds.top()), bounds.bottom()))
                walker.stride += math.hypot(x, y) * WALK_HZ * seconds
        self._sparkles = [(at, t) for at, t in self._sparkles if now - t < SPARKLE_MS]
        if not busy and not self._sparkles:
            self._timer.stop()
        if not self._walkers and not self._sparkles:
            self.hide()
        self.update()

    # --- painting ---

    def paintEvent(self, event):
        if not self._walkers and not self._sparkles:
            return
        p = QPainter(self)
        now = self._clock.elapsed()
        seconds = now / 1000
        for at, t in self._sparkles:
            paint_sparkle(p, at, (now - t) / SPARKLE_MS)
        for controller, walker in self._walkers.items():
            player = self._bar.player_of(controller)
            battery = self._bar.battery(controller)
            run = walker.run
            if walker.flight is not None:
                f = walker.flight
                k = min(1.0, (now - f.began) / FLIGHT_MS)
                if now - f.began < IMPACT_MS:
                    paint_impact(p, f.impact, (now - f.began) / IMPACT_MS)
                at = f.at(k) - QPointF(0, math.sin(math.pi * k) * HOP)
                paint_figure(p, at, player, 0.0, self.angle(controller) + f.spin * 360 * k, walker.mirrored, battery)
            elif walker.dashing is not None:
                dash = walker.dashing
                for d in dash.rings:
                    if d not in dash.collected:
                        paint_ring(p, dash.point(d), seconds)
                    elif now - dash.collected[d] < SPARKLE_MS:
                        paint_sparkle(p, dash.point(d), (now - dash.collected[d]) / SPARKLE_MS)
                at = self.position(controller)
                moving = now - dash.began < DASH_MS
                paint_figure(p, at, player, walker.stride * 2 * math.pi if moving else 0.0, self.angle(controller),
                             walker.mirrored, battery)
            elif run is None:
                phase = walker.stride * 2 * math.pi if walker.direction != (0.0, 0.0) else 0.0
                at = walker.at
                kick = 0.0
                if walker.kicking is not None and now - walker.kicking < KICK_MS:
                    kick = math.sin(math.pi * (now - walker.kicking) / KICK_MS)
                    phase = 0.0
                paint_figure(p, at, player, phase, self.angle(controller), walker.mirrored, battery, kick)
            else:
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
                paint_figure(p, at, player, phase, angle, mirrored, battery)
            self._bar.paint_glyph_over(p, controller, QPointF(at.x(), at.y() - LABEL_HEIGHT / 2 - GLYPH_ABOVE))
        p.end()
