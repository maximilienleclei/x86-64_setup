"""Blurred snapshot of a widget, laid over it while a dialog is open."""

from PyQt6.QtCore import QEvent, QObject, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter, QPixmap
from PyQt6.QtWidgets import QGraphicsBlurEffect, QGraphicsPixmapItem, QGraphicsScene, QWidget

BLUR_RADIUS = 24        # Device px at full size
DOWNSCALE = 4           # Blur a smaller copy (much faster, looks the same)
DIM = QColor(0, 0, 0, 90)


def blurred(pixmap: QPixmap, radius: float = BLUR_RADIUS) -> QPixmap:
    """A blurred and slightly darkened copy of pixmap (same size and pixel ratio)."""
    dpr = pixmap.devicePixelRatio()
    full_w, full_h = pixmap.width(), pixmap.height()
    small = pixmap.scaled(
        max(1, full_w // DOWNSCALE), max(1, full_h // DOWNSCALE),
        Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
    )
    small.setDevicePixelRatio(1)

    item = QGraphicsPixmapItem(small)
    effect = QGraphicsBlurEffect()
    effect.setBlurRadius(radius / DOWNSCALE)
    effect.setBlurHints(QGraphicsBlurEffect.BlurHint.QualityHint)
    item.setGraphicsEffect(effect)
    scene = QGraphicsScene()
    scene.addItem(item)

    image = QImage(small.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)
    # Unblurred copy underneath: the blur fades out at the edges
    painter.drawPixmap(0, 0, small)
    rect = QRectF(0, 0, small.width(), small.height())
    scene.render(painter, rect, rect)
    painter.end()

    result = QPixmap.fromImage(image).scaled(
        full_w, full_h,
        Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation,
    )
    painter = QPainter(result)
    painter.fillRect(result.rect(), DIM)
    painter.end()
    result.setDevicePixelRatio(dpr)
    return result


class BlurOverlay(QWidget):
    """Covers target with a blurred snapshot of it until hidden/deleted.

    keep_on_top: widgets to raise above the overlay (e.g. the frame pacer,
    which has to stay visible to keep repainting).
    """

    def __init__(self, target: QWidget, keep_on_top: tuple[QWidget, ...] = ()):
        super().__init__(target)
        self._target = target
        self._pixmap = blurred(target.grab())
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setGeometry(target.rect())
        target.installEventFilter(self)
        self.show()
        self.raise_()
        for widget in keep_on_top:
            widget.raise_()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if obj is self._target and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._target.rect())
        return False

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self._pixmap)

    def remove(self):
        self._target.removeEventFilter(self)
        self.hide()
        self.deleteLater()
