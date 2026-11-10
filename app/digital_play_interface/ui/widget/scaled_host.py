"""Scales the whole interface with the window.

The interface is always laid out at a reference size (REFERENCE, 1280x720
logical pixels: fullscreen on this setup's monitors) and drawn stretched to the
window, across and down separately: everything (text, buttons, tables, art,
gaps) keeps its place relative to the window, whatever the window's shape (in a
window that isn't 16:9, things get wider or taller than they are tall or wide).
Nothing ever needs scrolling, however small the window.

How: the content widget lives in a QGraphicsScene (QGraphicsProxyWidget) shown
by this view with a scaling transform. Text and shapes are drawn as vectors at
the final size (sharp), images smoothly scaled.
"""

import math
import re

from PyQt6.QtCore import QEvent, QObject, QRectF, QSize, Qt
from PyQt6.QtGui import QPainter
from PyQt6.QtWidgets import QFrame, QGraphicsScene, QGraphicsView, QVBoxLayout, QWidget

REFERENCE = QSize(1280, 720)


_FONT_SIZE = re.compile(r"font-size:\s*([\d.]+)px")


class ScaledHost(QGraphicsView):
    """Shows content scaled to fit the view (see the module docstring)."""

    def __init__(self, content: QWidget, parent=None, reference: QSize = REFERENCE,
                 shapes_app_sheet: bool = False):
        """shapes_app_sheet: also scale the application style sheet's font sizes
        (the main window's host; dialogs share its scales)."""
        super().__init__(parent)
        self._shapes_app_sheet = shapes_app_sheet
        self.content = content
        self.reference = QSize(reference)
        self._scales = (1.0, 1.0)
        self._shaping: set[QWidget] = set()
        self._shape = (100, 1.0)  # Text stretch (%) and size factor applied to the content's widgets
        from PyQt6.QtWidgets import QApplication
        QApplication.instance().installEventFilter(self)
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
    def scales(self) -> tuple[float, float]:
        """(across, down)."""
        return self._scales

    def scales_for(self, size: QSize) -> tuple[float, float]:
        ref = self.reference
        return max(0.05, size.width() / ref.width()), max(0.05, size.height() / ref.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        size = self.viewport().size()
        if size.isEmpty():
            return
        self._scales = self.scales_for(size)
        ref = self.reference
        self.proxy.setGeometry(QRectF(0, 0, ref.width(), ref.height()))
        self.resetTransform()
        self.scale(*self._scales)
        self._fit_text()
        self.setSceneRect(QRectF(0, 0, ref.width(), ref.height()))

    def text_shape(self) -> tuple[int, float]:
        """(stretch %, size factor) that undo the across/down difference for
        text: letters keep their shape, sized by the smaller of the two scales
        (so text never gets wider than its layout, in a tall window)."""
        sx, sy = self._scales
        return max(1, min(4000, round(100 * sy / sx))), min(1.0, sx / sy)

    def _fit_text(self):
        """Every widget's font narrowed or widened (and shrunk in a tall window)
        so the stretched drawing gives letters their normal shape back. Set on
        each widget: style sheet fonts (font-size...) override inherited fonts."""
        shape = self.text_shape()
        if shape == self._shape:
            return
        self._shape = shape
        if self._shapes_app_sheet:  # Sizes set by the theme (QWidget { font-size... })
            from PyQt6.QtWidgets import QApplication
            self._shape_sheet(QApplication.instance(), shape[1])
        for widget in [self.content, *self.content.findChildren(QWidget)]:
            self._shape_font(widget)

    def _shape_font(self, widget: QWidget):
        """Stretch through setFont() (style sheets don't set it, so it stays);
        sizes through the style sheets (they win over setFont())."""
        stretch, factor = self._shape
        widget.setProperty("text_scale", factor)  # For text sized in code (InfoTable rows)
        self._shaping.add(widget)  # Its own FontChange isn't ours to redo
        try:
            self._shape_sheet(widget, factor)
            font = widget.font()
            if font.stretch() != stretch:
                font.setStretch(stretch)
                widget.setFont(font)
        finally:
            self._shaping.discard(widget)

    @staticmethod
    def _shape_sheet(widget, factor: float):
        """Font sizes in a widget's (or the application's) style sheet scaled by
        factor. The unscaled sheet is kept, and taken anew when replaced."""
        sheet = widget.styleSheet()
        if "font-size" not in sheet:
            return
        if sheet != widget.property("_text_sheet_applied"):
            widget.setProperty("_text_sheet", sheet)  # Set anew: its own sizes
        original = widget.property("_text_sheet")
        # Rounded down: whole pixels only, and never wider than the layout allows
        shaped = _FONT_SIZE.sub(lambda m: f"font-size: {max(1, math.floor(float(m.group(1)) * factor + 1e-6))}px",
                                original)
        widget.setProperty("_text_sheet_applied", shaped)
        if shaped != sheet:
            widget.setStyleSheet(shaped)

    def eventFilter(self, obj, event):
        """Widgets appearing later (or re-polished) get the text shape too."""
        if (event.type() in (QEvent.Type.Polish, QEvent.Type.FontChange) and isinstance(obj, QWidget)
                and self._shape != (100, 1.0) and obj not in self._shaping and obj.window() is self.content):
            self._shape_font(obj)
        return False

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


def scale_dialog(dialog: QWidget, scales: tuple[float, float]) -> ScaledHost:
    """Draw a dialog stretched like the main window: its contents move into a
    ScaledHost, laid out at the dialog's own (unscaled) size, and the dialog
    becomes that size times scales (across, down). Its style sheet moves along ("QDialog" rules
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
    dialog._dialog_fitter = _DialogFitter(dialog, host, design, scales)
    take_keys(dialog)
    return host


class _DialogFitter(QObject):
    """Keeps a scaled dialog as big as its content needs (its own size at first;
    bigger when rows appear, as adjustSize() did), times the scale."""

    def __init__(self, dialog: QWidget, host: ScaledHost, design: QSize, scales: tuple[float, float]):
        super().__init__(dialog)
        self._dialog, self._host, self._initial, self._scales = dialog, host, QSize(design), scales
        host.content.installEventFilter(self)
        self.fit()

    def fit(self):
        content = self._host.content
        design = self._initial.expandedTo(content.layout().sizeHint() if content.layout() else QSize())
        self._host.reference = design
        sx, sy = self._scales
        self._dialog.setFixedSize(max(1, round(design.width() * sx)), max(1, round(design.height() * sy)))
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
