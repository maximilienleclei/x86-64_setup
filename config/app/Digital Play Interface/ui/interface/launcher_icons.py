"""Each publisher's launcher's icon (play/launchers.py: installed with its app) for Download's button of its
games, drawn as the other services' logos, off the UI thread."""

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
            path = launchers.LAUNCHERS[name].icon
            if not path.is_file():  # Its app isn't installed here (yet): the generic icon
                log.info(f"No icon for the {name}: {path}")
                continue
            image = read_image(str(path), max_size=QSize(_PX, _PX))
            if not image.isNull():
                self.loaded.emit(name, emblem(image))
