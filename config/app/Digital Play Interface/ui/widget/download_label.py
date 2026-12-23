"""The Download button: where the Play button is, for a game that is nowhere here. One blue button
per source it can come from (Proton Drive / Steam / qBittorrent: its logo; a place that has the
game, another machine's or a drive: a dot in its colour, as the storage panel's row), sharing the
room equally, and on the right, the size of what it gets (not a button), or while it's being asked,
a spinning ring. Pressing a source starts the download; the buttons then merge into one Cancel
button filled as the job goes (it cancels: back to the sources). A download that would leave a hard drive
nearly full (StoragePanel.leaves_too_little()) asks first: the whole button turns red, Confirm on the left, the
space it would leave on the right instead of the size; pressed, it starts.

Painted over the Play button (a child covering it) instead of being its own text and icon: every
position is ours, so nothing moves when the size arrives and the ring's centre is exactly the
middle of the space between the number and the unit ("33.6 MB"). The font is the button's
(monospaced). The controller reaches it as the Play button: left and right go from source to
source (move()), A presses the one it is on (activate()).

    | [source] [source] [source]           [size: 8 characters, right-aligned]|
                                          its right edge (SIZE_INDENT from it) ->
"""

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import QPushButton, QWidget

from ..theme import DELETE_BUTTON_CONFIRM, INSTALL_BUTTON_BLUE, INSTALL_BUTTON_BLUE_HOVER, SETUP_BUTTON_GREY

SIZE_CHARS = 8          # The longest button_size() ("999.9 GB")
SPACE_IN_SIZE = 5       # The space's place in it ("999.9| GB")
SPIN_MS = 900           # One turn of the ring
SIZE_INDENT = 0        # The size from the button's right edge: right-aligned there (BUTTON_SPACING from Change Art)
SOURCE_GAP = 4          # Between two sources
SIZE_GAP = 8            # Between the sources and the size
RADIUS = 4              # The buttons' corners (as the theme's)
DISABLED_TEXT = "#666666"  # As the greyed-out Play button's (theme.PLAY_BTN_STYLE_DISABLED)
PROGRESS_FILL = "#3d9cf0"  # The Cancel button's done part


def button_size(n: int) -> str:
    """A size as Download shows it: always one decimal and a two-letter unit (KB, MB,
    GB, TB), so that right-aligned in its room, the dot and the unit always fall in the
    same columns ("  33.6 MB", " 617.3 MB", "  19.5 GB")."""
    for unit in ("KB", "MB", "GB"):
        n /= 1000
        if round(n, 1) < 1000:
            return f"{n:.1f} {unit}"
    return f"{n / 1000:.1f} TB"


MIN_SOURCE_WIDTH = 24   # A source's button at least (its logo and some room)


def download_width(button: QPushButton) -> int:
    """The Play button's width for Download with three sources and the size."""
    fm = button.fontMetrics()
    return round(SIZE_INDENT + 3 * MIN_SOURCE_WIDTH + 2 * SOURCE_GAP + SIZE_GAP + fm.horizontalAdvance("9" * SIZE_CHARS))


