"""Image decoding that picks the right frame from multi-image files.

Many SteamGridDB "icons" are really Windows .ico files (saved as .png) that
bundle several sizes. QPixmap only reads the first frame, often 16x16, which
looks blurry once scaled up - so read every frame and pick a suitable one.

read_image() may be called from any thread (QImage); the load_pixmap*()
functions only from the UI thread (QPixmap).

THREADS - why images are only ever read from a file path here, never from a
QBuffer / QIODevice made in Python: Qt calls such a device back (seek, read...)
while it holds its image plugin lock, and each call back needs Python's
interpreter lock (GIL). Another thread that holds the GIL and waits for Qt's
lock (QImageReader.size(), .imageCount()... don't let go of the GIL) then
deadlocks with it: the interface hangs for good. A reader on a file path is
all C++ and never needs the GIL. Image bytes go through a temporary file.
"""

import math
import tempfile

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QImage, QImageReader, QPixmap

from ..theme import SIDEBAR_ICON_SIZE


def icon_pixel_size(dpr: float) -> int:
    """Physical pixels a sidebar icon needs at the given device pixel ratio."""
    return math.ceil(SIDEBAR_ICON_SIZE * dpr)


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


def read_image(source: str | bytes, min_size: int = 0, max_size: QSize | None = None) -> QImage:
    """Decode an image file (path) or image bytes (see _pick_frame). Null image
    on failure. Any thread.

    max_size: a (single-frame) image bigger than this is scaled down to fit in it
    while it's decoded.
    """
    if isinstance(source, bytes):
        # Through a file (see THREADS in the module docstring)
        with tempfile.NamedTemporaryFile(prefix="video_game_interface-") as file:
            file.write(source)
            file.flush()
            return read_image(file.name, min_size, max_size)
    reader = QImageReader(source)
    reader.setDecideFormatFromContent(True)  # .ico files saved as .png
    if max_size is not None and reader.imageCount() <= 1:
        size = reader.size()
        if size.isValid() and (size.width() > max_size.width() or size.height() > max_size.height()):
            reader.setScaledSize(size.scaled(max_size, Qt.AspectRatioMode.KeepAspectRatio))
    return _pick_frame(reader, min_size)


def load_pixmap(path: str, min_size: int = 0) -> QPixmap:
    """Load an image file (see _pick_frame). Null pixmap on failure."""
    return QPixmap.fromImage(read_image(path, min_size))


def load_pixmap_from_data(data: bytes, min_size: int = 0) -> QPixmap:
    """Load image bytes (see _pick_frame). Null pixmap on failure."""
    return QPixmap.fromImage(read_image(bytes(data), min_size))
