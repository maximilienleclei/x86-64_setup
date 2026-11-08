"""Hero image widget with gradient overlay.

Handles HiDPI displays by scaling to physical pixel size and setting
devicePixelRatio on pixmaps for sharp rendering.
"""

from PyQt6.QtCore import Qt, QRect, QRectF, QPoint, QPointF, QTimer, pyqtSignal
from PyQt6.QtGui import QPixmap, QPainter, QLinearGradient, QColor, QBrush
from PyQt6.QtWidgets import QWidget

from ..theme import BACKGROUND
from .window_controls import start_window_move, toggle_maximized

HERO_HEIGHT = 350
HERO_CLEAR_HEIGHT = 250  # Height before gradient starts
HERO_FADE_FRACTION = 0.45  # Bottom part of the full-width hero that fades out
HERO_CONTENT_FROM_BOTTOM = 0  # Content starts at the hero's bottom edge (buttons, backup and table sit 16px below it)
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
SIDEBAR_FADE_START = 0.5  # The scrim fades out linearly from this fraction of the sidebar's width to its right edge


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
            c = lambda a: QColor(bg.red(), bg.green(), bg.blue(), a)
            # Solid over the left part, then a linear fade to nothing at the right edge
            # (a soft edge instead of a divider line)
            fade_x = scrim.left() + int(scrim.width() * SIDEBAR_FADE_START)
            gradient = QLinearGradient(fade_x, 0, scrim.left() + scrim.width(), 0)
            gradient.setColorAt(0, c(SIDEBAR_SCRIM_ALPHA))
            gradient.setColorAt(1, c(0))
            gradient.setSpread(QLinearGradient.Spread.PadSpread)
            painter.fillRect(scrim, gradient)

        painter.end()


