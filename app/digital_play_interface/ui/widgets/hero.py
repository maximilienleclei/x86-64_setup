"""Hero image widget with gradient overlay.

Handles HiDPI displays by scaling to physical pixel size and setting
devicePixelRatio on pixmaps for sharp rendering.
"""

from PyQt6.QtCore import Qt, QRect, QRectF
from PyQt6.QtGui import QPixmap, QPainter, QLinearGradient, QColor, QBrush
from PyQt6.QtWidgets import QWidget

from ..theme import BACKGROUND

HERO_HEIGHT = 300
HERO_CLEAR_HEIGHT = 200  # Height before gradient starts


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


class HeroBackgroundWidget(QWidget):
    """Container widget that draws hero as background.

    Handles HiDPI displays properly for sharp image rendering.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hero_pixmap: QPixmap | None = None
        self._logo_pixmap: QPixmap | None = None
        # Cache scaled pixmaps to avoid re-scaling on every paint
        self._scaled_hero: QPixmap | None = None
        self._scaled_logo: QPixmap | None = None
        self._last_width: int = 0
        self._last_dpr: float = 1.0

    def set_hero(self, pixmap: QPixmap | None):
        self._hero_pixmap = pixmap
        self._scaled_hero = None  # Invalidate cache
        self._last_width = 0
        self.update()

    def set_logo(self, pixmap: QPixmap | None):
        self._logo_pixmap = pixmap
        self._scaled_logo = None  # Invalidate cache
        self.update()

    def clear(self):
        self._hero_pixmap = None
        self._logo_pixmap = None
        self._scaled_hero = None
        self._scaled_logo = None
        self._last_width = 0
        self.update()

    def _prepare_scaled_hero(self, width: int, dpr: float):
        """Prepare scaled hero for current width and DPR."""
        if not self._hero_pixmap or self._hero_pixmap.isNull():
            self._scaled_hero = None
            return

        physical_width = int(width * dpr)
        scaled = self._hero_pixmap.scaledToWidth(
            physical_width,
            Qt.TransformationMode.SmoothTransformation
        )
        scaled.setDevicePixelRatio(dpr)
        self._scaled_hero = scaled

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        width = rect.width()
        bg_color = QColor(BACKGROUND)
        dpr = self.devicePixelRatioF()

        # Re-scale hero if width or DPR changed
        if width != self._last_width or dpr != self._last_dpr:
            self._prepare_scaled_hero(width, dpr)
            self._last_width = width
            self._last_dpr = dpr

        if self._scaled_hero and not self._scaled_hero.isNull():
            # Draw hero
            painter.drawPixmap(0, 0, self._scaled_hero)

            # Gradient from clear to solid
            gradient = QLinearGradient(0, HERO_CLEAR_HEIGHT, 0, HERO_HEIGHT)
            gradient.setColorAt(0, QColor(0, 0, 0, 0))
            gradient.setColorAt(1, bg_color)
            painter.fillRect(QRect(0, HERO_CLEAR_HEIGHT, width, HERO_HEIGHT - HERO_CLEAR_HEIGHT), gradient)

            # Solid below hero
            if rect.height() > HERO_HEIGHT:
                painter.fillRect(QRect(0, HERO_HEIGHT, width, rect.height() - HERO_HEIGHT), bg_color)
        else:
            painter.fillRect(rect, bg_color)

        # Draw logo centered horizontally at bottom of hero area
        if self._logo_pixmap and not self._logo_pixmap.isNull():
            logo_max_width = min(400, int(width * 0.6))
            logo_max_height = 100

            # Scale to physical size for sharp rendering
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
            logo_x = (width - logical_logo_w) / 2
            logo_y = HERO_HEIGHT - logical_logo_h - 20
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
