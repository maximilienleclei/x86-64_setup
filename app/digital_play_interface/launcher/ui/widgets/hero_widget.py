"""Hero background widget with blur effect."""

from PyQt6.QtCore import Qt, QRectF
from PyQt6.QtGui import QPixmap, QPainter, QBrush, QColor, QLinearGradient
from PyQt6.QtWidgets import (
    QWidget, QGraphicsScene, QGraphicsPixmapItem, QGraphicsBlurEffect,
)

from ..themes import STEAM_TEXT_DIM, STEAM_DARK_BG, STEAM_DARK_BG_LIGHT

# Hero dimensions
HERO_CLEAR_HEIGHT = 280
HERO_BLUR_HEIGHT = 200
HERO_TOTAL_HEIGHT = HERO_CLEAR_HEIGHT + HERO_BLUR_HEIGHT
BLUR_RADIUS = 30


def blur_pixmap(pixmap: QPixmap, radius: int = BLUR_RADIUS) -> QPixmap:
    """Create a blurred version of a pixmap."""
    if pixmap.isNull():
        return pixmap

    scene = QGraphicsScene()
    item = QGraphicsPixmapItem(pixmap)
    effect = QGraphicsBlurEffect()
    effect.setBlurRadius(radius)
    effect.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
    item.setGraphicsEffect(effect)
    scene.addItem(item)

    result = QPixmap(pixmap.size())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    scene.render(painter)
    painter.end()
    return result


class HeroBackgroundWidget(QWidget):
    """Widget that paints hero as background (clear top + blurred bottom)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._hero_pixmap: QPixmap | None = None
        self._hero_blurred: QPixmap | None = None
        self._logo_pixmap: QPixmap | None = None
        self._scaled_hero: QPixmap | None = None
        self._scaled_blurred: QPixmap | None = None
        self._last_width = 0
        self._last_dpr = 1.0

    def set_hero(self, pixmap: QPixmap | None):
        self._hero_pixmap = pixmap
        if pixmap and not pixmap.isNull():
            self._hero_blurred = blur_pixmap(pixmap)
        else:
            self._hero_blurred = None
        self._scaled_hero = None
        self._scaled_blurred = None
        self._last_width = 0
        self._last_dpr = 1.0
        self.update()

    def set_logo(self, pixmap: QPixmap | None):
        self._logo_pixmap = pixmap
        self.update()

    def clear(self):
        self._hero_pixmap = None
        self._hero_blurred = None
        self._logo_pixmap = None
        self._scaled_hero = None
        self._scaled_blurred = None
        self._last_dpr = 1.0
        self.update()

    def _prepare_scaled_images(self, width: int, dpr: float):
        if not self._hero_pixmap or self._hero_pixmap.isNull():
            self._scaled_hero = None
            self._scaled_blurred = None
            return

        physical_width = int(width * dpr)
        physical_height = int(HERO_TOTAL_HEIGHT * dpr)

        scaled = self._hero_pixmap.scaledToWidth(
            physical_width, Qt.TransformationMode.SmoothTransformation
        )
        if scaled.height() < physical_height:
            scaled = self._hero_pixmap.scaledToHeight(
                physical_height, Qt.TransformationMode.SmoothTransformation
            )
        scaled.setDevicePixelRatio(dpr)
        self._scaled_hero = scaled

        if self._hero_blurred and not self._hero_blurred.isNull():
            blurred = self._hero_blurred.scaledToWidth(
                physical_width, Qt.TransformationMode.SmoothTransformation
            )
            if blurred.height() < physical_height:
                blurred = self._hero_blurred.scaledToHeight(
                    physical_height, Qt.TransformationMode.SmoothTransformation
                )
            blurred.setDevicePixelRatio(dpr)
            self._scaled_blurred = blurred

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)

        width = self.width()
        height = self.height()
        painter.fillRect(0, 0, width, height, QColor(STEAM_DARK_BG))

        hero_zone_height = min(HERO_TOTAL_HEIGHT, height)

        if not self._hero_pixmap or self._hero_pixmap.isNull():
            painter.fillRect(0, 0, width, hero_zone_height, QColor(STEAM_DARK_BG_LIGHT))
            painter.setPen(QColor(STEAM_TEXT_DIM))
            painter.drawText(0, 0, width, hero_zone_height, Qt.AlignmentFlag.AlignCenter, "No hero image")
        else:
            dpr = self.devicePixelRatioF()
            if width != self._last_width or dpr != self._last_dpr:
                self._prepare_scaled_images(width, dpr)
                self._last_width = width
                self._last_dpr = dpr

            if self._scaled_hero:
                physical_width = int(width * dpr)
                physical_total_height = int(HERO_TOTAL_HEIGHT * dpr)
                physical_clear_height = int(HERO_CLEAR_HEIGHT * dpr)

                src_width = self._scaled_hero.width()
                src_height = self._scaled_hero.height()
                x_offset = max(0, (src_width - physical_width) // 2)
                y_offset = max(0, (src_height - physical_total_height) // 2)

                clear_height = min(HERO_CLEAR_HEIGHT, hero_zone_height)
                clear_src = QRectF(x_offset, y_offset, physical_width, int(clear_height * dpr))
                clear_dst = QRectF(0, 0, width, clear_height)
                painter.drawPixmap(clear_dst, self._scaled_hero, clear_src)

                if hero_zone_height > HERO_CLEAR_HEIGHT and self._scaled_blurred:
                    blur_height = min(HERO_BLUR_HEIGHT, hero_zone_height - HERO_CLEAR_HEIGHT)
                    blur_src = QRectF(x_offset, y_offset + physical_clear_height, physical_width, int(blur_height * dpr))
                    blur_dst = QRectF(0, HERO_CLEAR_HEIGHT, width, blur_height)
                    painter.drawPixmap(blur_dst, self._scaled_blurred, blur_src)

                    gradient = QLinearGradient(0, HERO_CLEAR_HEIGHT, 0, HERO_TOTAL_HEIGHT)
                    gradient.setColorAt(0, QColor(0, 0, 0, 120))
                    gradient.setColorAt(1, QColor(0, 0, 0, 200))
                    painter.fillRect(0, HERO_CLEAR_HEIGHT, width, blur_height, QBrush(gradient))

        # Draw logo
        if self._logo_pixmap and not self._logo_pixmap.isNull():
            dpr = self.devicePixelRatioF()
            max_logo_width = int(width * 0.6 * dpr)
            max_logo_height = int(140 * dpr)
            logo_scaled = self._logo_pixmap.scaled(
                max_logo_width, max_logo_height,
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation
            )
            logo_scaled.setDevicePixelRatio(dpr)
            logo_x = (width - logo_scaled.width() / dpr) / 2
            logo_y = HERO_CLEAR_HEIGHT - logo_scaled.height() / dpr - 30
            if logo_y > 10:
                painter.drawPixmap(int(logo_x), int(logo_y), logo_scaled)


class ContentOverlayWidget(QWidget):
    """Widget that paints a gradient from transparent to opaque."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        gradient = QLinearGradient(0, 0, 0, self.height())
        gradient.setColorAt(0, QColor(26, 26, 26, 0))
        gradient.setColorAt(0.2, QColor(26, 26, 26, 255))
        gradient.setColorAt(1, QColor(26, 26, 26, 255))

        painter.fillRect(self.rect(), QBrush(gradient))
