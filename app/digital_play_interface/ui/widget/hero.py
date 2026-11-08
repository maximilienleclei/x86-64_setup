"""Hero image widget with gradient overlay.

Handles HiDPI displays by scaling to physical pixel size and setting
devicePixelRatio on pixmaps for sharp rendering.
"""

from PyQt6.QtCore import Qt, QRect, QRectF, QPoint, pyqtSignal
from PyQt6.QtGui import QPixmap, QPainter, QLinearGradient, QColor, QBrush
from PyQt6.QtWidgets import QWidget

from ..theme import BACKGROUND

HERO_HEIGHT = 350
HERO_CLEAR_HEIGHT = 250  # Height before gradient starts
HERO_FADE_FRACTION = 0.45  # Bottom part of the full-width hero that fades out
HERO_CONTENT_FROM_BOTTOM = HERO_HEIGHT - HERO_CLEAR_HEIGHT  # Content starts this far above the hero's bottom
_DEFAULT_HERO_ASPECT = 620 / 1920  # SteamGridDB hero size, used until an image is loaded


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
    Emits hero_height_changed so the detail panel can place its content
    near the bottom of the hero.
    """

    hero_height_changed = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._aspect = _DEFAULT_HERO_ASPECT  # height / width of the last loaded hero
        self._emitted_height = 0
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
        # Keep the last aspect when cleared so content doesn't jump while the next hero loads
        if pixmap and not pixmap.isNull() and pixmap.width() > 0:
            self._aspect = pixmap.height() / pixmap.width()
            self._emit_height()
        self.update()

    def clear(self):
        self.set_hero(None)

    def hero_height(self) -> int:
        """Logical height of the hero when drawn at the full window width."""
        return int(self.width() * self._aspect)

    def _emit_height(self):
        h = self.hero_height()
        if h != self._emitted_height:
            self._emitted_height = h
            self.hero_height_changed.emit(h)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._emit_height()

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

            # Draw the full image height, fading into the background over its bottom part
            top = -self._scroll_offset
            hero_h = int(self._scaled_hero.height() / dpr)
            if top + hero_h > 0:
                painter.drawPixmap(0, top, self._scaled_hero)

                fade_h = int(hero_h * HERO_FADE_FRACTION)
                fade_y = top + hero_h - fade_h
                gradient = QLinearGradient(0, fade_y, 0, top + hero_h)
                c = lambda a: QColor(bg.red(), bg.green(), bg.blue(), a)
                gradient.setColorAt(0, c(0))
                gradient.setColorAt(0.4, c(70))
                gradient.setColorAt(0.75, c(170))
                gradient.setColorAt(1, bg)
                painter.fillRect(QRect(0, fade_y, rect.width(), fade_h + 1), gradient)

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
        self._hero_height = HERO_HEIGHT

    def set_hero_height(self, height: int):
        self._hero_height = height
        self.update()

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
        logo_y = (self._hero_height - logical_logo_h) / 2
        painter.drawPixmap(QRectF(logo_x, logo_y, logical_logo_w, logical_logo_h),
                           scaled_logo, QRectF(scaled_logo.rect()))
        painter.end()


class ContentOverlayWidget(QWidget):
    """Content area below the hero clear zone.

    Transparent: the window-wide HeroBackdrop draws the hero and its fade,
    so the art continues behind the buttons and rank table.
    """
