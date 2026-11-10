"""Scales the whole interface with the window.

The interface is laid out for a reference size (REFERENCE, 1280x720 logical
pixels: fullscreen on this setup's monitors) and drawn scaled to the window, so
everything (text, buttons, tables, art, gaps) keeps its proportions instead of
some parts moving and others not. The scale is the largest at which the
reference size still fits; the layout gets the extra room along the other side
(a wider or taller window than 16:9). Nothing ever needs scrolling, however
small the window.

How: the content widget lives in a QGraphicsScene (QGraphicsProxyWidget) shown
by this view with a scaling transform. Text and shapes are drawn as vectors at
the final size (sharp), images smoothly scaled.
"""

from PyQt6.QtCore import QEvent, QObject, QRectF, QSize, Qt
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import QFrame, QGraphicsScene, QGraphicsView, QVBoxLayout, QWidget

REFERENCE = QSize(1280, 720)


class ScaledHost(QGraphicsView):
    """Shows content scaled to fit the view (see the module docstring)."""

    def __init__(self, content: QWidget, parent=None, reference: QSize = REFERENCE):
        super().__init__(parent)
        self.content = content
        self.reference = QSize(reference)
        self._scale = 1.0
        self.setScene(QGraphicsScene(self))
        self.proxy = self.scene().addWidget(content)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setRenderHints(QPainter.RenderHint.Antialiasing
                            | QPainter.RenderHint.SmoothPixmapTransform
                            | QPainter.RenderHint.TextAntialiasing)
        # Only what changed is redrawn (the sidebar's marquee, a pulse...)
        self.setViewportUpdateMode(QGraphicsView.ViewportUpdateMode.SmartViewportUpdate)
        self.setOptimizationFlag(QGraphicsView.OptimizationFlag.DontSavePainterState, True)
        self.setStyleSheet("QGraphicsView { background: transparent; border: none; }")
        self.setMouseTracking(True)

    @property
    def scale_factor(self) -> float:
        return self._scale

    def content_size(self, size: QSize) -> QSize:
        """Logical size of the content for a view of this size."""
        scale = self.scale_for(size)
        return QSize(max(1, round(size.width() / scale)), max(1, round(size.height() / scale)))

    def scale_for(self, size: QSize) -> float:
        ref = self.reference
        return max(0.05, min(size.width() / ref.width(), size.height() / ref.height()))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        size = self.viewport().size()
        if size.isEmpty():
            return
        self._scale = self.scale_for(size)
        logical = self.content_size(size)
        self.proxy.setGeometry(QRectF(0, 0, logical.width(), logical.height()))
        self.resetTransform()
        self.scale(self._scale, self._scale)
        self.setSceneRect(QRectF(0, 0, logical.width(), logical.height()))

    def scrollContentsBy(self, dx: int, dy: int):
        pass  # Never scrolls: the content always fits


def host_window(widget: QWidget) -> QWidget:
    """The real (top-level) window of a widget, also from inside a ScaledHost
    (where the embedded content counts as its own window)."""
    window = widget.window()
    proxy = window.graphicsProxyWidget()
    if proxy is not None and proxy.scene() is not None and proxy.scene().views():
        return proxy.scene().views()[0].window()
    return window


def focus_widget() -> QWidget | None:
    """The widget with keyboard focus, looking inside a ScaledHost (where Qt
    reports the view itself)."""
    from PyQt6.QtWidgets import QApplication
    focus = QApplication.instance().focusWidget()
    if isinstance(focus, ScaledHost):
        return focus.content.focusWidget() or focus
    return focus


def scale_dialog(dialog: QWidget, scale: float) -> ScaledHost:
    """Draw a dialog at the main window's scale: its contents move into a
    ScaledHost, laid out at the dialog's own (unscaled) size, and the dialog
    becomes that size times scale. Its style sheet moves along ("QDialog" rules
    now style the content). Keyboard focus: the host keeps it; take_keys()
    gives keys back to the dialog itself (no field focused)."""
    design = dialog.size().expandedTo(dialog.sizeHint()).expandedTo(dialog.minimumSize())
    content = QWidget()
    content.setObjectName("dialogContent")
    content.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
    content.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    content.setStyleSheet(dialog.styleSheet().replace("QDialog", "QWidget#dialogContent"))
    content.setLayout(dialog.layout())  # Takes the layout and its widgets along
    content.resize(design)
    dialog.setStyleSheet("")
    host = ScaledHost(content, reference=design)
    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(host)
    dialog.setMinimumSize(0, 0)
    dialog._scaled_host = host
    dialog._dialog_fitter = _DialogFitter(dialog, host, design, scale)
    take_keys(dialog)
    return host


class _DialogFitter(QObject):
    """Keeps a scaled dialog as big as its content needs (its own size at first;
    bigger when rows appear, as adjustSize() did), times the scale."""

    def __init__(self, dialog: QWidget, host: ScaledHost, design: QSize, scale: float):
        super().__init__(dialog)
        self._dialog, self._host, self._initial, self._scale = dialog, host, QSize(design), scale
        host.content.installEventFilter(self)
        self.fit()

    def fit(self):
        content = self._host.content
        design = self._initial.expandedTo(content.layout().sizeHint() if content.layout() else QSize())
        self._host.reference = design
        self._dialog.setFixedSize(max(1, round(design.width() * self._scale)),
                                  max(1, round(design.height() * self._scale)))
        self._host._fit()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.LayoutRequest:
            self.fit()
        return False


def take_keys(dialog: QWidget):
    """Keyboard focus to the dialog itself (no text field), scaled or not."""
    host = getattr(dialog, "_scaled_host", None)
    if host is None:
        dialog.setFocus()
    else:
        host.setFocus()
        host.content.setFocus()


def focus_in_dialog(dialog: QWidget, widget: QWidget):
    """Give a widget of a (possibly scaled) dialog the keyboard focus."""
    host = getattr(dialog, "_scaled_host", None)
    if host is not None:
        host.setFocus()
    widget.setFocus()
