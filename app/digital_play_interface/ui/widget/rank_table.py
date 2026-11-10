"""Rankings table showing game rankings across sources."""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QTableWidgetItem

from library import Game
from ..theme import get_source_name, get_source_color, TEXT_SECONDARY
from .info_table import InfoTable


class RankingsTable(InfoTable):
    HIGHLIGHT = False  # Information only: never focused (controller) nor lit (hover)
    COMPRESS = True  # Fits all its sources (up to 15) under the hero
    FILL = True      # Always reaches down as far: its rows share all its height
    TITLE_ROW = False  # No column titles: the rows speak for themselves
    """Table displaying game rankings across all sources.

    Columns (no title row): Rank, Change, Source (in that order). The rows share the table's
    whole height, down to the bottom (a game without rankings: one blank row).
    """

    def __init__(self, parent=None):
        super().__init__(["Rank", "±", "Source"], [35, 30, 145], parent)

    def set_game(self, game: Game | None):
        self.setRowCount(0)

        if not game or not game.rankings:
            self.set_empty_row()
            self._update_height()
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

        self._font_px = -1  # New items: give them the rows' font size
        self._update_height()
