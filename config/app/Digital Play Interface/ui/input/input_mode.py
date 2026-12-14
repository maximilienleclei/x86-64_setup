"""Which input shows on the interface: the last one used, the other one hidden.

The controller or the keyboard's navigation keys (NavigationManager) -> keys: the focus is shown (the
cursor of the filter, the lit search box, the focused buttons), the mouse pointer is hidden and nothing
is drawn hovered. The mouse moved, clicked or scrolled -> the mouse: the pointer and the hover are back,
the controller's focus is hidden (kept: the next d-pad press shows it again, and moves it).

Widgets drawing the controller's focus ask focus_shown() and redraw on changed (connect a bound method).
"""

import weakref

from PyQt6 import sip
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QApplication, QGraphicsView


class _Changed:
    """connect(bound method), emit(): a plain signal (no QObject of its own, outliving any
    QApplication), its receivers held weakly (a widget gone isn't called)."""

    def __init__(self):
        self._receivers: list[weakref.WeakMethod] = []

    def connect(self, method):
        self._receivers.append(weakref.WeakMethod(method))

    def emit(self):
        alive = []
        for ref in self._receivers:
            method = ref()
            if method is None or sip.isdeleted(method.__self__):  # (Its Qt object deleted)
                continue
            method()
            alive.append(ref)
        self._receivers = alive


class _InputMode:
    def __init__(self):
        self.changed = _Changed()
        self.keys = True  # Started from the controller, most often: the focus shown, until the mouse moves
        self._blank = False  # Our override cursor is set

    def use_keys(self):
        if self.keys:
            return
        self.keys = True
        self._hide_mouse()
        self.changed.emit()

    def use_mouse(self):
        if self._blank:
            QApplication.restoreOverrideCursor()
            self._blank = False
        if self.keys:
            self.keys = False
            self.changed.emit()

    def _hide_mouse(self):
        """The pointer hidden, and whatever it hovered left (as if it had gone out of the window: the
        interface is drawn in QGraphicsViews, whose hover goes on with the next move)."""
        app = QApplication.instance()
        if app is None:
            return
        if not self._blank:
            app.setOverrideCursor(QCursor(Qt.CursorShape.BlankCursor))
            self._blank = True
        for window in app.topLevelWidgets():
            if not window.isVisible():
                continue
            views = window.findChildren(QGraphicsView)
            if isinstance(window, QGraphicsView):
                views.append(window)
            for view in views:
                QApplication.sendEvent(view.viewport(), QEvent(QEvent.Type.Leave))


mode = _InputMode()


def focus_shown() -> bool:
    """The controller's focus is to be drawn (keys were the last input used)."""
    return mode.keys