class HeroBackgroundWidget(QWidget):
    """Detail-panel container: transparent, draws only the logo over the hero.

    The logo can be dragged with the mouse (within the hero area of this
    panel) and resized with the scroll wheel. Its placement is stored as
    fractions of the hero image, so it stays on the same spot of the art at
    any window size or aspect ratio. Emits logo_position_changed after edits.
    """

    logo_position_changed = pyqtSignal(dict)

    _MIN_LOGO_HEIGHT = 20
    _WHEEL_STEP = 1.1
    _SAVE_DELAY_MS = 600

    def __init__(self, parent=None):
        super().__init__(parent)
        self._logo_pixmap: QPixmap | None = None
        self._hero_height = HERO_HEIGHT
        self._backdrop: QWidget | None = None
        self._position: dict | None = None  # {"x", "y", "h"} fractions of the hero
        self._drag_offset: QPointF | None = None  # cursor - logo centre while dragging
        self._scaled_cache: tuple | None = None  # (key, pixmap)
        self.setMouseTracking(True)

        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(self._SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self._emit_position)

    def set_backdrop(self, backdrop: QWidget):
        """The hero is drawn by this window-wide widget; positions are relative to it."""
        self._backdrop = backdrop

    def set_hero_height(self, height: int):
        self._hero_height = height
        self.update()

    def set_logo(self, pixmap: QPixmap | None):
        self._logo_pixmap = pixmap
        self._scaled_cache = None
        self.update()

    def set_logo_position(self, position: dict | None):
        self.flush_pending_save()
        self._position = dict(position) if position else None
        self.update()

    def clear(self):
        self._logo_pixmap = None
        self._scaled_cache = None
        self._drag_offset = None
        self.update()

    # --- Geometry ---

    def _hero_frame(self) -> tuple[float, float, float]:
        """(x offset of this widget inside the hero, hero width, hero height)."""
        if self._backdrop is not None:
            ox = self.mapTo(self._backdrop.window(), QPoint(0, 0)).x() - \
                self._backdrop.mapTo(self._backdrop.window(), QPoint(0, 0)).x()
            return ox, max(1, self._backdrop.width()), max(1, self._hero_height)
        return 0, max(1, self.width()), max(1, self._hero_height)

    def _logo_aspect(self) -> float:
        return self._logo_pixmap.width() / max(1, self._logo_pixmap.height())

    def _default_rect(self) -> QRectF:
        width = self.width()
        box_w, box_h = min(400, int(width * 0.6)), 100
        aspect = self._logo_aspect()
        w, h = (box_w, box_w / aspect) if box_w / aspect <= box_h else (box_h * aspect, box_h)
        return QRectF((width - w) / 2, (self._hero_height - h) / 2, w, h)

    def _clamped(self, cx: float, cy: float, h: float) -> QRectF:
        """Logo rect centred at (cx, cy) with height h, kept inside the hero area."""
        aspect = self._logo_aspect()
        max_h = min(self._hero_height, self.width() / aspect)
        h = max(min(self._MIN_LOGO_HEIGHT, max_h), min(h, max_h))
        w = h * aspect
        x = min(max(cx - w / 2, 0), self.width() - w)
        y = min(max(cy - h / 2, 0), self._hero_height - h)
        return QRectF(x, y, w, h)

    def _logo_rect(self) -> QRectF | None:
        if not self._logo_pixmap or self._logo_pixmap.isNull():
            return None
        if not self._position:
            return self._default_rect()
        ox, hero_w, hero_h = self._hero_frame()
        p = self._position
        return self._clamped(p["x"] * hero_w - ox, p["y"] * hero_h, p["h"] * hero_h)

    def _set_rect(self, rect: QRectF):
        """Store a rect (in widget coords) as hero fractions and schedule a save."""
        ox, hero_w, hero_h = self._hero_frame()
        c = rect.center()
        self._position = {"x": (c.x() + ox) / hero_w, "y": c.y() / hero_h, "h": rect.height() / hero_h}
        self._save_timer.start()
        self.update()

    def _emit_position(self):
        if self._position:
            self.logo_position_changed.emit(dict(self._position))

    def flush_pending_save(self):
        if self._save_timer.isActive():
            self._save_timer.stop()
            self._emit_position()

    # --- Mouse editing ---

    def _over_logo(self, pos: QPointF) -> bool:
        rect = self._logo_rect()
        return rect is not None and rect.contains(pos)

    def _over_hero(self, pos: QPointF) -> bool:
        return 0 <= pos.y() < self._hero_height

    def mousePressEvent(self, event):
        pos = event.position()
        if event.button() == Qt.MouseButton.LeftButton and self._over_logo(pos):
            self._drag_offset = pos - self._logo_rect().center()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        # Empty hero space acts as the title bar: drag to move the window
        if event.button() == Qt.MouseButton.LeftButton and self._over_hero(pos):
            if start_window_move(self):
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        pos = event.position()
        if event.button() == Qt.MouseButton.LeftButton and self._over_hero(pos) \
                and not self._over_logo(pos):
            toggle_maximized(self)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._drag_offset is not None:
            rect = self._logo_rect()
            c = pos - self._drag_offset
            self._set_rect(self._clamped(c.x(), c.y(), rect.height()))
            event.accept()
            return
        if self._over_logo(pos):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._drag_offset is not None and event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.flush_pending_save()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        pos = event.position()
        if not self._over_logo(pos):
            super().wheelEvent(event)
            return
        steps = event.angleDelta().y() / 120
        if steps:
            rect = self._logo_rect()
            c = rect.center()
            self._set_rect(self._clamped(c.x(), c.y(), rect.height() * self._WHEEL_STEP ** steps))
        event.accept()

    def leaveEvent(self, event):
        if self._drag_offset is None:
            self.unsetCursor()
        super().leaveEvent(event)

    # --- Painting ---

    def paintEvent(self, event):
        rect = self._logo_rect()
        if rect is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        dpr = self.devicePixelRatioF()

        key = (int(rect.width() * dpr), int(rect.height() * dpr))
        if self._scaled_cache is None or self._scaled_cache[0] != key:
            scaled = self._logo_pixmap.scaled(
                key[0], key[1],
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            scaled.setDevicePixelRatio(dpr)
            self._scaled_cache = (key, scaled)
        scaled = self._scaled_cache[1]
        painter.drawPixmap(rect, scaled, QRectF(scaled.rect()))
        painter.end()


class ContentOverlayWidget(QWidget):
    """Content area below the hero clear zone.

    Transparent: the window-wide HeroBackdrop draws the hero and its fade,
    so the art continues behind the buttons and rank table.
    """