class DownloadLabel(QWidget):
    chosen = pyqtSignal(int)        # A source pressed: its index
    cancel_requested = pyqtSignal()  # The Cancel button pressed

    def __init__(self, button: QPushButton):
        super().__init__(button)
        self._button = button
        self._sources: list[QIcon | str] = []  # Each source: its logo, or its dot's colour
        self._enabled = True  # The sources can be pressed (a place picked, no other job running)
        self._job: float | None | bool = False  # A job for this game: its fraction (None: not known); False: none
        self._confirm: tuple[int, int] | None = None  # Asking first: (the source pressed, what it would leave free)
        self._size: int | None = None
        self._loading = False
        self._angle = 0.0
        self._hover = -1  # The source under the mouse (-1: none; the Cancel button is 0)
        self._focus = 0   # The source the controller is on
        self._focused = False
        self.setMouseTracking(True)
        self._spin = QVariantAnimation(self)
        self._spin.setStartValue(0.0)
        self._spin.setEndValue(360.0)
        self._spin.setDuration(SPIN_MS)
        self._spin.setLoopCount(-1)
        self._spin.valueChanged.connect(self._on_spin)
        button.installEventFilter(self)
        self.hide()

    # --- state ---

    def set_content(self, icon: QIcon, size: int | None, loading: bool):
        """One source (its logo); size: None until known; loading: it's being asked (the ring spins where it
        will be)."""
        self.set_sources([icon], size, loading)

    def set_sources(self, sources: list[QIcon | str], size: int | None, loading: bool, enabled: bool = True,
                    job: float | None | bool = False, confirm: tuple[int, int] | None = None):
        """sources: each one's logo, or its dot's colour; enabled: they can be pressed; job: the download
        running for this game (its fraction, None: not known; False: none); confirm: a source pressed once
        that asks first (its index, the bytes it would leave free)."""
        self._sources, self._enabled, self._job = list(sources), enabled, job
        self._confirm = confirm if job is False and confirm is not None and 0 <= confirm[0] < len(sources) else None
        self._size = size
        self._focus = min(self._focus, max(0, len(self._sources) - 1))
        self._loading = loading and size is None
        if self._loading and self._spin.state() != QVariantAnimation.State.Running:
            self._spin.start()
        elif not self._loading:
            self._spin.stop()
        self.update()

    def set_progress(self, fraction: float | None):
        """The running job's progress (the Cancel button's fill)."""
        if self._job is not False:
            self._job = fraction
            self.update()

    def set_focused(self, focused: bool):
        if focused != self._focused:
            self._focused = focused
            self.update()

    def text(self) -> str:
        """What it reads on the right: the size ("  33.6 MB", 8 characters; blank until known); asking first: what
        it would leave free."""
        shown = self._confirm[1] if self._confirm is not None else self._size
        slot = button_size(shown) if shown is not None else ""
        return f"{slot:>{SIZE_CHARS}}"

    def spinning(self) -> bool:
        return self._spin.state() == QVariantAnimation.State.Running

    def usable(self) -> bool:
        """Something can be pressed: a source (a place picked, no other job running), Confirm or Cancel."""
        return self._job is not False or (self._enabled and bool(self._sources))

    def confirming(self) -> bool:
        return self._confirm is not None

    def _single(self) -> bool:
        """One button: Cancel, or Confirm."""
        return self._job is not False or self._confirm is not None

    def count(self) -> int:
        """How many buttons it has now (one: Cancel while a job runs, Confirm while it asks)."""
        return 1 if self._single() else len(self._sources)

    # --- controller ---

    def move(self, step: int) -> bool:
        """Left (-1) / right (+1) from source to source. False: past the first or the last (the focus leaves)."""
        target = self._focus + step
        if self._single() or not 0 <= target < len(self._sources):
            return False
        self._focus = target
        self.update()
        return True

    def activate(self):
        """A on it: the source it is on (or Cancel, Confirm)."""
        self._press(0 if self._single() else self._focus)

    def _press(self, index: int):
        if self._job is not False:
            self.cancel_requested.emit()
        elif self._confirm is not None:
            self.chosen.emit(self._confirm[0])  # Pressed again: it starts
        elif self._enabled and 0 <= index < len(self._sources):
            self.chosen.emit(index)

    # --- mouse ---

    def mousePressEvent(self, event):
        index = self._hit(event.position())
        if index >= 0 and event.button() == Qt.MouseButton.LeftButton:
            self._press(index)
        event.accept()  # (Never the button's own click: the sources are the buttons)

    def mouseMoveEvent(self, event):
        index = self._hit(event.position())
        if index != self._hover:
            self._hover = index
            self.update()

    def leaveEvent(self, event):
        self._hover = -1
        self.update()
        super().leaveEvent(event)

    def _hit(self, pos: QPointF) -> int:
        for i, rect in enumerate(self._rects()):
            if rect.contains(pos):
                return i
        return -1

    def hideEvent(self, event):
        self._spin.stop()
        super().hideEvent(event)

    def showEvent(self, event):
        self.setGeometry(self._button.rect())
        if self._loading:
            self._spin.start()
        super().showEvent(event)

    def eventFilter(self, obj, event):
        if obj is self._button and event.type() == event.Type.Resize:
            self.setGeometry(self._button.rect())
        return False

    def _on_spin(self, angle):
        self._angle = float(angle)
        self.update()

    # --- layout and painting ---

    def _layout(self) -> tuple[float, float, QRectF, float, QPointF]:
        """(size text x, baseline y, the sources' room, its right edge, ring centre)."""
        fm = self._button.fontMetrics()
        width, height = self._button.width(), self._button.height()  # (Ours may not have followed yet)
        mid = height / 2
        x = width - SIZE_INDENT - fm.horizontalAdvance("9" * SIZE_CHARS)  # The size's room, on the right
        ink = fm.tightBoundingRect("Cancel 0123456789.KMGTB%")
        baseline = mid - (ink.top() + ink.bottom() + 1) / 2
        space_x = x + fm.horizontalAdvance("9" * SPACE_IN_SIZE)
        ring = QPointF(space_x + fm.horizontalAdvance(" ") / 2, mid)
        room = QRectF(0, 0, max(0.0, x - SIZE_GAP), height)
        return x, baseline, room, room.right(), ring

    def ring_centre(self) -> QPointF:
        return self._layout()[4]

    def _rects(self) -> list[QRectF]:
        """Each button's rectangle (the Cancel button: all the room)."""
        room = self._layout()[2]
        n = self.count()
        if n == 0:
            return []
        width = (room.width() - (n - 1) * SOURCE_GAP) / n
        return [QRectF(room.left() + i * (width + SOURCE_GAP), room.top(), width, room.height()) for i in range(n)]

    def paintEvent(self, event):
        x, baseline, room, _, ring = self._layout()
        fm = self._button.fontMetrics()
        icon_size = self._button.iconSize()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setFont(self._button.font())
            rects = self._rects()
            if self._job is not False:
                self._paint_cancel(p, rects[0], baseline)
            elif self._confirm is not None:  # The whole button red, as Delete's Confirm
                self._fill(p, QRectF(self.rect()), DELETE_BUTTON_CONFIRM)
                p.setPen(QColor("white"))
                p.drawText(QPointF(rects[0].center().x() - fm.horizontalAdvance("Confirm") / 2, baseline), "Confirm")
            for i, rect in enumerate(rects if not self._single() else []):
                lit = self._enabled and (i == self._hover or (self._focused and i == self._focus))
                self._fill(p, rect, INSTALL_BUTTON_BLUE_HOVER if lit else INSTALL_BUTTON_BLUE if self._enabled
                           else SETUP_BUTTON_GREY)
                source = self._sources[i]
                if isinstance(source, QIcon):
                    logo = QRectF(rect.center().x() - icon_size.width() / 2, rect.center().y() - icon_size.height() / 2,
                                  icon_size.width(), icon_size.height())
                    mode = QIcon.Mode.Normal if self._enabled else QIcon.Mode.Disabled
                    if not source.isNull():
                        p.drawPixmap(logo.toRect(), source.pixmap(QSize(icon_size.width(), icon_size.height()), mode))
                else:  # A place: a dot in its colour
                    r = fm.ascent() * 0.42
                    p.setOpacity(1.0 if self._enabled else 0.45)
                    p.setPen(QPen(QColor(255, 255, 255, 170), 1.2))
                    p.setBrush(QColor(source))
                    p.drawEllipse(rect.center(), r, r)
                    p.setOpacity(1.0)
            color = QColor("white" if self._enabled or self._job is not False else DISABLED_TEXT)
            p.setPen(color)
            p.drawText(QPointF(x, baseline), self.text())
            if self._loading:
                r = fm.ascent() * 0.42
                pen = QPen(color, max(1.5, r / 3))
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.setBrush(Qt.BrushStyle.NoBrush)
                # A 3/4 ring turning clockwise (Qt angles: 1/16 degree, counter-clockwise)
                p.drawArc(QRectF(ring.x() - r, ring.y() - r, 2 * r, 2 * r), int(-self._angle * 16), 270 * 16)

    def _fill(self, p: QPainter, rect: QRectF, color: str):
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawRoundedRect(rect, RADIUS, RADIUS)

    def _paint_cancel(self, p: QPainter, rect: QRectF, baseline: float):
        lit = self._hover == 0 or self._focused
        self._fill(p, rect, INSTALL_BUTTON_BLUE_HOVER if lit else INSTALL_BUTTON_BLUE)
        if isinstance(self._job, float):
            clip = QPainterPath()
            clip.addRoundedRect(rect, RADIUS, RADIUS)
            p.save()
            p.setClipPath(clip)
            p.fillRect(QRectF(rect.left(), rect.top(), rect.width() * max(0.0, min(1.0, self._job)), rect.height()),
                       QColor(PROGRESS_FILL))
            p.restore()
        text = "Cancel" + (f" {int(self._job * 100)}%" if isinstance(self._job, float) else "")
        p.setPen(QColor("white"))
        fm = self._button.fontMetrics()
        p.drawText(QPointF(rect.center().x() - fm.horizontalAdvance(text) / 2, baseline), text)
