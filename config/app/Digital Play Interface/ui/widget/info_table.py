"""Shared look and behaviour of the detail panel's tables (rank, backup, storage).

No title row, no grid, never scrolls: it has a fixed width (its columns') and
takes the height the layout gives it; short of room, its rows get closer
together (down to MIN_ROW_HEIGHT), their text smaller once they're too tight
for it. So the detail panel never needs scrolling.

A FILL table (rank, backup) reaches all the way down however few its rows: they
share all its height (nothing to show: one blank row, see set_empty_row).
A HIGHLIGHT table (storage) lights up while focused (controller) or hovered.

Subclasses fill the rows (setRowCount, setItem...), then call rows_changed().
"""

from PyQt6.QtCore import Qt, QSize
from PyQt6.QtGui import QColor, QFont
from PyQt6.QtWidgets import QHeaderView, QSizePolicy, QStyle, QStyledItemDelegate, QTableWidget

from ..input.input_mode import focus_shown
from ..theme import set_style

_STYLE = """
    QTableWidget::item {{ padding: 0px; margin: 0px; }}
    QTableWidget, QTableWidget > QWidget {{
        alternate-background-color: {alternate};
        background-color: {base};
    }}
    QTableWidget {{ border: none; border-radius: {radius}px; }}
"""
# (alternate rows, rows): normal, and lit (focused or hovered).
# Both shades between the dark background (#1a1a1a) and a button's (darker than
# it, still visible against the background), opaque so a bright hero doesn't
# wash them out.
NORMAL = ("rgb(41, 41, 41)", "rgb(34, 34, 34)")
LIT = ("rgb(53, 53, 53)", "rgb(44, 44, 44)")

CORNER_RADIUS = 4  # Same as the buttons (theme: border-radius: 4px)

MIN_ROW_HEIGHT = 10
FONT_PX = 11        # theme
MIN_FONT_PX = 7
FONT_MARGIN = 3     # Row height - font size below which the text gets smaller

_QWIDGETSIZE_MAX = 16777215

HOVER = QColor(62, 62, 62)  # A hovered row (RowHover)


class _HoverDelegate(QStyledItemDelegate):
    """Paints a RowHover table's hovered row (unless it's the selected one) under its cells."""

    def paint(self, painter, option, index):
        table = self.parent()
        if index.row() == table._hover_row and not option.state & QStyle.StateFlag.State_Selected and not focus_shown():
            painter.fillRect(option.rect, HOVER)
        super().paint(painter, option, index)


class RowHover:
    """For a table whose rows are picked (before QTableWidget in its bases; setup_hover() in __init__)."""

    def setup_hover(self):
        self._hover_row = -1
        self.setItemDelegate(_HoverDelegate(self))
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)  # Moves without a button reach mouseMoveEvent

    # The hovered row lights up as a whole (the style sheet's :hover is per cell).
    # Painted by _HoverDelegate: an item's own background colour is ignored once
    # a style sheet styles the items (the theme's QTableWidget::item).

    def _set_hover_row(self, row: int):
        if row == self._hover_row:
            return
        for r in (self._hover_row, row):
            if r >= 0:
                self.viewport().update(0, self.rowViewportPosition(r), self.viewport().width(), self.rowHeight(r))
        self._hover_row = row

    def mouseMoveEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        item = self.item(index.row(), 0) if index.isValid() else None
        self._set_hover_row(index.row() if item is not None and item.flags() & Qt.ItemFlag.ItemIsEnabled else -1)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._set_hover_row(-1)
        super().leaveEvent(event)


