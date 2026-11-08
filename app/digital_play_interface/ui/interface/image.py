"""Image loading that picks the largest frame from multi-image files.

Many SteamGridDB "icons" are really Windows .ico files (saved as .png) that
bundle several sizes. QPixmap only reads the first frame, often 16x16, which
looks blurry once scaled up — so read every frame and keep the biggest.
"""

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice
from PyQt6.QtGui import QImage, QImageReader, QPixmap


def _largest_frame(reader: QImageReader) -> QImage:
    best = QImage()
    while True:
        image = reader.read()
        if not image.isNull() and image.width() * image.height() > best.width() * best.height():
            best = image
        if not reader.jumpToNextImage():
            break
    return best


def load_pixmap(path: str) -> QPixmap:
    """Load an image file, using its largest frame. Null pixmap on failure."""
    reader = QImageReader(path)
    reader.setDecideFormatFromContent(True)
    return QPixmap.fromImage(_largest_frame(reader))


def load_pixmap_from_data(data: bytes) -> QPixmap:
    """Load image bytes, using the largest frame. Null pixmap on failure."""
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    return QPixmap.fromImage(_largest_frame(reader))
