"""Background work that can be abandoned at any time (e.g. network fetches).

A BackgroundWorker runs its run() in a daemon Python thread instead of a
QThread. Abandoning one (abandon()) just blocks its signals: the thread
finishes on its own and its result is dropped. Quitting never waits for it,
and the interpreter drops daemon threads on exit, so nothing is ever
force-killed (QThread.terminate() could crash the app on quit).

Signals emitted from run() reach receivers in the main thread as queued
connections, as with a QThread.
"""

import logging
import threading

from PyQt6.QtCore import QObject

log = logging.getLogger("ui.interface.background")


class BackgroundWorker(QObject):
    """Subclass and implement run(); start() runs it in a daemon thread."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread: threading.Thread | None = None

    def run(self):
        raise NotImplementedError

    def _run(self):
        try:
            self.run()
        except RuntimeError as e:  # The QObject was deleted meanwhile
            log.debug(f"{type(self).__name__} dropped: {e}")

    def start(self):
        self._thread = threading.Thread(target=self._run, name=type(self).__name__, daemon=True)
        self._thread.start()

    def isRunning(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def join(self):
        """Block until run() is over. Its signals are still only delivered by the
        event loop (or QCoreApplication.sendPostedEvents)."""
        if self._thread is not None:
            self._thread.join()

    def abandon(self):
        """Drop the result: no more signals (the thread runs out on its own)."""
        self.blockSignals(True)
