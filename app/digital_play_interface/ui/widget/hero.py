"""Hero image widget with gradient overlay.

Handles HiDPI displays by scaling to physical pixel size and setting
devicePixelRatio on pixmaps for sharp rendering.
"""

from PyQt6.QtCore import Qt, QRect, QRectF, QPoint
from PyQt6.QtGui import QPixmap, QPainter, QLinearGradient, QColor, QBrush
from PyQt6.QtWidgets import QWidget

from ..theme import BACKGROUND

HERO_HEIGHT = 350
HERO_CLEAR_HEIGHT = 250  # Height before gradient starts


class HeroWidget(QWidget):
    """Displays hero image with gradient fade to background."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hero_pixmap: QPixmap | None = None
        self._logo_pixmap: QPixmap | None = None
        self.setMinimumHeight(HERO_HEIGHT)

    def set_hero(self, pixmap: QPixmap | None):
        self._hero_pixmap = pixmap
        self.update()

    def set_logo(self, pixmap: QPixmap | None):
        self._logo_pixmap = pixmap
        self.update()

    def clear(self):
        self._hero_pixmap = None
        self._logo_pixmap = None
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        bg_color = QColor(BACKGROUND)
        dpr = self.devicePixelRatioF()

        # Draw hero or background
        if self._hero_pixmap and not self._hero_pixmap.isNull():
            # Scale to physical pixel size for sharp rendering
            physical_width = int(rect.width() * dpr)
            scaled = self._hero_pixmap.scaledToWidth(
                physical_width,
                Qt.TransformationMode.SmoothTransformation
            )
            scaled.setDevicePixelRatio(dpr)

            # Center vertically if taller than widget
            logical_height = scaled.height() / dpr
            y_offset = 0
            if logical_height > rect.height():
                y_offset = -(logical_height - rect.height()) / 2
            painter.drawPixmap(QRectF(0, y_offset, rect.width(), logical_height),
                             scaled, QRectF(scaled.rect()))

            # Gradient overlay at bottom
            gradient = QLinearGradient(0, HERO_CLEAR_HEIGHT, 0, HERO_HEIGHT)
            gradient.setColorAt(0, QColor(0, 0, 0, 0))
            gradient.setColorAt(1, bg_color)
            painter.fillRect(QRect(0, HERO_CLEAR_HEIGHT, rect.width(), HERO_HEIGHT - HERO_CLEAR_HEIGHT), gradient)
        else:
            painter.fillRect(rect, bg_color)

        # Draw logo centered horizontally at bottom of hero area
        if self._logo_pixmap and not self._logo_pixmap.isNull():
            logo_max_width = min(400, int(rect.width() * 0.6))
            logo_max_height = 100

            # Scale to physical size
            physical_max_w = int(logo_max_width * dpr)
            physical_max_h = int(logo_max_height * dpr)
            scaled_logo = self._logo_pixmap.scaled(
                physical_max_w, physical_max_h,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            scaled_logo.setDevicePixelRatio(dpr)

            logical_logo_w = scaled_logo.width() / dpr
            logical_logo_h = scaled_logo.height() / dpr
            # Center horizontally
            logo_x = (rect.width() - logical_logo_w) / 2
            logo_y = HERO_HEIGHT - logical_logo_h - 20
            painter.drawPixmap(QRectF(logo_x, logo_y, logical_logo_w, logical_logo_h),
                             scaled_logo, QRectF(scaled_logo.rect()))

        painter.end()


# Dim the hero behind the sidebar so the game list stays readable
SIDEBAR_SCRIM_ALPHA = 170


class HeroBackdrop(QWidget):
    """Window-wide background that draws the hero across the full width.

    Sits behind both the sidebar and the detail panel (which are transparent).
    The hero scrolls up with the detail panel via set_scroll_offset().
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hero_pixmap: QPixmap | None = None
        self._scaled_hero: QPixmap | None = None
        self._last_width = 0
        self._last_dpr = 1.0
        self._scroll_offset = 0
        self._scrim_widget: QWidget | None = None

    def set_hero(self, pixmap: QPixmap | None):
        self._hero_pixmap = pixmap
        self._scaled_hero = None
        self._last_width = 0
        self.update()

    def clear(self):
        self.set_hero(None)

    def set_scroll_offset(self, offset: int):
        if offset != self._scroll_offset:
            self._scroll_offset = offset
            self.update()

    def set_scrim_widget(self, widget: QWidget):
        """Dim the hero behind this widget (the sidebar)."""
        self._scrim_widget = widget
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        rect = self.rect()
        bg = QColor(BACKGROUND)
        painter.fillRect(rect, bg)

        dpr = self.devicePixelRatioF()
        if self._hero_pixmap and not self._hero_pixmap.isNull():
            if self._scaled_hero is None or rect.width() != self._last_width or dpr != self._last_dpr:
                scaled = self._hero_pixmap.scaledToWidth(
                    int(rect.width() * dpr), Qt.TransformationMode.SmoothTransformation
                )
                scaled.setDevicePixelRatio(dpr)
                self._scaled_hero = scaled
                self._last_width = rect.width()
                self._last_dpr = dpr

            top = -self._scroll_offset
            if top + HERO_HEIGHT > 0:
                painter.save()
                painter.setClipRect(QRect(0, 0, rect.width(), top + HERO_HEIGHT))
                painter.drawPixmap(0, top, self._scaled_hero)
                painter.restore()

                # Fade to background
                clear_y = top + HERO_CLEAR_HEIGHT
                gradient = QLinearGradient(0, clear_y, 0, top + HERO_HEIGHT)
                c = lambda a: QColor(bg.red(), bg.green(), bg.blue(), a)
                gradient.setColorAt(0, c(0))
                gradient.setColorAt(0.4, c(60))
                gradient.setColorAt(0.7, c(150))
                gradient.setColorAt(1, bg)
                painter.fillRect(QRect(0, clear_y, rect.width(), HERO_HEIGHT - HERO_CLEAR_HEIGHT), gradient)

        # Scrim behind the sidebar
        if self._scrim_widget is not None:
            scrim = QRect(self._scrim_widget.mapTo(self, QPoint(0, 0)), self._scrim_widget.size())
            painter.fillRect(scrim,
                             QColor(bg.red(), bg.green(), bg.blue(), SIDEBAR_SCRIM_ALPHA))

        painter.end()


