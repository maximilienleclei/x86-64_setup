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


SIDEBAR_MIN_WIDTH = 250  # Matches sidebar minimum width


class HeroBackgroundWidget(QWidget):
    """Container widget that draws hero as background.

    Hero is fixed size (window width - sidebar min width) and doesn't
    resize when sidebar is adjusted. Handles HiDPI displays properly.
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

    def _get_fixed_hero_width(self) -> int:
        """Get fixed hero width (window width - min sidebar width)."""
        window = self.window()
        if window:
            return window.width() - SIDEBAR_MIN_WIDTH
        return self.width()

    def _get_x_offset(self) -> int:
        """Get X offset to keep hero fixed when sidebar expands.

        When sidebar expands beyond minimum, hero should appear to stay
        in place (get covered by sidebar on the left).
        """
        window = self.window()
        if window:
            # How far is widget from window edge
            widget_x = self.mapTo(window, QPoint(0, 0)).x()
            # Offset = how much sidebar expanded beyond minimum
            return SIDEBAR_MIN_WIDTH - widget_x
        return 0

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
        widget_width = rect.width()
        bg_color = QColor(BACKGROUND)
        dpr = self.devicePixelRatioF()

        # Use fixed width for hero (doesn't change with sidebar)
        hero_width = self._get_fixed_hero_width()
        x_offset = self._get_x_offset()

        # Re-scale hero only if fixed width or DPR changed
        if hero_width != self._last_width or dpr != self._last_dpr:
            self._prepare_scaled_hero(hero_width, dpr)
            self._last_width = hero_width
            self._last_dpr = dpr

        if self._scaled_hero and not self._scaled_hero.isNull():
            # Draw hero with offset so it stays fixed as sidebar expands
            painter.drawPixmap(x_offset, 0, self._scaled_hero)

            # Gradient from clear to solid (eased for smoother transition)
            gradient = QLinearGradient(0, HERO_CLEAR_HEIGHT, 0, HERO_HEIGHT)
            gradient.setColorAt(0, QColor(bg_color.red(), bg_color.green(), bg_color.blue(), 0))
            gradient.setColorAt(0.4, QColor(bg_color.red(), bg_color.green(), bg_color.blue(), 60))
            gradient.setColorAt(0.7, QColor(bg_color.red(), bg_color.green(), bg_color.blue(), 150))
            gradient.setColorAt(1, bg_color)
            painter.fillRect(QRect(0, HERO_CLEAR_HEIGHT, widget_width, HERO_HEIGHT - HERO_CLEAR_HEIGHT), gradient)

            # Solid below hero
            if rect.height() > HERO_HEIGHT:
                painter.fillRect(QRect(0, HERO_HEIGHT, widget_width, rect.height() - HERO_HEIGHT), bg_color)
        else:
            painter.fillRect(rect, bg_color)

        # Draw logo centered in fixed hero area (doesn't move with sidebar)
        if self._logo_pixmap and not self._logo_pixmap.isNull():
            logo_max_width = min(400, int(hero_width * 0.6))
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
            # Center in fixed hero area (apply same offset as hero image)
            logo_x = x_offset + (hero_width - logical_logo_w) / 2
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
