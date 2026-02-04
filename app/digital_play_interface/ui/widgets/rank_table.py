"""Rankings table showing game rankings across sources."""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QTableWidget, QTableWidgetItem, QHeaderView

from library import Game
from ..theme import SOURCES, get_source_name, get_source_color, TEXT, TEXT_SECONDARY


class RankingsTable(QTableWidget):
    """Table displaying game rankings across all sources.

    Columns: Rank, Change, Source (in that order).
    Sizes itself to fit all content - no internal scrolling.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setColumnCount(3)
        self.setHorizontalHeaderLabels(["Rank", "Change", "Source"])

        # Column sizing: Rank and Change fixed, Source stretches
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.setColumnWidth(0, 60)
        self.setColumnWidth(1, 70)

        self.verticalHeader().setVisible(False)
        self.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setAlternatingRowColors(True)

        # Disable scrollbars - table will size to content
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        # Make sure table sizes to content
        self.setSizeAdjustPolicy(QTableWidget.SizeAdjustPolicy.AdjustToContents)

    def set_game(self, game: Game | None):
        self.setRowCount(0)

        if not game or not game.rankings:
            self.setFixedHeight(0)
            return

        # Sort by rank
        rankings = sorted(game.rankings, key=lambda r: r.curr_rank)
        self.setRowCount(len(rankings))

        for row, ranking in enumerate(rankings):
            # Column 0: Rank
            rank_item = QTableWidgetItem(f"#{ranking.curr_rank}")
            rank_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            self.setItem(row, 0, rank_item)

            # Column 1: Change
            change = ranking.change
            if change is not None and change != 0:
                if change > 0:
                    change_text = f"▲ {change}"
                    change_color = "#27AE60"
                else:
                    change_text = f"▼ {abs(change)}"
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
        """Set fixed height to fit all rows without scrolling."""
        if self.rowCount() == 0:
            self.setFixedHeight(0)
            return

        # Calculate total height: header + all rows
        header_height = self.horizontalHeader().height()
        row_height = self.rowHeight(0) if self.rowCount() > 0 else 30
        total_height = header_height + (row_height * self.rowCount()) + 2  # +2 for border

        self.setFixedHeight(total_height)