class InfoTable(QTableWidget):
    HIGHLIGHT = True  # Lit when focused or hovered (False: never, e.g. the rank table)
    FILL = False      # As tall as there's room for, the rows sharing all of it

    def __init__(self, widths: list[int], parent=None):
        """widths: of each column, in px (their sum is the table's width)."""
        super().__init__(parent)
        self._row_height = 0      # Rows' natural height (0: Qt's default)
        self._font_px = FONT_PX   # The rows' current font size
        self._empty_row = False   # FILL: its one row is just a blank (no content)
        self._natural_height = 0  # All rows at their natural height
        self._base_width = sum(widths)
        self._widths = list(widths)
        self._focused = False
        self._hovered = False

        self.setColumnCount(len(widths))
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setStretchLastSection(False)
        self.horizontalHeader().setMinimumSectionSize(0)  # (Its default, from the font, could widen a narrow column)
        for col, width in enumerate(widths):
            self.setColumnWidth(col, width)
        self.setFixedWidth(self._base_width)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.horizontalHeader().setVisible(False)
        self.verticalHeader().setVisible(False)

        self.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)
        self._apply_style()

        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)

    # --- highlight (controller/keyboard focus, mouse hover) ---

    def set_focused(self, focused: bool):
        if focused != self._focused:
            self._focused = focused
            self._apply_style()

    def enterEvent(self, event):
        self._hovered = True
        self._apply_style()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._apply_style()
        super().leaveEvent(event)

    @property
    def lit(self) -> bool:
        return self.HIGHLIGHT and (self._focused or self._hovered)

    def _style(self) -> str:
        alternate, base = LIT if self.lit else NORMAL
        return _STYLE.format(alternate=alternate, base=base, radius=CORNER_RADIUS)

    def _apply_style(self):
        set_style(self, self._style())

    # --- rows ---

    def rows_changed(self):
        """Call after filling the rows: sizes the table and its rows for them."""
        self._font_px = -1  # New items: give them the rows' font size
        self._update_height()

    def set_empty_row(self):
        """FILL, nothing to show: one blank row, as tall as the table (like a single row)."""
        self.setRowCount(1)
        self._empty_row = True

    def setRowCount(self, rows: int):
        self._empty_row = False
        super().setRowCount(rows)

    def has_content(self) -> bool:
        """Any rows but a blank one."""
        return self.rowCount() > 0 and not self._empty_row

    # --- size ---

    def set_column_width(self, col: int, width: int):
        """Column col this wide, the table with it (its width: its columns')."""
        self._widths[col] = width
        self._base_width = sum(self._widths)
        self.setColumnWidth(col, width)
        self.setFixedWidth(self._base_width)

    def base_width(self) -> int:
        return self._base_width

    def natural_row_height(self) -> int:
        return self._row_height or self.verticalHeader().defaultSectionSize()

    def sizeHint(self) -> QSize:
        """All rows at their natural height (the layout may give less)."""
        hint = super().sizeHint()
        hint.setHeight(self._natural_height or self.minimumHeight())
        return hint

    def _update_height(self):
        """Height limits for the current rows: from all of them at MIN_ROW_HEIGHT
        up to their natural height (FILL: no upper limit). No rows: no height."""
        rows = self.rowCount()
        if rows == 0:
            self.setFixedHeight(0)
            return
        self._natural_height = self.natural_row_height() * rows
        self.setMaximumHeight(_QWIDGETSIZE_MAX if self.FILL else self._natural_height)
        self.setMinimumHeight(MIN_ROW_HEIGHT * rows)
        self._fit_rows()
        self.verticalScrollBar().setValue(0)

    def _fit_rows(self):
        """Share the height among the rows: their natural height when there's room
        (FILL: all of it, however tall), else as much as each can get (the
        remainder going to the first ones, so the rows fill the table exactly);
        text smaller once a row is too tight for it."""
        rows = self.rowCount()
        if not rows:
            return
        space = self.height()
        cap = space if self.FILL else self.natural_row_height()
        height = max(MIN_ROW_HEIGHT, min(cap, space // rows))
        extra = space - height * rows if height < cap else 0
        header = self.verticalHeader()
        header.setMinimumSectionSize(0)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        for row in range(rows):
            size = height + (1 if row < extra else 0)
            if self.rowHeight(row) != size:
                self.setRowHeight(row, size)
        self.updateGeometries()  # Scroll range for the new heights now, not on the next event loop pass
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
                    font = QFont(item.font())
                    font.setPixelSize(self._font_px)
                    item.setFont(font)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_rows()
