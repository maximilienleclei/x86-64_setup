"""In-app window chrome for the frameless main window.

WindowControls: minimize / fullscreen / close buttons that float in the
window's top-right corner (replacing the system title bar). Hovered, d-padded onto or pressed: minimize
amber, fullscreen green (entering it) or yellow (leaving it, its icon dark), close red. There is no
maximize button: leaving fullscreen lands in maximized, and the hero handles
the rest (drag to the screen top to maximize, drag away to restore,
double-click to toggle; dragging it while fullscreen leaves fullscreen and
moves the window the same way).

EdgeResizer: lets the user resize the frameless window by dragging its edges,
using the compositor's interactive resize (works on Wayland).

Moving the window is handled by the hero area (see HeroBackgroundWidget),
which calls start_window_move() on empty-space drags.
"""

from ..input.input_mode import focus_shown
from .icon import SVG_ENTER_FULLSCREEN, SVG_EXIT_FULLSCREEN, svg_icon
from .scaled_host import host_window
from PyQt6.QtCore import QEvent, QObject, QPoint, QSize, Qt, QTimer, pyqtSignal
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


def _styles(hover="rgba(255, 255, 255, 45)", pressed: str | None = None, font=16):
    pressed = pressed or hover  # Pressed: as lit (no darker shade)
    normal = _BTN_BASE.format(bg="rgba(0, 0, 0, 90)", border="none",
                              hover=hover, pressed=pressed, font=font)
    focused = _BTN_BASE.format(bg=hover, border="none",  # No outline: as when hovered
                               hover=hover, pressed=pressed, font=font)
    return normal, focused


BTN_STYLE, BTN_STYLE_FOCUSED = _styles()
# Hovered, d-padded onto or pressed, each its colour: minimize amber, fullscreen green (entering it) or yellow
# (leaving it: back to maximized; its icon dark then), close red
MINIMIZE_BTN_STYLE, MINIMIZE_BTN_STYLE_FOCUSED = _styles(hover="#de8f1b")  # Amber, nearer orange than yellow
ENTER_FULLSCREEN_BTN_STYLE, ENTER_FULLSCREEN_BTN_STYLE_FOCUSED = _styles(hover="#2e9e44")
LEAVE_FULLSCREEN_BTN_STYLE, LEAVE_FULLSCREEN_BTN_STYLE_FOCUSED = _styles(hover="#d8c81c")  # Yellow, not orange-ish
LEAVE_FULLSCREEN_ICON_LIT = "#202020"  # Its icon on that yellow (white hardly shows)
CLOSE_BTN_STYLE, CLOSE_BTN_STYLE_FOCUSED = _styles(hover="#c42b1c")

_ICON_LOGICAL = 16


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
    styles_changed = pyqtSignal(object)  # A button whose styles_for() changed (the fullscreen one: green / yellow)

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        parent.installEventFilter(self)  # Follow its top-right corner
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(BUTTON_SPACING)

        self._icon_enter = svg_icon(SVG_ENTER_FULLSCREEN, "white")
        self._icon_exit = svg_icon(SVG_EXIT_FULLSCREEN, "white")
        self._icon_exit_lit = svg_icon(SVG_EXIT_FULLSCREEN, LEAVE_FULLSCREEN_ICON_LIT)
        self.minimize_button = self._make("–", self.minimize_requested)
        self.fullscreen_button = self._make("", self.fullscreen_requested)
        self.fullscreen_button.setIconSize(QSize(_ICON_LOGICAL, _ICON_LOGICAL))
        self.fullscreen_button.installEventFilter(self)  # Lit or not: its icon (see _show_fullscreen_icon)
        self.close_button = self._make("✕", self.close_requested)
        self._fullscreen = False
        self.update_state(fullscreen=False)
        for btn in self.buttons():
            layout.addWidget(btn)
        self.adjustSize()

    def _make(self, glyph: str, signal) -> QPushButton:
        """A button (no tooltip: its glyph says what it does)."""
        btn = QPushButton(glyph, self)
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
        if btn is self.minimize_button:
            return MINIMIZE_BTN_STYLE, MINIMIZE_BTN_STYLE_FOCUSED
        if btn is self.fullscreen_button:
            return ((LEAVE_FULLSCREEN_BTN_STYLE, LEAVE_FULLSCREEN_BTN_STYLE_FOCUSED) if self._fullscreen
                    else (ENTER_FULLSCREEN_BTN_STYLE, ENTER_FULLSCREEN_BTN_STYLE_FOCUSED))
        return BTN_STYLE, BTN_STYLE_FOCUSED

    def update_state(self, fullscreen: bool):
        btn = self.fullscreen_button
        if fullscreen != self._fullscreen:
            self._fullscreen = fullscreen
            self.styles_changed.emit(btn)  # Green (to fullscreen) / yellow (out of it)
        self._show_fullscreen_icon()

    def _fullscreen_lit(self) -> bool:
        """The fullscreen button lit: d-padded onto (its focused style on), or under the pointer while the mouse
        is used."""
        btn = self.fullscreen_button
        focused = btn.styleSheet() == self.styles_for(btn)[1]
        return focused or (btn.underMouse() and not focus_shown())

    def _show_fullscreen_icon(self):
        if not self._fullscreen:
            icon = self._icon_enter
        else:
            icon = self._icon_exit_lit if self._fullscreen_lit() else self._icon_exit
        self.fullscreen_button.setIcon(icon)

    def eventFilter(self, obj, event):
        if obj is self.parentWidget() and event.type() == QEvent.Type.Resize:
            self.place()  # The parent is resized by the ScaledHost, not with the window
        elif obj is self.fullscreen_button and event.type() in (QEvent.Type.Enter, QEvent.Type.Leave,
                                                                QEvent.Type.StyleChange):
            QTimer.singleShot(0, self._show_fullscreen_icon)  # (Once underMouse() / the style is the new one)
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
