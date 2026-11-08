"""Rankings table showing game rankings across sources."""

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QTableWidget, QTableWidgetItem, QHeaderView, QSizePolicy

from library import Game
from ..theme import get_source_name, get_source_color, TEXT_SECONDARY


class RankingsTable(QTableWidget):
    """Table displaying game rankings across all sources.

    Columns: Rank, Change, Source (in that order).
    Grows up to the height of its content and scrolls internally
    when there isn't enough room, so the detail panel never scrolls.
    """

    scrollbar_shown = pyqtSignal(bool)

    _BASE_WIDTH = 215
    _MIN_ROWS = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(3)
        self.setHorizontalHeaderLabels(["Rank", "±", "Source"])

        # Compact column widths
        self.setColumnWidth(0, 40)   # Rank
        self.setColumnWidth(1, 35)   # Delta
        self.setColumnWidth(2, 140)  # Source
        self.setFixedWidth(self._BASE_WIDTH)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)

        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setStretchLastSection(False)

        self.verticalHeader().setVisible(False)

        # Compact styling with explicit alternating row colors
        self.setStyleSheet(f"""
            QTableWidget::item {{ padding: 0px; margin: 0px; }}
            QHeaderView::section {{ padding: 0px 2px; background-color: rgba(45, 45, 45, 200); }}
            QTableWidget, QTableWidget > QWidget {{
                alternate-background-color: rgba(45, 45, 45, 170);
                background-color: rgba(26, 26, 26, 140);
            }}
        """)
        self.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)

        # Scroll vertically inside the table when it doesn't fit
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)

    def set_game(self, game: Game | None):
        self.setRowCount(0)

        if not game or not game.rankings:
            self.setMinimumHeight(0)
            self.setMaximumHeight(0)
            return

        # Sort by rank, putting fallen-off games (-1) at the bottom
        rankings = sorted(game.rankings, key=lambda r: (r.curr_rank == -1, r.curr_rank if r.curr_rank != -1 else 0))
        self.setRowCount(len(rankings))

        for row, ranking in enumerate(rankings):
            # Column 0: Rank
            rank_text = "—" if ranking.curr_rank == -1 else f"#{ranking.curr_rank}"
            rank_item = QTableWidgetItem(rank_text)
            rank_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if ranking.curr_rank == -1:
                rank_item.setForeground(QColor(TEXT_SECONDARY))
            self.setItem(row, 0, rank_item)

            # Column 1: Delta
            # Special case: if game fell off (curr_rank = -1), show red ▼ with no number
            if ranking.curr_rank == -1:
                change_text = "▼"
                change_color = "#E74C3C"
            else:
                change = ranking.change
                if change is not None and change != 0:
                    if change > 0:
                        change_text = f"▲{change}"
                        change_color = "#27AE60"
                    else:
                        change_text = f"▼{abs(change)}"
                        change_color = "#E74C3C"
                else:
                    change_text = "—"
                    change_color = TEXT_SECONDARY

            change_item = QTableWidgetItem(change_text)
            change_item.setForeground(QColor(change_color))
            change_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setItem(row, 1, change_item)

            # Column 2: Source name with color
            source_item = QTableWidgetItem(get_source_name(ranking.source))
            source_item.setForeground(QColor(get_source_color(ranking.source)))
            self.setItem(row, 2, source_item)

        # Calculate and set fixed height to fit all rows
        self._update_height()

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
        width = self._BASE_WIDTH + (self.scrollbar_width() if needs_scroll else 0)
        if width != self.width():
            self.setFixedWidth(width)
            self.scrollbar_shown.emit(needs_scroll)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_width()
