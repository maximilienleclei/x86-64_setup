"""Told when a game's window stays smaller than the screen: x86-64_setup's KWin script (config/system/Plasma/
game_fullscreen/) calls TooSmall over the session bus, on org.x86_64_setup.DigitalPlayInterface /GameWindow, with
the window's class (the game's exe, Wine's) and its size in pixels; GameWindow.too_small then says so (the window:
GameRunner.restart_scaled, which starts the game again scaled: play/scaled.py).
The same script calls WindowOpened (its id, its process) and WindowClosed (its id) for every window: a game whose
windows are all closed is ended when none comes back (GameRunner.window_opened / window_closed)."""

import logging

from PyQt6.QtCore import QObject, pyqtClassInfo, pyqtSignal, pyqtSlot
from PyQt6.QtDBus import QDBusConnection

log = logging.getLogger("ui.interface.game_window")

SERVICE = "org.x86_64_setup.DigitalPlayInterface"
PATH = "/GameWindow"
INTERFACE = "org.x86_64_setup.GameWindow"


@pyqtClassInfo("D-Bus Interface", INTERFACE)
class GameWindow(QObject):
    too_small = pyqtSignal(str, int, int)  # window class, width, height (pixels)
    opened = pyqtSignal(str, int)  # window id, its process
    closed = pyqtSignal(str)  # window id

    def __init__(self, parent=None):
        super().__init__(parent)
        bus = QDBusConnection.sessionBus()
        if not bus.registerService(SERVICE) or not bus.registerObject(PATH, self, QDBusConnection.RegisterOption.ExportAllSlots):
            log.warning(f"Not on the session bus ({SERVICE}): games that stay small are left as they are")

    @pyqtSlot(str, int, int)
    def TooSmall(self, window_class: str, width: int, height: int):  # noqa: N802 (its D-Bus name)
        log.info(f"A game window stays {width}x{height}: {window_class}")
        self.too_small.emit(window_class, width, height)

    @pyqtSlot(str, int)
    def WindowOpened(self, window_id: str, pid: int):  # noqa: N802 (its D-Bus name)
        self.opened.emit(window_id, pid)

    @pyqtSlot(str)
    def WindowClosed(self, window_id: str):  # noqa: N802 (its D-Bus name)
        self.closed.emit(window_id)
