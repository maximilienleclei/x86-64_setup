"""Each publisher's launcher's icon (play/launchers.py) for Download's button of its games: taken from
its setup once (play.launchers.fetch_icon(), cached), drawn as the other services' logos, off the UI thread."""

import logging

from PyQt6.QtCore import QSize, pyqtSignal

from play import launchers

from ..widget.icon import emblem
from .background import BackgroundWorker
from .image import read_image

log = logging.getLogger("ui.interface.launcher_icons")

_PX = 64  # As the SVG logos are drawn (icon.py _RENDER_PX)


class LauncherIcons(BackgroundWorker):
    """loaded(name, QImage): a launcher's icon, ready to show."""

    loaded = pyqtSignal(str, object)

    def __init__(self, names: list[str], parent=None):
        super().__init__(parent)
        self._names = names

    def run(self):
        for name in self._names:
            try:
                path = launchers.fetch_icon(launchers.LAUNCHERS[name])
            except OSError as e:  # Offline: the generic icon until the next start
                log.info(f"No icon for the {name} yet: {e}")
                continue
            image = read_image(str(path), max_size=QSize(_PX, _PX)) if path else None
            if image is not None and not image.isNull():
                self.loaded.emit(name, emblem(image))
