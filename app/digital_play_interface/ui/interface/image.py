"""Image decoding that picks the right frame from multi-image files.

Many SteamGridDB "icons" are really Windows .ico files (saved as .png) that
bundle several sizes. QPixmap only reads the first frame, often 16x16, which
looks blurry once scaled up - so read every frame and pick a suitable one.

read_image() may be called from any thread (QImage); the load_pixmap*()
functions only from the UI thread (QPixmap).

THREADS - always get a QImageReader from open_reader(), never QImageReader(...)
directly, and never read from a QBuffer / QIODevice made in Python. Why: a
reader's first use (whichever of size(), imageCount(), read()... comes first)
takes a lock inside Qt, and some of those calls keep Python's interpreter lock
(GIL) while waiting for it. If the thread holding Qt's lock needs the GIL at
that moment (a Python-made device being called back, a plugin being loaded),
both wait for each other forever: the interface hangs. open_reader() does that
first use under one Python lock of our own (waiting for it lets go of the GIL);
the decoding itself, after it, runs freely in parallel. Image bytes go through
a temporary file (a reader on a path is all C++).
"""

import math
import tempfile
import threading

from PyQt6.QtCore import QSize, Qt
from PyQt6.QtGui import QImage, QImageReader, QPixmap

from ..theme import SIDEBAR_ICON_SIZE


_open_lock = threading.Lock()


def open_reader(path: str) -> QImageReader:
    """A reader on an image file, ready to use from any thread (see THREADS in
    the module docstring). The format is told from the content (.ico files
    saved as .png)."""
    reader = QImageReader(path)
    reader.setDecideFormatFromContent(True)
    with _open_lock:
        reader.canRead()  # Its first use: finds the format's plugin
    return reader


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
        with tempfile.NamedTemporaryFile(prefix="digital_play_interface-") as file:
            file.write(source)
            file.flush()
            return read_image(file.name, min_size, max_size)
    reader = open_reader(source)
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
