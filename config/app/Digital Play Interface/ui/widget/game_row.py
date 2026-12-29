"""A row of the sidebar's game list: rank dots, release date, icon, name, and under the
name where the game is (GameItemDelegate paints it).

    [dots] 1998-11-21 [icon] Name of the game
                             (o)(o)(o)(o)(o)

Painted from the row's item: its game (UserRole), icon (DecorationRole), and
the *_ROLE data below (set by Sidebar._set_item_roles). The text colour tells
the game's state: installed here (white) / not here, or this machine can't play it (grey).
paint() runs for every row on screen at every repaint: keep it cheap.
"""

from PyQt6.QtCore import Qt, QPointF, QSize, QRect, QRectF
from PyQt6.QtGui import QPainter, QColor, QBrush, QLinearGradient
from PyQt6.QtWidgets import QStyledItemDelegate, QStyleOptionViewItem, QStyle

from ..input.input_mode import focus_shown
from ..theme import (
    SOURCES, get_source_color,
    TEXT, TEXT_ELSEWHERE_CABLE, TEXT_ELSEWHERE_SSH, TEXT_SECONDARY,
    BACKGROUND_HOVER, BACKGROUND_SELECTED, BACKGROUND_SELECTED_UNFOCUSED,
    SIDEBAR_ICON_SIZE, HOME_SLOTS, DRIVE_SLOTS, OUTLINE, slot_color,
)

ICON_SIZE = SIDEBAR_ICON_SIZE
DOT_SIZE = 3
DOT_SPACING = 1
DOT_MARGIN = 4
DOTS_PER_ROW = 4
DATE_WIDTH_SAMPLE = "0000-00-00"  # Date column width (YYYY-MM-DD)
DATE_GAP = 4  # Between the date and the icon (and the icon and the name)
DOTS_DATE_GAP = 6  # Between the rank dots and the date
HIGHLIGHT_FADE_START = 0.25  # Row highlights fade out linearly from this fraction of the row...
HIGHLIGHT_FADE_END = 0.75  # ...to nothing at this one (transparent beyond)
PLACE_HEIGHT = 3  # Where the game is: an oval per place under the name, twice as wide as high, one fixed slot
PLACE_WIDTH = 2 * PLACE_HEIGHT  # each (the machines' Homes, then the drives), with a light outline (theme.OUTLINE)
PLACE_SPACING = 1  # Between two ovals (outlines apart)
PLACE_TEXT_GAP = 1  # Between the name's text box and the ovals
MARQUEE_GAP = 40  # px between the end of the name and its next copy

# Item data the row is painted from
INSTALLED_ROLE = Qt.ItemDataRole.UserRole + 2
INCOMPATIBLE_ROLE = Qt.ItemDataRole.UserRole + 3
STORAGES_ROLE = Qt.ItemDataRole.UserRole + 4  # The places the game is in (theme.HOME_SLOTS, DRIVE_SLOTS)
# Not on this machine, on another machine's Home or drive: ELSEWHERE_CABLE (one over the direct cable) or
# ELSEWHERE_SSH (only over the tailnet); None: here or nowhere
ELSEWHERE_ROLE = Qt.ItemDataRole.UserRole + 5
ELSEWHERE_CABLE = "cable"
ELSEWHERE_SSH = "ssh"


