"""The game's grid (vertical 2:3 box art from SteamGridDB), behind the detail buttons.

As wide as the Play/Setup/Change Art row, bottom-aligned with the panel's content,
so in a short window it reaches up over the hero. Drawn below the buttons (which
are slightly see-through) and ignores the mouse, so dragging the hero still moves
the window.
"""

from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QPainter, QPainterPath, QPixmap
from PyQt6.QtWidgets import QWidget

GRID_ASPECT = 900 / 600  # Height / width of SteamGridDB's vertical grids
CORNER_RADIUS = 4  # Same as the buttons


class GridArt(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._pixmap: QPixmap | None = None
        self._scaled: QPixmap | None = None  # _pixmap scaled to the current size
        self.hide()

    def set_pixmap(self, pixmap: QPixmap | None):
        self._pixmap = pixmap if pixmap and not pixmap.isNull() else None
        self._scaled = None
        self.setVisible(self._pixmap is not None)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._scaled = None

    def _scaled_pixmap(self) -> QPixmap:
        """Fills the widget (cropped if the art isn't exactly 2:3), at screen resolution."""
        dpr = self.devicePixelRatioF()
        if self._scaled is None or self._scaled.devicePixelRatio() != dpr:
            size = self.size() * dpr
            scaled = self._pixmap.scaled(
                size, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation,
            )
            x = (scaled.width() - size.width()) // 2
            y = (scaled.height() - size.height()) // 2
            scaled = scaled.copy(x, y, size.width(), size.height())
            scaled.setDevicePixelRatio(dpr)
            self._scaled = scaled
        return self._scaled

    def paintEvent(self, event):
        if not self._pixmap:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect())
        path = QPainterPath()
        path.addRoundedRect(rect, CORNER_RADIUS, CORNER_RADIUS)
        painter.setClipPath(path)
        painter.drawPixmap(rect, self._scaled_pixmap(), QRectF(self._scaled_pixmap().rect()))
