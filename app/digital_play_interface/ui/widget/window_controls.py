"""In-app window chrome for the frameless main window.

WindowControls: minimize / fullscreen / close buttons that float in the
window's top-right corner (replacing the system title bar). There is no
maximize button: leaving fullscreen lands in maximized, and the hero handles
the rest (drag to the screen top to maximize, drag away to restore,
double-click to toggle; dragging it while fullscreen leaves fullscreen and
moves the window the same way).

EdgeResizer: lets the user resize the frameless window by dragging its edges,
using the compositor's interactive resize (works on Wayland).

Moving the window is handled by the hero area (see HeroBackgroundWidget),
which calls start_window_move() on empty-space drags.
"""

from .scaled_host import host_window
from PyQt6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QCursor, QIcon, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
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

# Lucide icons (ISC license): corners pointing out = enter, in = exit
_SVG_ENTER_FULLSCREEN = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M21 8V5a2 2 0 0 0-2-2h-3"/>'
    '<path d="M3 16v3a2 2 0 0 0 2 2h3"/><path d="M16 21h3a2 2 0 0 0 2-2v-3"/></svg>'
)
_SVG_EXIT_FULLSCREEN = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
    'stroke="white" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
    '<path d="M8 3v3a2 2 0 0 1-2 2H3"/><path d="M21 8h-3a2 2 0 0 1-2-2V3"/>'
    '<path d="M3 16h3a2 2 0 0 1 2 2v3"/><path d="M16 21v-3a2 2 0 0 1 2-2h3"/></svg>'
)
_ICON_LOGICAL = 16
_ICON_RENDER_PX = 64  # Rendered large; Qt downsamples per screen scale


def _svg_icon(svg: str) -> QIcon:
    pixmap = QPixmap(_ICON_RENDER_PX, _ICON_RENDER_PX)
    pixmap.fill(QColor(0, 0, 0, 0))
    with QPainter(pixmap) as p:
        QSvgRenderer(svg.encode()).render(p)
    return QIcon(pixmap)


def start_window_move(widget: QWidget) -> bool:
    """Begin a compositor-driven move of widget's window. Returns True if started.
    Fullscreen: see leave_fullscreen_and_move()."""
    window = host_window(widget)
    if window.isFullScreen():
        return False
    handle = window.windowHandle()
    return bool(handle and handle.startSystemMove())


def leave_fullscreen_and_move(widget: QWidget):
    """Dragging the hero of a fullscreen window: like dragging a maximized one.
    Fullscreen is dropped (maximized, as the fullscreen button does) and the
    compositor's move takes over, which restores the window's normal size as
    it's dragged away, following the pointer."""
    window = host_window(widget)
    if not window.isFullScreen():
        start_window_move(widget)
        return
    window.setWindowState(Qt.WindowState.WindowMaximized)

    def start(tries: int = 10):
        if not QApplication.mouseButtons() & Qt.MouseButton.LeftButton:
            return  # Released meanwhile: just leave it maximized
        handle = window.windowHandle()
        if window.isFullScreen() or not (handle and handle.startSystemMove()):
            if tries > 0:  # The compositor hasn't applied the new state yet
                QTimer.singleShot(20, lambda: start(tries - 1))
    start()


def toggle_maximized(widget: QWidget):
    window = host_window(widget)
    if window.isFullScreen():
        return
    if window.isMaximized():
        window.showNormal()
    else:
        window.showMaximized()


class WindowControls(QWidget):
    """Row of window buttons for the top-right corner."""

    minimize_requested = pyqtSignal()
    fullscreen_requested = pyqtSignal()
    close_requested = pyqtSignal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        parent.installEventFilter(self)  # Follow its top-right corner
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(BUTTON_SPACING)

        self._icon_enter = _svg_icon(_SVG_ENTER_FULLSCREEN)
        self._icon_exit = _svg_icon(_SVG_EXIT_FULLSCREEN)
        self.minimize_button = self._make("–", "Minimize", self.minimize_requested)
        self.fullscreen_button = self._make("", "", self.fullscreen_requested)
        self.fullscreen_button.setIconSize(QSize(_ICON_LOGICAL, _ICON_LOGICAL))
        self.close_button = self._make("✕", "Close", self.close_requested)
        self.update_state(fullscreen=False)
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
        return [self.minimize_button, self.fullscreen_button, self.close_button]

    def styles_for(self, btn: QPushButton) -> tuple[str, str]:
        """(normal, focused) stylesheet for a button."""
        if btn is self.close_button:
            return CLOSE_BTN_STYLE, CLOSE_BTN_STYLE_FOCUSED
        return BTN_STYLE, BTN_STYLE_FOCUSED

    def update_state(self, fullscreen: bool):
        btn = self.fullscreen_button
        btn.setIcon(self._icon_exit if fullscreen else self._icon_enter)
        btn.setToolTip("Exit fullscreen (F11)" if fullscreen else "Fullscreen (F11)")

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.place()  # The parent is resized by the ScaledHost, not with the window
        return False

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
