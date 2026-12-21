"""Rankings table showing game rankings across sources."""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics
from PyQt6.QtWidgets import QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTableWidgetItem

from library import Game
from ..theme import SOURCES, get_shown_source_name, get_source_color, TEXT_SECONDARY
from .info_table import InfoTable

SOURCE_COLUMN = 2
MIN_SOURCE_FONT_PX = 5  # A source's name never smaller (it would be cut then)
CELL_MARGIN = 3  # Each side of a cell's text (the change and rank columns: room between them and the names)
SOURCE_MARGIN = 2  # Each side of a source's name (the widest at 11px fits the room at 1280x720)
# The change and rank columns: as narrow as "▲99" and "#999" in the rows' font (Hack 11px: 20, 26 px) let
# them; a wider one ("▲201") gets a smaller font. The source names take the rest
CHANGE_WIDTH = 20 + 2 * CELL_MARGIN
RANK_WIDTH = 26 + 2 * CELL_MARGIN
TABLE_WIDTH = 238  # At first: the detail panel then gives it all the room it has (set_width)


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
    """A cell's text drawn by paint_text, whole, on one line, in font_for's font (the rows' or the biggest
    smaller one that fits), MARGIN from its sides."""

    MARGIN = CELL_MARGIN

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style() if opt.widget else self.parent().style()
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        text_rect = rect.adjusted(self.MARGIN, 0, -self.MARGIN, 0)
        text = opt.text
        opt.text = ""  # The cell's background only: the text is drawn here
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        if not text:
            return
        painter.save()
        painter.setFont(self.font_for(opt.font, text, text_rect.width()))
        painter.setPen(opt.palette.color(opt.palette.ColorRole.Text))
        self.paint_text(painter, text_rect, text)
        painter.restore()

    def font_for(self, font, text, width):
        return fitting_font(font, text, width)

    def paint_text(self, painter, rect, text):
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


class _SourceDelegate(_FittedDelegate):
    """The source column: "type | site" drawn as two columns (no |), the types centred in the first,
    the sites in the second; every name in the same font, the biggest (up to the rows') in which the widest of them all
    (theme.SOURCES, two spaces the least room between type and site) fits."""

    MARGIN = SOURCE_MARGIN

    def font_for(self, font, text, width):
        # Each as drawn: the type and the site, two spaces between them at least
        names = [get_shown_source_name(s).replace(" | ", "  ") for s in SOURCES]
        widest = max(names, key=lambda n: QFontMetrics(font).horizontalAdvance(n))
        return fitting_font(font, widest, width)

    def paint_text(self, painter, rect, text):
        """The types centred in one column, the sites in another: the widest of each (theme.SOURCES), and
        the room to spare shared between the two."""
        kind, _, site = text.rpartition(" | ")
        metrics = painter.fontMetrics()
        names = [get_shown_source_name(s).rpartition(" | ") for s in SOURCES]
        kinds = max(metrics.horizontalAdvance(k) for k, _, _ in names)
        sites = max(metrics.horizontalAdvance(s) for _, _, s in names)
        kind_width = kinds + max(0, rect.width() - kinds - sites) // 2
        middle = Qt.AlignmentFlag.AlignVCenter
        centre = Qt.AlignmentFlag.AlignHCenter | middle
        painter.drawText(rect.adjusted(0, 0, kind_width - rect.width(), 0), centre, kind)
        painter.drawText(rect.adjusted(kind_width, 0, 0, 0), centre, site)


class RankingsTable(InfoTable):
    """Table displaying game rankings across all sources.

    Columns: Change, Rank, Source (in that order). One row a source, always the same, in the order of
    SOURCES (that of the rank dots): a source the game isn't ranked by is a blank row. The rows share the
    table's whole height, down to the bottom.
    """

    HIGHLIGHT = False  # Information only: never focused (controller) nor lit (hover)
    FILL = True        # Always reaches down to the bottom: its rows share all its height

    def __init__(self, parent=None):
        super().__init__([CHANGE_WIDTH, RANK_WIDTH, TABLE_WIDTH - CHANGE_WIDTH - RANK_WIDTH], parent)  # Change, rank, source
        self._update_height()
        self.setWordWrap(False)
        fitted = _FittedDelegate(self)
        self.setItemDelegateForColumn(0, fitted)
        self.setItemDelegateForColumn(1, fitted)
        self.setItemDelegateForColumn(SOURCE_COLUMN, _SourceDelegate(self))

    def set_width(self, width: int):
        """The table this wide (the source column takes the difference); its names' font follows."""
        source = max(0, width - CHANGE_WIDTH - RANK_WIDTH)
        if source != self.columnWidth(SOURCE_COLUMN):
            self.set_column_width(SOURCE_COLUMN, source)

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
