"""Shared look and behaviour of the detail panel's information tables (rank, backup).

Grows up to the height of its content and scrolls internally when there isn't
enough room, so the detail panel never scrolls. Widens to the right by the
scrollbar's width only while it scrolls (paired with a gutter in the detail
panel), so the columns never move. Can take controller/keyboard focus (Up/Down
scroll it a row at a time). Focused or hovered, it lights up: a soft glow that
slowly breathes around it, a thin cool-white border and a brighter header.
"""

from PyQt6.QtCore import QEasingCurve, Qt, QVariantAnimation, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QGraphicsDropShadowEffect, QHeaderView, QSizePolicy, QTableWidget

_STYLE = """
    QTableWidget::item {{ padding: 0px; margin: 0px; }}
    QHeaderView::section {{ padding: 0px 2px; background-color: {header}; }}
    QTableWidget, QTableWidget > QWidget {{
        alternate-background-color: rgba(45, 45, 45, 170);
        background-color: rgba(26, 26, 26, 140);
    }}
    QTableWidget {{ border: 1px solid {border}; border-radius: 3px; }}
"""
HEADER = "rgba(45, 45, 45, 200)"
HEADER_LIT = "rgba(70, 82, 100, 225)"
BORDER_LIT = "rgba(190, 215, 255, 150)"

GLOW_COLOR = (140, 185, 255)  # Cool white-blue, next to the Play button's green glow
GLOW_PULSE_MS = 2200          # One slow breath in and out
GLOW_BLUR = (14, 26)
GLOW_ALPHA = (70, 150)


class InfoTable(QTableWidget):
    scrollbar_shown = pyqtSignal(bool)

    _MIN_ROWS = 3

    def __init__(self, headers: list[str], widths: list[int], parent=None):
        super().__init__(parent)
        self._base_width = sum(widths)
        self._widths = list(widths)
        self._focused = False
        self._hovered = False
        self._glow: QGraphicsDropShadowEffect | None = None
        self._pulse = QVariantAnimation(self)
        self._pulse.setDuration(GLOW_PULSE_MS)
        self._pulse.setStartValue(0.0)
        self._pulse.setKeyValueAt(0.5, 1.0)
        self._pulse.setEndValue(0.0)
        self._pulse.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._pulse.setLoopCount(-1)
        self._pulse.valueChanged.connect(self._on_pulse)

        self.setColumnCount(len(headers))
        self.setHorizontalHeaderLabels(headers)
        for col, width in enumerate(widths):
            self.setColumnWidth(col, width)
        self.setFixedWidth(self._base_width)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        self._setup_header()
        self.verticalHeader().setVisible(False)

        self.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self._apply_style()

        # Scroll vertically inside the table when it doesn't fit
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)

    def _setup_header(self):
        """(Re)apply header settings, also after a subclass swaps in its own header."""
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setStretchLastSection(False)
        for col in range(self.columnCount()):
            self.setColumnWidth(col, self._widths[col])

    # --- focus (controller/keyboard) ---

    def set_focused(self, focused: bool):
        if focused != self._focused:
            self._focused = focused
            self._update_highlight()

    def enterEvent(self, event):
        self._hovered = True
        self._update_highlight()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._update_highlight()
        super().leaveEvent(event)

    @property
    def lit(self) -> bool:
        return self._focused or self._hovered

    def _update_highlight(self):
        self._apply_style()
        if self.lit and self._glow is None:
            self._glow = QGraphicsDropShadowEffect(self)
            self._glow.setOffset(0, 0)
            self.setGraphicsEffect(self._glow)
            self._on_pulse(0.0)
            self._pulse.start()
        elif not self.lit and self._glow is not None:
            self._pulse.stop()
            self.setGraphicsEffect(None)  # Deletes the effect
            self._glow = None

    def _on_pulse(self, t):
        if self._glow is None:
            return
        t = float(t)
        self._glow.setBlurRadius(GLOW_BLUR[0] + (GLOW_BLUR[1] - GLOW_BLUR[0]) * t)
        self._glow.setColor(QColor(*GLOW_COLOR, int(GLOW_ALPHA[0] + (GLOW_ALPHA[1] - GLOW_ALPHA[0]) * t)))

    def _apply_style(self):
        lit = self.lit
        self.setStyleSheet(_STYLE.format(
            border=BORDER_LIT if lit else "transparent",
            header=HEADER_LIT if lit else HEADER,
        ))

    def scroll_rows(self, delta: int):
        """Scroll by whole rows (Up/Down while focused)."""
        if self.rowCount() == 0:
            return
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + delta * self.rowHeight(0))

    # --- size ---

    def _update_height(self):
        """Allow growing up to the full content height; scroll below that."""
        if self.rowCount() == 0:
            self.setMinimumHeight(0)
            self.setMaximumHeight(0)
            return

        header_height = self.horizontalHeader().height()
        row_height = self.rowHeight(0)
        rows = self.rowCount()
        self.setMaximumHeight(header_height + row_height * rows + 2)  # +2 for border
        self.setMinimumHeight(header_height + row_height * min(rows, self._MIN_ROWS) + 2)
        self._update_width()
        self.verticalScrollBar().setValue(0)

    def scrollbar_width(self) -> int:
        return self.verticalScrollBar().sizeHint().width()

    def _update_width(self):
        """Widen to the right by the scrollbar's width only while it's needed,
        so the columns stay in place whether or not the table scrolls."""
        needs_scroll = self.height() < self.maximumHeight()
        width = self._base_width + (self.scrollbar_width() if needs_scroll else 0)
        if width != self.width():
            self.setFixedWidth(width)
            self.scrollbar_shown.emit(needs_scroll)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_width()
