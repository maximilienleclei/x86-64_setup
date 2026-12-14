"""Rankings table showing game rankings across sources."""

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidgetItem

from library import Game
from ..theme import SOURCES, get_shown_source_name, get_source_color, TEXT_SECONDARY
from .info_table import InfoTable

SOURCE_COLUMN = 2
MIN_SOURCE_FONT_PX = 5  # A source's name never smaller (it would be cut then)
CELL_MARGIN = 1  # Each side of a cell's text
# The change and rank columns: as narrow as "▲99" and "#999" in the rows' font (Hack 11px: 20, 26 px) let
# them; a wider one ("▲201") gets a smaller font. The source names take the rest
CHANGE_WIDTH = 20 + 2 * CELL_MARGIN
RANK_WIDTH = 26 + 2 * CELL_MARGIN


def fitting_font(font: QFont, text: str, width: int) -> QFont:
    """font, or smaller: the biggest size (in whole px) at which text fits width on one line."""
    fitted = QFont(font)
    px = font.pixelSize() if font.pixelSize() > 0 else round(QFontMetrics(font).height())
    while px > MIN_SOURCE_FONT_PX:
        fitted.setPixelSize(px)
        if QFontMetrics(fitted).horizontalAdvance(text) <= width:
            break
        px -= 1
    fitted.setPixelSize(px)
    return fitted


class _FittedDelegate(QStyledItemDelegate):
    """A cell's text drawn by paint_text (whole, on one line, in the rows' font or the biggest smaller one
    that fits), CELL_MARGIN from its sides."""

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style() if opt.widget else self.parent().style()
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        text_rect = rect.adjusted(CELL_MARGIN, 0, -CELL_MARGIN, 0)
        text = opt.text
        opt.text = ""  # The cell's background only: the text is drawn here
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        if not text:
            return
        painter.save()
        painter.setFont(fitting_font(opt.font, text, text_rect.width()))
        painter.setPen(opt.palette.color(opt.palette.ColorRole.Text))
        self.paint_text(painter, text_rect, text)
        painter.restore()

    def paint_text(self, painter, rect, text):
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


class _SourceDelegate(_FittedDelegate):
    """The source column: "type | site", the type from the left edge, the site to the right edge, the |
    halfway between them; every name spans the same width (sized to the longest's need: fitting_font)."""

    def paint_text(self, painter, rect, text):
        kind, sep, site = text.rpartition(" | ")
        if not sep:
            painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
            return
        metrics = painter.fontMetrics()
        middle = Qt.AlignmentFlag.AlignVCenter
        painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | middle, kind)
        painter.drawText(rect, Qt.AlignmentFlag.AlignRight | middle, site)
        kind_end = rect.left() + metrics.horizontalAdvance(kind)
        site_start = rect.right() + 1 - metrics.horizontalAdvance(site)
        bar = metrics.horizontalAdvance("|")
        x = (kind_end + site_start - bar) / 2
        painter.drawText(QRect(round(x), rect.top(), bar + 1, rect.height()), Qt.AlignmentFlag.AlignLeft | middle, "|")


class RankingsTable(InfoTable):
    """Table displaying game rankings across all sources.

    Columns: Change, Rank, Source (in that order). One row a source, always the same, in the order of
    SOURCES (that of the dots): a source the game isn't ranked by is a blank row. The rows share the
    table's whole height, down to the bottom.
    """

    HIGHLIGHT = False  # Information only: never focused (controller) nor lit (hover)
    FILL = True        # Always reaches down to the bottom: its rows share all its height

    def __init__(self, parent=None):
        super().__init__([CHANGE_WIDTH, RANK_WIDTH, 210 - CHANGE_WIDTH - RANK_WIDTH], parent)  # Change, rank, source
        self._update_height()
        self.setWordWrap(False)
        fitted = _FittedDelegate(self)
        self.setItemDelegateForColumn(0, fitted)
        self.setItemDelegateForColumn(1, fitted)
        self.setItemDelegateForColumn(SOURCE_COLUMN, _SourceDelegate(self))

    def set_game(self, game: Game | None):
        self.setRowCount(0)

        by_source = {r.source: r for r in (game.rankings if game else [])}
        self.setRowCount(len(SOURCES))  # Each source in its own row: blank where the game has none
        for row, source in enumerate(SOURCES):
            ranking = by_source.get(source)
            if ranking is None:
                continue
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
            source_item = QTableWidgetItem(get_shown_source_name(ranking.source))
            source_item.setForeground(QColor(get_source_color(ranking.source)))
            self.setItem(row, 2, source_item)

        self.rows_changed()
