"""Shared look and behaviour of the detail panel's information tables (rank, backup).

Grows up to the height of its content and scrolls internally when there isn't
enough room, so the detail panel never scrolls. Widens to the right by the
scrollbar's width only while it scrolls (paired with a gutter in the detail
panel), so the columns never move. Can take controller/keyboard focus (Up/Down
scroll it a row at a time). Focused or hovered, it lights up: header like a focused button, rows lighter.
"""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import QHeaderView, QSizePolicy, QTableWidget

_STYLE = """
    QTableWidget::item {{ padding: 0px; margin: 0px; }}
    QHeaderView {{ background: transparent; }}
    QHeaderView::section {{ padding: 0px 2px; background-color: {header}; border: none; }}
    /* Top corners rounded like the buttons */
    QHeaderView::section:first {{ border-top-left-radius: {radius}px; }}
    QHeaderView::section:last {{ border-top-right-radius: {radius}px; }}
    QTableWidget, QTableWidget > QWidget {{
        alternate-background-color: {alternate};
        background-color: {base};
    }}
    QTableWidget {{ border: none; border-radius: {radius}px; }}
    QScrollBar:vertical {{ background: transparent; width: 10px; border: none; }}
    QScrollBar::handle:vertical {{
        background-color: {handle}; border-radius: 4px; min-height: 30px; margin: 2px 3px;
    }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: none; }}
"""
# (header, alternate rows, rows, scrollbar handle): normal, and lit (focused or
# hovered). Lit: the header takes a focused/hovered secondary button's colour
# (theme.SECONDARY_BTN_STYLE_FOCUSED, rgba(64, 64, 64, 0.9)); rows and scrollbar
# lighten in proportion (brightness x64/45, opacity x1.15).
NORMAL = ("rgba(45, 45, 45, 200)", "rgba(45, 45, 45, 170)", "rgba(26, 26, 26, 140)", "rgba(150, 150, 150, 140)")
LIT = ("rgba(64, 64, 64, 230)", "rgba(64, 64, 64, 196)", "rgba(37, 37, 37, 161)", "rgba(213, 213, 213, 161)")


CORNER_RADIUS = 4  # Same as the buttons (theme: border-radius: 4px)


class InfoTable(QTableWidget):
    scrollbar_shown = pyqtSignal(bool)

    _MIN_ROWS = 3

    def __init__(self, headers: list[str], widths: list[int], parent=None):
        super().__init__(parent)
        self._base_width = sum(widths)
        self._widths = list(widths)
        self._focused = False
        self._hovered = False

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

    def _apply_style(self):
        header, alternate, base, handle = LIT if self.lit else NORMAL
        self.setStyleSheet(_STYLE.format(
            header=header, alternate=alternate, base=base, handle=handle, radius=CORNER_RADIUS))

    def scroll_rows(self, delta: int):
        """Scroll by whole rows (Up/Down while focused)."""
        if self.rowCount() == 0:
            return
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + delta * self.rowHeight(0))

    # --- size ---

    def _update_height(self):
        """Allow growing up to the full content height; scroll below that.
        Without rows, just the header is shown."""
        header_height = self.horizontalHeader().height()
        if self.rowCount() == 0:
            self.setFixedHeight(header_height)
            self._update_width()
            return

        row_height = self.rowHeight(0)
        rows = self.rowCount()
        self.setMaximumHeight(header_height + row_height * rows)
        self.setMinimumHeight(header_height + row_height * min(rows, self._MIN_ROWS))
        self._update_width()
        self.verticalScrollBar().setValue(0)

    def set_header_height(self, height: int):
        """E.g. the height of the buttons next to the table."""
        self.horizontalHeader().setFixedHeight(height)
        self._update_height()

    def base_width(self) -> int:
        """Width without the scrollbar."""
        return self._base_width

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