class GameItemDelegate(QStyledItemDelegate):
    """Draws a game row: source color dots, release date, icon, name."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source_order = list(SOURCES.keys())
        self._num_rows = (len(self._source_order) + DOTS_PER_ROW - 1) // DOTS_PER_ROW
        # Made once: paint() runs for every row on screen, on every repaint
        self._source_brushes = {s: QBrush(QColor(get_source_color(s))) for s in self._source_order}
        self._slot_groups = [[(slot, QColor(slot_color(slot))) for slot in group]
                             for group in (HOME_SLOTS, DRIVE_SLOTS)]
        self._outline = QColor(OUTLINE)
        self._sidebar_focused = True
        # Selected row whose name scrolls (marquee): game id and current scroll offset
        self.marquee_game_id: int | None = None
        self.marquee_offset = 0.0  # Fractional px: text is drawn at sub-pixel positions

    def set_sidebar_focused(self, focused: bool):
        self._sidebar_focused = focused

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index):
        painter.save()

        if option.state & QStyle.StateFlag.State_Selected:
            color = BACKGROUND_SELECTED if self._sidebar_focused else BACKGROUND_SELECTED_UNFOCUSED
            self._fill_highlight(painter, option.rect, QColor(color))
        elif option.state & QStyle.StateFlag.State_MouseOver and not focus_shown():
            # (Keys used last: no hover, even where Qt still thinks the hidden pointer is, after the list
            # was rebuilt or scrolled under it)
            self._fill_highlight(painter, option.rect, QColor(BACKGROUND_HOVER))

        game = index.data(Qt.ItemDataRole.UserRole)
        if not game:
            painter.restore()
            return

        rect = option.rect
        y_center = rect.center().y()
        source_ids = game.source_ids

        # Draw dots
        dot_start_x = rect.left() + DOT_MARGIN
        cell_size = DOT_SIZE + DOT_SPACING
        grid_height = self._num_rows * cell_size
        grid_top = y_center - grid_height // 2

        for i, source_id in enumerate(self._source_order):
            row = i // DOTS_PER_ROW
            col = i % DOTS_PER_ROW
            dot_x = dot_start_x + col * cell_size
            dot_y = grid_top + row * cell_size

            if source_id in source_ids:
                painter.setBrush(self._source_brushes[source_id])
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(dot_x, int(dot_y), DOT_SIZE, DOT_SIZE)

        dots_width = DOTS_PER_ROW * cell_size + DOT_MARGIN

        # Text color (date and name): white installed here; on another machine only, yellow if one has it over the
        # direct cable, else dark orange; grey not anywhere or can't be played here
        is_incompatible = index.data(INCOMPATIBLE_ROLE)
        is_installed = index.data(INSTALLED_ROLE)
        if is_installed and not is_incompatible:
            text_color = TEXT
        elif index.data(ELSEWHERE_ROLE) and not is_incompatible:
            text_color = TEXT_ELSEWHERE_CABLE if index.data(ELSEWHERE_ROLE) == ELSEWHERE_CABLE else TEXT_ELSEWHERE_SSH
        else:
            text_color = TEXT_SECONDARY
        painter.setPen(QColor(text_color))

        # Draw release date (games.tsv Date) in a fixed-width column, so icons line up
        date_x = rect.left() + dots_width + DOTS_DATE_GAP
        date_width = painter.fontMetrics().horizontalAdvance(DATE_WIDTH_SAMPLE)
        if game.release_date:
            painter.drawText(
                QRect(date_x, rect.top(), date_width, rect.height()),
                Qt.AlignmentFlag.AlignVCenter, game.release_date,
            )

        # Draw icon
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        icon_x = date_x + date_width + DATE_GAP
        icon_y = y_center - ICON_SIZE // 2
        if icon and not icon.isNull():
            icon.paint(painter, icon_x, icon_y, ICON_SIZE, ICON_SIZE)

        # Draw text
        text = index.data(Qt.ItemDataRole.DisplayRole)
        text_x = icon_x + ICON_SIZE + DATE_GAP
        text_rect = QRect(text_x, rect.top(), rect.right() - text_x, rect.height())
        text_width = painter.fontMetrics().horizontalAdvance(text)
        if game.id == self.marquee_game_id and text_width > text_rect.width():
            # Scrolling name: full text shifted left, followed by a copy of itself
            # (seamless loop), clipped to the name column
            painter.setClipRect(text_rect)
            for x in (text_x - self.marquee_offset, text_x - self.marquee_offset + text_width + MARQUEE_GAP):
                painter.drawText(
                    QRectF(x, rect.top(), text_width + 1, rect.height()),
                    Qt.AlignmentFlag.AlignVCenter, text,
                )
        else:
            text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, text_rect.width())
            painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, text)

        # Where the game is, under the name: one fixed slot per place, the machines' Homes then the drives
        places = index.data(STORAGES_ROLE) or ()
        if any(slot in places for group in self._slot_groups for slot, _ in group):
            metrics = painter.fontMetrics()
            self._paint_places(painter, places, text_x, y_center + (metrics.height() + 1) // 2 + PLACE_TEXT_GAP)

        painter.restore()

    @staticmethod
    def _fill_highlight(painter: QPainter, rect: QRect, color: QColor):
        """Row highlight: solid up to HIGHLIGHT_FADE_START, then a linear fade to
        nothing at HIGHLIGHT_FADE_END (the gradient pads: transparent beyond)."""
        fade_x = rect.left() + int(rect.width() * HIGHLIGHT_FADE_START)
        end_x = rect.left() + int(rect.width() * HIGHLIGHT_FADE_END)
        gradient = QLinearGradient(fade_x, 0, end_x, 0)
        gradient.setColorAt(0, color)
        transparent = QColor(color)
        transparent.setAlpha(0)
        gradient.setColorAt(1, transparent)
        painter.fillRect(rect, gradient)

    def _paint_places(self, painter: QPainter, places, x: int, y: int):
        """The ovals from (x, y), in whole screen pixels: the interface is drawn stretched
        (ScaledHost), by a factor that isn't a whole number in most windows, which would make the
        ovals and their gaps a pixel bigger or smaller from one to the next. Every oval the same
        size, every gap the same, from the same (rounded) corner; the outline a screen pixel, outside."""
        transform = painter.deviceTransform()
        inverse, invertible = transform.inverted()
        if not invertible:
            return
        sx, sy = transform.m11(), transform.m22()
        origin = transform.map(QPointF(x, y))
        width, height = max(2, round(PLACE_WIDTH * sx)), max(1, round(PLACE_HEIGHT * sy))
        step = width + 2 + max(1, round(PLACE_SPACING * sx))  # (The outlines: a pixel each side)
        left, top = round(origin.x()) + 1, round(origin.y()) + 1
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        n = 0
        for group in self._slot_groups:
            for slot, color in group:
                if slot in places:
                    oval = QRectF(left + n * step, top, width, height)
                    painter.setBrush(self._outline)  # Drawn through the painter's own transform (its clipping stays right)
                    painter.drawEllipse(inverse.mapRect(oval.adjusted(-1, -1, 1, 1)))
                    painter.setBrush(color)
                    painter.drawEllipse(inverse.mapRect(oval))
                n += 1
        painter.restore()

    @staticmethod
    def name_offset(metrics) -> int:
        """x of the game name in a row (dots, date and icon come before it)."""
        dots_width = DOTS_PER_ROW * (DOT_SIZE + DOT_SPACING) + DOT_MARGIN
        date_width = metrics.horizontalAdvance(DATE_WIDTH_SAMPLE)
        return dots_width + DOTS_DATE_GAP + date_width + DATE_GAP + ICON_SIZE + DATE_GAP

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        return QSize(option.rect.width(), ICON_SIZE + 8)
