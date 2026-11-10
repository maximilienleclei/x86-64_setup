"""Shared look and behaviour of the detail panel's information tables (rank, backup).

Grows up to the height of its content and scrolls internally when there isn't
enough room, so the detail panel never scrolls. Widens to the right by the
scrollbar's width only while it scrolls (paired with a gutter in the detail
panel), so the columns never move. Can take controller/keyboard focus (Up/Down
scroll it a row at a time). Focused or hovered, it lights up: header like a focused button, rows lighter.

A COMPRESS table (rank, storage) never scrolls: short of room, its rows get
closer together (down to MIN_ROW_HEIGHT), their text smaller once they're too
tight for it. A FILL table (rank) also reaches all the way down, however few its
rows: they share all its height (no rows: one empty row, see set_empty_row).
"""

import math

from PyQt6.QtCore import Qt, QSize, pyqtSignal
from PyQt6.QtGui import QFont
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
# lighten too.
# Rows: both shades between the dark background (#1a1a1a) and the title row
# (darker than it, still visible against the background), opaque so a bright
# hero doesn't wash them out.
NORMAL = ("rgba(48, 48, 48, 240)", "rgb(41, 41, 41)", "rgb(34, 34, 34)", "rgba(150, 150, 150, 140)")
LIT = ("rgba(64, 64, 64, 240)", "rgb(53, 53, 53)", "rgb(44, 44, 44)", "rgba(213, 213, 213, 161)")


CORNER_RADIUS = 4  # Same as the buttons (theme: border-radius: 4px)

# Compressed rows (COMPRESS tables)
MIN_ROW_HEIGHT = 10
FONT_PX = 11        # theme
MIN_FONT_PX = 7
FONT_MARGIN = 3     # Row height - font size below which the text gets smaller


class InfoTable(QTableWidget):
    scrollbar_shown = pyqtSignal(bool)

    _MIN_ROWS = 3
    HIGHLIGHT = True  # Lit when focused or hovered (False: never, e.g. the rank table)
    COMPRESS = False  # Rows get closer together instead of scrolling
    FILL = False      # COMPRESS: as tall as there's room for, the rows sharing all of it

    def __init__(self, headers: list[str], widths: list[int], parent=None):
        super().__init__(parent)
        self._row_height = 0      # COMPRESS: rows' natural height (0: Qt's default)
        self._font_px = FONT_PX   # COMPRESS: the rows' current font size
        self._empty_row = False   # FILL: its one row is just a blank (no content)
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
        if self.COMPRESS:
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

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
        return self.HIGHLIGHT and (self._focused or self._hovered)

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

        rows = self.rowCount()
        if self.COMPRESS:
            content = self._content_rows()
            natural = self._header_space() + self.natural_row_height() * content
            self.setMaximumHeight(16777215 if self.FILL else natural)  # QWIDGETSIZE_MAX
            self._natural_height = natural
            self.setMinimumHeight(self._header_space() + MIN_ROW_HEIGHT * content)
            self._fit_rows()
        else:
            row_height = self.rowHeight(0)
            self.setMaximumHeight(header_height + row_height * rows)
            self.setMinimumHeight(header_height + row_height * min(rows, self._MIN_ROWS))
        self._update_width()
        self.verticalScrollBar().setValue(0)

    # --- compressed rows (COMPRESS) ---

    def natural_row_height(self) -> int:
        return self._row_height or self.verticalHeader().defaultSectionSize()

    def _header_space(self) -> int:
        header = self.horizontalHeader()
        return 0 if header.isHidden() else header.height()

    def sizeHint(self) -> QSize:
        """COMPRESS: all rows at their natural height (the layout may give less)."""
        hint = super().sizeHint()
        if self.COMPRESS:
            hint.setHeight(getattr(self, "_natural_height", self.minimumHeight()))
        return hint

    def set_empty_row(self):
        """FILL, nothing to show: one blank row, as tall as the table (like a single row)."""
        self.setRowCount(1)
        self._empty_row = True

    def setRowCount(self, rows: int):
        self._empty_row = False
        super().setRowCount(rows)

    def has_content(self) -> bool:
        """Any rows but a blank one (navigation skips empty tables)."""
        return self.rowCount() > 0 and not self._empty_row

    def _content_rows(self) -> int:
        return self.rowCount()

    def _fit_rows(self):
        """Share the height among the rows: natural height when there's room (FILL:
        all of it, however tall), else
        as much as each can get (the remainder going to the first ones, so the
        rows fill the table exactly); text smaller once a row is too tight for it."""
        rows = self._content_rows()
        if not self.rowCount():
            return
        space = self.height() - self._header_space()
        natural = self.natural_row_height()
        cap = space if self.FILL else natural  # FILL: rows as tall as it takes to fill it
        height = max(MIN_ROW_HEIGHT, min(cap, space // rows))
        extra = space - height * rows if height < cap else 0
        header = self.verticalHeader()
        header.setMinimumSectionSize(0)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        for row in range(rows):
            size = height + (1 if row < extra else 0)
            if self.rowHeight(row) != size:
                self.setRowHeight(row, size)
        font_px = max(MIN_FONT_PX, min(FONT_PX, height - FONT_MARGIN))  # Never bigger than normal
        if font_px != self._font_px:
            self._font_px = font_px
            self._apply_row_font()

    def _apply_row_font(self):
        """The rows' text at the current size (items set before or after a resize)."""
        for row in range(self.rowCount()):
            for col in range(self.columnCount()):
                item = self.item(row, col)
                if item is not None:
                    font = QFont(self.font())  # The table's (keeps its stretch, ScaledHost)
                    # Shrunk like the table's own font in a tall window (ScaledHost)
                    font.setPixelSize(max(1, math.floor(self._font_px * (self.property("text_scale") or 1.0) + 1e-6)))
                    item.setFont(font)

    def set_header_height(self, height: int):
        """E.g. the height of the buttons next to the table."""
        self.horizontalHeader().setFixedHeight(height)
        self._update_height()

    def base_width(self) -> int:
        """Width without the scrollbar."""
        return self._base_width

    def scrollbar_width(self) -> int:
        return self.verticalScrollBar().sizeHint().width()

    def needs_scroll(self) -> bool:
        """COMPRESS tables never scroll (their rows get closer together instead)."""
        return not self.COMPRESS and self.height() < self.maximumHeight()

    def _update_width(self):
        """Widen to the right by the scrollbar's width only while it's needed,
        so the columns stay in place whether or not the table scrolls."""
        needs_scroll = self.needs_scroll()
        width = self._base_width + (self.scrollbar_width() if needs_scroll else 0)
        if width != self.width():
            self.setFixedWidth(width)
            self.scrollbar_shown.emit(needs_scroll)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == event.Type.FontChange and self.COMPRESS and self._font_px > 0:
            self._apply_row_font()  # Rows follow the table's font (stretch)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.COMPRESS:
            self._fit_rows()
        self._update_width()
