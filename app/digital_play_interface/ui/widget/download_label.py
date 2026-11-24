"""The Download button's label: on the left, the logo of where the game comes from
(Proton Drive, Steam) and "Download"; on the right, the size of what it gets, or while it's
being asked, a spinning ring.

Painted over the Play button (a child covering it, transparent to the mouse) instead
of being the button's own text and icon: every position is ours, so nothing moves when
the size arrives and the ring's centre is exactly the middle of the space between the
number and the unit ("33.6 MB"). The font is the button's (monospaced).

    | [logo] Download            [size: 8 characters, right-aligned] |
      <- the button's padding                    the button's padding ->
"""

from PyQt6.QtCore import QPointF, QRectF, QSize, Qt, QVariantAnimation
from PyQt6.QtGui import QColor, QIcon, QPainter, QPen
from PyQt6.QtWidgets import QPushButton, QWidget

SIZE_CHARS = 8          # The longest button_size() ("999.9 GB")
SPACE_IN_SIZE = 5       # The space's place in it ("999.9| GB")
SPIN_MS = 900           # One turn of the ring
PADDING = 12            # From the button's edges (as its style's: padding 6px 12px)
ICON_GAP = 6            # Between the logo and "Download"
DISABLED_TEXT = "#666666"  # As the greyed-out Play button's (theme.PLAY_BTN_STYLE_DISABLED)


def button_size(n: int) -> str:
    """A size as Download shows it: always one decimal and a two-letter unit (KB, MB,
    GB, TB), so that right-aligned in its room, the dot and the unit always fall in the
    same columns ("  33.6 MB", " 617.3 MB", "  19.5 GB")."""
    for unit in ("KB", "MB", "GB"):
        n /= 1000
        if round(n, 1) < 1000:
            return f"{n:.1f} {unit}"
    return f"{n / 1000:.1f} TB"


class DownloadLabel(QWidget):
    def __init__(self, button: QPushButton):
        super().__init__(button)
        self._button = button
        self._icon = QIcon()  # Where the game comes from
        self._size: int | None = None
        self._loading = False
        self._angle = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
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
        """icon: where the game comes from; size: None until known; loading: it's being
        asked (the ring spins where it will be)."""
        self._icon, self._size = icon, size
        self._loading = loading and size is None
        if self._loading and self._spin.state() != QVariantAnimation.State.Running:
            self._spin.start()
        elif not self._loading:
            self._spin.stop()
        self.update()

    def text(self) -> str:
        """What it reads on the right: the size ("  33.6 MB", 8 characters; blank until known)."""
        slot = button_size(self._size) if self._size is not None else ""
        return f"{slot:>{SIZE_CHARS}}"

    def spinning(self) -> bool:
        return self._spin.state() == QVariantAnimation.State.Running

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
        """(size text x, baseline y, logo rect, "Download" x, ring centre)."""
        fm = self._button.fontMetrics()
        icon = self._button.iconSize()
        width, height = self._button.width(), self._button.height()  # (Ours may not have followed yet)
        mid = height / 2
        logo = QRectF(PADDING, mid - icon.height() / 2, icon.width(), icon.height())
        word = logo.right() + ICON_GAP
        x = width - PADDING - fm.horizontalAdvance("9" * SIZE_CHARS)  # The size's room, on the right
        # The text's drawn middle (not its line's: no descenders here) on the logo's middle
        ink = fm.tightBoundingRect("Download 0123456789.KMGTB")
        baseline = mid - (ink.top() + ink.bottom() + 1) / 2
        space_x = x + fm.horizontalAdvance("9" * SPACE_IN_SIZE)
        ring = QPointF(space_x + fm.horizontalAdvance(" ") / 2, mid)
        return x, baseline, logo, word, ring

    def ring_centre(self) -> QPointF:
        return self._layout()[4]

    def paintEvent(self, event):
        enabled = self._button.isEnabled()
        color = QColor("white" if enabled else DISABLED_TEXT)
        x, baseline, logo, word, ring = self._layout()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setFont(self._button.font())
            p.setPen(color)
            p.drawText(QPointF(word, baseline), "Download")
            p.drawText(QPointF(x, baseline), self.text())
            mode = QIcon.Mode.Normal if enabled else QIcon.Mode.Disabled
            if not self._icon.isNull():
                p.drawPixmap(logo.toRect(), self._icon.pixmap(QSize(int(logo.width()), int(logo.height())), mode))
            if self._loading:
                r = self._button.fontMetrics().ascent() * 0.42
                pen = QPen(color, max(1.5, r / 3))
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                # A 3/4 ring turning clockwise (Qt angles: 1/16 degree, counter-clockwise)
                p.drawArc(QRectF(ring.x() - r, ring.y() - r, 2 * r, 2 * r), int(-self._angle * 16), 270 * 16)
