"""Dropbox sync status: the colour of the border around the backup table.

The saves backed up in that table live in Dropbox. Green: synced, blue (pulsing):
syncing, yellow: paused, red: error, no border: Dropbox not running (or
unknown). Hovering the table's header shows the status as text.
"""

from PyQt6.QtCore import QEvent, QPoint, QRect, QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from save.dropbox import SyncStatus
from ..theme import SYNC_BLUE
from .info_table import CORNER_RADIUS

# None: no border
STATUS_COLORS = {
    SyncStatus.OK: "#2e7d32",       # Green - synced (the Play button's green)
    SyncStatus.SYNC: SYNC_BLUE,     # Blue - syncing
    SyncStatus.PAUSED: "#a8860b",   # Yellow - paused
    SyncStatus.ERROR: "#b03a2e",    # Red - error
    SyncStatus.OFFLINE: None,       # Dropbox not running
    SyncStatus.UNKNOWN: None,       # Unknown
}

STATUS_TOOLTIPS = {
    SyncStatus.OK: "Dropbox: Synced",
    SyncStatus.SYNC: "Dropbox: Syncing...",
    SyncStatus.PAUSED: "Dropbox: Paused",
    SyncStatus.ERROR: "Dropbox: Sync Error",
    SyncStatus.OFFLINE: "Dropbox: Not running",
    SyncStatus.UNKNOWN: "Dropbox: Unknown",
}

BORDER_PIXELS = 1  # Physical pixels: a hairline at any screen scale
_TRACKED = (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide,
            QEvent.Type.LayoutRequest)
PULSE_INTERVAL_MS = 50
PULSE_MIN = 0.35  # Opacity of the colour at the bottom of a pulse


class DropboxBorder(QWidget):
    """Laid over a table (same size, mouse passes through): a rounded border in
    the Dropbox status colour. The table keeps it sized (place()).

    Inside a ScaledHost the page is drawn at 1280x720 then stretched, so a 1px
    line would blur (1.5px at 1080p) and look thinner on some sides. There the
    border moves onto the host's viewport and is drawn in screen pixels, its
    edges on whole pixels, following the table (event filters)."""

    def __init__(self, table: QWidget):
        super().__init__(table)
        self._table = table
        self._status = SyncStatus.OFFLINE
        self._pulse_opacity = 1.0
        self._pulse_direction = -1
        self._pulse_timer_id = None
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self._view = None
        self._radius = (CORNER_RADIUS, CORNER_RADIUS)
        self._watched: list[QWidget] = []
        table.installEventFilter(self)
        self.place()

    @property
    def status(self) -> SyncStatus:
        return self._status

    def tooltip(self) -> str:
        return STATUS_TOOLTIPS.get(self._status, "Dropbox")

    def color(self) -> QColor | None:
        """Current border colour (None: no border)."""
        css = STATUS_COLORS.get(self._status)
        if not css:
            return None
        color = QColor(css)
        color.setAlphaF(self._pulse_opacity if self._status == SyncStatus.SYNC else 1.0)
        return color

    def _find_view(self):
        proxy = self._table.window().graphicsProxyWidget()
        if proxy is not None and proxy.scene() is not None and proxy.scene().views():
            return proxy.scene().views()[0]
        return None

    def _attach(self, view):
        """Move onto the host's viewport, watching the table, its ancestors and the view."""
        for w in self._watched:
            w.removeEventFilter(self)
        self._view = view
        self.setParent(view.viewport())
        self._watched = []
        w = self._table
        while w is not None:
            self._watched.append(w)
            w = w.parentWidget()
        self._watched.append(view)
        for w in self._watched[1:]:  # The table already has its filter
            w.installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() in _TRACKED:
            self.place()
        return False

    def place(self):
        view = self._find_view()
        if view is None:
            if self._view is not None:  # Left the host
                self._view = None
                self.setParent(self._table)
            self.setGeometry(self._table.rect())
            self.setVisible(True)
            self.raise_()
            return
        if view is not self._view:
            self._attach(view)
        sx, sy = view.scales
        origin = self._table.mapTo(self._table.window(), QPoint(0, 0))
        left, top = round(origin.x() * sx), round(origin.y() * sy)
        right = round((origin.x() + self._table.width()) * sx)
        bottom = round((origin.y() + self._table.height()) * sy)
        self.setGeometry(QRect(left, top, right - left, bottom - top))
        self._radius = (CORNER_RADIUS * sx, CORNER_RADIUS * sy)
        self.setVisible(self._table.isVisible())
        self.raise_()
        self.update()

    def set_status(self, status: SyncStatus):
        if status == self._status:
            return
        self._status = status
        if status == SyncStatus.SYNC and self._pulse_timer_id is None:
            self._pulse_timer_id = self.startTimer(PULSE_INTERVAL_MS)
        elif status != SyncStatus.SYNC and self._pulse_timer_id is not None:
            self.killTimer(self._pulse_timer_id)
            self._pulse_timer_id = None
            self._pulse_opacity = 1.0
        self.update()

    def timerEvent(self, event):
        if event.timerId() != self._pulse_timer_id:
            return super().timerEvent(event)
        # Pulse between PULSE_MIN and full colour while syncing
        self._pulse_opacity += self._pulse_direction * 0.05
        if self._pulse_opacity <= PULSE_MIN:
            self._pulse_opacity, self._pulse_direction = PULSE_MIN, 1
        elif self._pulse_opacity >= 1.0:
            self._pulse_opacity, self._pulse_direction = 1.0, -1
        self.update()

    def paintEvent(self, event):
        color = self.color()
        if color is None:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            width = BORDER_PIXELS / self.devicePixelRatioF()  # Logical width of one screen pixel
            p.setPen(QPen(color, width))
            p.setBrush(Qt.BrushStyle.NoBrush)
            half = width / 2
            rx, ry = self._radius if self._view is not None else (CORNER_RADIUS, CORNER_RADIUS)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(half, half, -half, -half), rx, ry)