class HeroBackgroundWidget(QWidget):
    """Detail-panel container: transparent, draws only the logo over the hero."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._logo_pixmap: QPixmap | None = None

    def set_logo(self, pixmap: QPixmap | None):
        self._logo_pixmap = pixmap
        self.update()

    def clear(self):
        self._logo_pixmap = None
        self.update()

    def paintEvent(self, event):
        if not self._logo_pixmap or self._logo_pixmap.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        dpr = self.devicePixelRatioF()
        width = self.width()

        logo_max_width = min(400, int(width * 0.6))
        logo_max_height = 100
        scaled_logo = self._logo_pixmap.scaled(
            int(logo_max_width * dpr), int(logo_max_height * dpr),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        scaled_logo.setDevicePixelRatio(dpr)

        logical_logo_w = scaled_logo.width() / dpr
        logical_logo_h = scaled_logo.height() / dpr
        logo_x = (width - logical_logo_w) / 2
        logo_y = (HERO_HEIGHT - logical_logo_h) / 2
        painter.drawPixmap(QRectF(logo_x, logo_y, logical_logo_w, logical_logo_h),
                           scaled_logo, QRectF(scaled_logo.rect()))
        painter.end()


class ContentOverlayWidget(QWidget):
    """Content overlay with gradient from transparent to opaque.

    Blends smoothly with the hero image above, transitioning from
    transparent at top to solid background color.
    """

    def __init__(self, parent=None):
        super().__init__(parent)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Gradient from transparent at top to solid background
        gradient = QLinearGradient(0, 0, 0, self.height())
        bg = QColor(BACKGROUND)
        gradient.setColorAt(0, QColor(bg.red(), bg.green(), bg.blue(), 0))
        gradient.setColorAt(0.15, QColor(bg.red(), bg.green(), bg.blue(), 255))
        gradient.setColorAt(1, bg)

        painter.fillRect(self.rect(), QBrush(gradient))
