"""Rankings table showing game rankings across sources."""

import re

from PyQt6.QtCore import QElapsedTimer, QRect, Qt, QTimer
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidgetItem

from library import Game
from ..theme import get_source_name, get_source_color, TEXT_SECONDARY
from .game_row import MARQUEE_GAP
from .info_table import InfoTable

SOURCE_COLUMN = 2
MARQUEE_SPEED = 40  # px/s (as the sidebar's selected name)
MARQUEE_START_PAUSE_MS = 300  # Still once hovered, then loops
MARQUEE_FRAME_MS = 16


def table_name(name: str) -> str:
    """A source's name as the table shows it: a space after each comma, its words capitalized
    ("f(μ rating,# ratings) (Grouvee)" -> "f(μ Rating, # Ratings) (Grouvee)"; f and μ stay symbols)."""
    name = re.sub(r",(?! )", ", ", name)
    return re.sub(r"\b([a-z])(?=[a-z])", lambda m: m.group(1).upper(), name)


class _SourceDelegate(QStyledItemDelegate):
    """The source column: a name too long for it is cut (…), and scrolls in an endless loop while its
    row is hovered (the table's _marquee_row, by _marquee_offset px)."""

    def paint(self, painter, option, index):
        table = self.parent()
        if index.row() != table._marquee_row:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        style = opt.widget.style() if opt.widget else table.style()
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        if opt.fontMetrics.horizontalAdvance(text) <= rect.width():
            super().paint(painter, option, index)
            return
        opt.text = ""  # The row's background only: the text is drawn here, moving
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        painter.save()
        painter.setClipRect(rect)
        painter.setFont(opt.font)
        painter.setPen(opt.palette.color(opt.palette.ColorRole.Text))
        width = opt.fontMetrics.horizontalAdvance(text)
        x = rect.left() - table._marquee_offset % (width + MARQUEE_GAP)
        while x < rect.right():
            painter.drawText(QRect(round(x), rect.top(), width + 1, rect.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
            x += width + MARQUEE_GAP
        painter.restore()


class RankingsTable(InfoTable):
    """Table displaying game rankings across all sources.

    Columns: Change, Rank, Source (in that order). The rows share the table's
    whole height, down to the bottom (a game without rankings: one blank row).
    """

    HIGHLIGHT = False  # Information only: never focused (controller) nor lit (hover)
    FILL = True        # Always reaches down to the bottom: its rows share all its height

    def __init__(self, parent=None):
        super().__init__([30, 35, 145], parent)  # Change, rank, source
        self._update_height()
        # Hovered row: its source's name scrolls when it's cut
        self._marquee_row = -1
        self._marquee_offset = 0.0
        self._marquee_clock = QElapsedTimer()
        self._marquee_timer = QTimer(self)
        self._marquee_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._marquee_timer.setInterval(MARQUEE_FRAME_MS)
        self._marquee_timer.timeout.connect(self._step_marquee)
        self.setItemDelegateForColumn(SOURCE_COLUMN, _SourceDelegate(self))
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

    def _hover_row(self, row: int):
        """The mouse over row (-1: none): its name scrolls, from the start."""
        if row == self._marquee_row:
            return
        old, self._marquee_row = self._marquee_row, row
        self._marquee_offset = 0.0
        if row >= 0 and self.has_content():
            self._marquee_clock.start()
            self._marquee_timer.start()
        else:
            self._marquee_timer.stop()
        for r in (old, row):
            if 0 <= r < self.rowCount():
                self.viewport().update(self.visualRect(self.model().index(r, SOURCE_COLUMN)))

    def _step_marquee(self):
        elapsed = self._marquee_clock.elapsed() - MARQUEE_START_PAUSE_MS
        self._marquee_offset = max(0.0, elapsed) * MARQUEE_SPEED / 1000
        if 0 <= self._marquee_row < self.rowCount():
            self.viewport().update(self.visualRect(self.model().index(self._marquee_row, SOURCE_COLUMN)))

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        self._hover_row(self.rowAt(round(event.position().y())))

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._hover_row(-1)

    def set_game(self, game: Game | None):
        self._hover_row(-1)
        self.setRowCount(0)

        if not game or not game.rankings:
            self.set_empty_row()
            self.rows_changed()
            return

        # Sort by rank, putting fallen-off games (-1) at the bottom
        rankings = sorted(game.rankings, key=lambda r: (r.curr_rank == -1, r.curr_rank if r.curr_rank != -1 else 0))
        self.setRowCount(len(rankings))

        for row, ranking in enumerate(rankings):
            # Column 1: Rank
            rank_text = "—" if ranking.curr_rank == -1 else f"#{ranking.curr_rank}"
            rank_item = QTableWidgetItem(rank_text)
            rank_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            if ranking.curr_rank == -1:
                rank_item.setForeground(QColor(TEXT_SECONDARY))
            self.setItem(row, 1, rank_item)

            # Column 0: Delta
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
            self.setItem(row, 0, change_item)

            # Column 2: Source name with color
            source_item = QTableWidgetItem(table_name(get_source_name(ranking.source)))
            source_item.setForeground(QColor(get_source_color(ranking.source)))
            self.setItem(row, 2, source_item)

        self.rows_changed()
