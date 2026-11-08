"""In-app window chrome for the frameless main window.

WindowControls: fullscreen / minimize / maximize / close buttons that float in
the window's top-right corner (replacing the system title bar).

EdgeResizer: lets the user resize the frameless window by dragging its edges,
using the compositor's interactive resize (works on Wayland).

Moving the window is handled by the hero area (see HeroBackgroundWidget),
which calls start_window_move() on empty-space drags.
"""

from PyQt6.QtCore import QEvent, QObject, QPoint, Qt, pyqtSignal
from PyQt6.QtGui import QCursor
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QPushButton, QWidget

BUTTON_SIZE = 28
BUTTON_SPACING = 4
CORNER_MARGIN = 8
RESIZE_MARGIN = 6  # px from the window edge that grab a resize

_BTN_BASE = """
    QPushButton {{
        background-color: {bg};
        color: white;
        border: {border};
        border-radius: 3px;
        font-size: {font}px;
    }}
    QPushButton:hover {{ background-color: {hover}; }}
    QPushButton:pressed {{ background-color: {pressed}; }}
"""


def _styles(hover="rgba(255, 255, 255, 45)", pressed="rgba(255, 255, 255, 70)", font=16):
    normal = _BTN_BASE.format(bg="rgba(0, 0, 0, 90)", border="none",
                              hover=hover, pressed=pressed, font=font)
    focused = _BTN_BASE.format(bg="rgba(64, 64, 64, 0.9)", border="2px solid white",
                               hover=hover, pressed=pressed, font=font)
    return normal, focused


BTN_STYLE, BTN_STYLE_FOCUSED = _styles()
CLOSE_BTN_STYLE, CLOSE_BTN_STYLE_FOCUSED = _styles(hover="#c42b1c", pressed="#a32517")

_GLYPH_MAXIMIZE = "□"
_GLYPH_RESTORE = "❐"


def start_window_move(widget: QWidget) -> bool:
    """Begin a compositor-driven move of widget's window. Returns True if started."""
    window = widget.window()
    if window.isFullScreen():
        return False
    handle = window.windowHandle()
    return bool(handle and handle.startSystemMove())


def toggle_maximized(widget: QWidget):
    window = widget.window()
    if window.isFullScreen():
        return
    if window.isMaximized():
        window.showNormal()
    else:
        window.showMaximized()


class WindowControls(QWidget):
    """Row of window buttons for the top-right corner."""

    fullscreen_requested = pyqtSignal()
    minimize_requested = pyqtSignal()
    maximize_requested = pyqtSignal()
    close_requested = pyqtSignal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(BUTTON_SPACING)

        self.fullscreen_button = self._make("⛶", "Toggle fullscreen (F11)", self.fullscreen_requested)
        self.minimize_button = self._make("–", "Minimize", self.minimize_requested)
        self.maximize_button = self._make(_GLYPH_MAXIMIZE, "Maximize", self.maximize_requested)
        self.close_button = self._make("✕", "Close", self.close_requested)
        for btn in self.buttons():
            layout.addWidget(btn)
        self.adjustSize()

    def _make(self, glyph: str, tooltip: str, signal) -> QPushButton:
        btn = QPushButton(glyph, self)
        btn.setToolTip(tooltip)
        btn.setFixedSize(BUTTON_SIZE, BUTTON_SIZE)
        btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        btn.clicked.connect(signal.emit)
        return btn

    def buttons(self) -> list[QPushButton]:
        """Left-to-right, as navigated with the d-pad."""
        return [self.fullscreen_button, self.minimize_button, self.maximize_button, self.close_button]

    def styles_for(self, btn: QPushButton) -> tuple[str, str]:
        """(normal, focused) stylesheet for a button."""
        if btn is self.close_button:
            return CLOSE_BTN_STYLE, CLOSE_BTN_STYLE_FOCUSED
        return BTN_STYLE, BTN_STYLE_FOCUSED

    def update_state(self, maximized: bool, fullscreen: bool):
        restore = maximized or fullscreen
        self.maximize_button.setText(_GLYPH_RESTORE if restore else _GLYPH_MAXIMIZE)
        self.maximize_button.setToolTip("Restore" if maximized and not fullscreen
                                        else "Exit fullscreen" if fullscreen else "Maximize")

    def place(self):
        """Pin to the parent's top-right corner."""
        parent = self.parentWidget()
        self.move(parent.width() - self.width() - CORNER_MARGIN, CORNER_MARGIN)
        self.raise_()


class EdgeResizer(QObject):
    """App-wide event filter: resize the frameless window from its edges."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self._window = window
        self._cursor_overridden = False
        QApplication.instance().installEventFilter(self)

    def _resizable(self) -> bool:
        w = self._window
        return w.isVisible() and not (w.isMaximized() or w.isFullScreen() or w.isMinimized())

    def _edges_at(self, global_pos: QPoint) -> Qt.Edge:
        local = self._window.mapFromGlobal(global_pos)
        w, h, m = self._window.width(), self._window.height(), RESIZE_MARGIN
        edges = Qt.Edge(0)
        if not (0 <= local.x() < w and 0 <= local.y() < h):
            return edges
        if local.x() < m:
            edges |= Qt.Edge.LeftEdge
        elif local.x() >= w - m:
            edges |= Qt.Edge.RightEdge
        if local.y() < m:
            edges |= Qt.Edge.TopEdge
        elif local.y() >= h - m:
            edges |= Qt.Edge.BottomEdge
        return edges

    @staticmethod
    def _cursor_for(edges: Qt.Edge) -> Qt.CursorShape | None:
        left, right = bool(edges & Qt.Edge.LeftEdge), bool(edges & Qt.Edge.RightEdge)
        top, bottom = bool(edges & Qt.Edge.TopEdge), bool(edges & Qt.Edge.BottomEdge)
        if (top and left) or (bottom and right):
            return Qt.CursorShape.SizeFDiagCursor
        if (top and right) or (bottom and left):
            return Qt.CursorShape.SizeBDiagCursor
        if left or right:
            return Qt.CursorShape.SizeHorCursor
        if top or bottom:
            return Qt.CursorShape.SizeVerCursor
        return None

    def _set_cursor(self, shape: Qt.CursorShape | None):
        if shape is None:
            if self._cursor_overridden:
                QApplication.restoreOverrideCursor()
                self._cursor_overridden = False
        elif self._cursor_overridden:
            QApplication.changeOverrideCursor(QCursor(shape))
        else:
            QApplication.setOverrideCursor(QCursor(shape))
            self._cursor_overridden = True

    def eventFilter(self, obj, event):
        etype = event.type()
        if etype not in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress, QEvent.Type.Leave):
            return False
        if not isinstance(obj, QWidget) or obj.window() is not self._window:
            return False
        if etype == QEvent.Type.Leave:
            if obj is self._window:
                self._set_cursor(None)
            return False
        if not self._resizable():
            self._set_cursor(None)
            return False

        edges = self._edges_at(event.globalPosition().toPoint())
        if etype == QEvent.Type.MouseMove:
            if not event.buttons():
                self._set_cursor(self._cursor_for(edges))
            return False

        # Mouse press on an edge: hand the resize over to the compositor
        if edges and event.button() == Qt.MouseButton.LeftButton:
            handle = self._window.windowHandle()
            if handle and handle.startSystemResize(edges):
                self._set_cursor(None)
                return True
        return False
