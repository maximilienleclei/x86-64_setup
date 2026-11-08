"""Image loading that picks the right frame from multi-image files.

Many SteamGridDB "icons" are really Windows .ico files (saved as .png) that
bundle several sizes. QPixmap only reads the first frame, often 16x16, which
looks blurry once scaled up — so read every frame and pick a suitable one.
"""

from PyQt6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PyQt6.QtGui import QGuiApplication, QImage, QImageReader, QPixmap

from ..theme import SIDEBAR_ICON_SIZE


def icon_pixel_size() -> int:
    """Physical pixels a sidebar icon needs on the highest-DPI screen."""
    screens = QGuiApplication.screens()
    dpr = max((s.devicePixelRatio() for s in screens), default=1.0)
    return int(SIDEBAR_ICON_SIZE * dpr)


def _pick_frame(reader: QImageReader, min_size: int) -> QImage:
    """Smallest frame at least min_size on its short side; else the largest.

    Frames bigger than min_size are downscaled to it. min_size=0 always
    returns the largest frame, untouched.
    """
    frames = []
    while True:
        image = reader.read()
        if not image.isNull():
            frames.append(image)
        if not reader.jumpToNextImage():
            break
    if not frames:
        return QImage()
    frames.sort(key=lambda i: i.width() * i.height())
    if min_size:
        for image in frames:
            if min(image.width(), image.height()) >= min_size:
                if min(image.width(), image.height()) > min_size:
                    image = image.scaled(
                        min_size, min_size,
                        Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                return image
    return frames[-1]


def load_pixmap(path: str, min_size: int = 0) -> QPixmap:
    """Load an image file (see _pick_frame). Null pixmap on failure."""
    reader = QImageReader(path)
    reader.setDecideFormatFromContent(True)
    return QPixmap.fromImage(_pick_frame(reader, min_size))


def load_pixmap_from_data(data: bytes, min_size: int = 0) -> QPixmap:
    """Load image bytes (see _pick_frame). Null pixmap on failure."""
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    reader = QImageReader(buffer)
    return QPixmap.fromImage(_pick_frame(reader, min_size))


def pixmap_to_png_bytes(pixmap: QPixmap) -> bytes:
    """Encode a pixmap as PNG bytes."""
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    pixmap.save(buffer, "PNG")
    buffer.close()
    return bytes(data)
