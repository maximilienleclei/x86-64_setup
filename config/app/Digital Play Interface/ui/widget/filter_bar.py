"""The sidebar's filter, under the search box: three kinds of choices, one under the other.

    [Sources] [Top 5] [5-10] [10-25] [25-50] [A-Z] [Date]     what to list, in what order: one always chosen
    (icon) (icon) (icon) ...                                  a platform: its games only (none chosen: all)
    (o) (o) (o) ...                                           a source: its ranking (none chosen: every source)

The platforms are RetroArch's menu icons (its "monochrome" theme, retroarch-assets-xmb), in
release order; a source is a circle in its colour (the one of the rank dots in each game's
row). A chosen platform or source chosen again lets it go. The sidebar applies the three
together (Sidebar._rebuild_list). Driven by the mouse (a click; a name on hover) or the
controller (a cursor moved cell to cell: move(), activate(); ui/input/navigation.py).
"""

from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import QToolTip, QWidget

from ..theme import ACCENT, TEXT, TEXT_SECONDARY, get_source_color, get_source_name

FILTER_TOP_5 = "__top_5__"
FILTER_TOP_5_10 = "__top_5_10__"
FILTER_TOP_10_25 = "__top_10_25__"
FILTER_TOP_25_50 = "__top_25_50__"
FILTER_ALPHABETICAL = "__alphabetical__"
FILTER_DATE = "__date__"
# The first line: (label, key); None: the games on most sources first
ORDERS = [
    ("Sources", None),
    ("Top 5", FILTER_TOP_5),
    ("5-10", FILTER_TOP_5_10),
    ("10-25", FILTER_TOP_10_25),
    ("25-50", FILTER_TOP_25_50),
    ("A-Z", FILTER_ALPHABETICAL),
    ("Date", FILTER_DATE),
]
RANK_RANGES = {  # A rank filter -> (min_rank, max_rank)
    FILTER_TOP_5: (1, 5),
    FILTER_TOP_5_10: (6, 10),
    FILTER_TOP_10_25: (11, 25),
    FILTER_TOP_25_50: (26, 50),
}

RETROARCH_ICONS = Path("/usr/share/retroarch/assets/xmb/monochrome/png")
# A platform (its library folder's name, without the date) -> its RetroArch icon, and a number drawn on it
# where RetroArch has none of its own (the one of the platform before). Windows: drawn (WINDOWS_ICON).
PLATFORM_ICONS = {
    "Arcade": ("MAME", ""),
    "Family Computer": ("Nintendo - Family Computer Disk System", ""),
    "Sega Mark III": ("Sega - Master System - Mark III", ""),
    "Mega Drive": ("Sega - Mega Drive - Genesis", ""),
    "Game Boy": ("Nintendo - Game Boy", ""),
    "Sega Game Gear": ("Sega - Game Gear", ""),
    "Super Famicom": ("Nintendo - Super Nintendo Entertainment System", ""),
    "PC Engine Super CD-ROM²": ("NEC - PC Engine CD - TurboGrafx-CD", ""),
    "PlayStation": ("Sony - PlayStation", ""),
    "Nintendo 64": ("Nintendo - Nintendo 64", ""),
    "Game Boy Color": ("Nintendo - Game Boy Color", ""),
    "Sega Dreamcast": ("Sega - Dreamcast", ""),
    "PlayStation 2": ("Sony - PlayStation 2", ""),
    "Game Boy Advance": ("Nintendo - Game Boy Advance", ""),
    "Nintendo GameCube": ("Nintendo - GameCube", ""),
    "Xbox": ("Microsoft - Xbox", ""),
    "Nintendo DS": ("Nintendo - Nintendo DS", ""),
    "PlayStation Portable": ("Sony - PlayStation Portable", ""),
    "Xbox 360": ("Microsoft - Xbox 360", ""),
    "PlayStation 3": ("Sony - PlayStation 3", ""),
    "Nintendo Wii": ("Nintendo - Wii", ""),
    "Nintendo 3DS": ("Nintendo - Nintendo 3DS", ""),
    "Nintendo Wii U": ("Nintendo - Wii U", ""),
    "PlayStation 4": ("Sony - PlayStation 4", ""),
    "Xbox One": ("Microsoft - Xbox One", ""),
    "Nintendo Switch": ("Nintendo - Switch", ""),
    "PlayStation 5": ("Sony - PlayStation 4", "5"),
    "Nintendo Switch 2": ("Nintendo - Switch", "2"),
    "Android": ("Google - Android (Misc)", ""),
}
WINDOWS_ICON = "Windows"

ORDER_HEIGHT = 20  # The first line's buttons
ORDER_FONT_PX = 11
PLATFORM_CELL = 34  # A platform's square (its icon inside, PLATFORM_PADDING from its edges)
PLATFORM_PADDING = 4
SOURCE_CELL = 18  # A source's square (its circle inside)
SOURCE_DOT = 10
SPACING = 3  # Between two cells of a line
LINE_SPACING = 6  # Between two lines
UNCHOSEN_OPACITY = 0.45  # The others, once a platform or source is chosen
CELL_BACKGROUND = QColor(45, 45, 45, 80)  # As the search box (sidebar.FIELD_BACKGROUND)
CHOSEN_BACKGROUND = QColor(255, 255, 255, 70)  # The chosen cell of a line: lighter, over any hero


@dataclass(frozen=True)
class Cell:
    kind: str  # "order", "platform" or "source"
    value: str | None
    rect: QRectF
    line: int  # Its line (the platforms take several)


class FilterBar(QWidget):
    changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.order: str | None = None
        self.platform: str | None = None
        self.source: str | None = None
        self._platforms: list[str] = []
        self._sources: list[str] = []
        self._counts: dict[tuple[str, str], int] = {}  # (kind, value) -> its games (tooltips)
        self._icons: dict[str, QPixmap | None] = {}
        self._cells: list[Cell] = []
        self._cursor: int | None = None  # The controller's cell (index in _cells), shown while lit
        self._lit = False
        self.setMouseTracking(True)

    # --- contents ---

    def set_choices(self, platforms: list[str], sources: list[str]):
        """The platforms (in their order) and sources there are."""
        self._platforms, self._sources = list(platforms), list(sources)
        if self.platform not in self._platforms:
            self.platform = None
        self._layout()

    def set_counts(self, counts: dict[tuple[str, str], int]):
        self._counts = counts

    def reset(self) -> bool:
        """Back to every game, most sources first (True: it changed)."""
        if (self.order, self.platform, self.source) == (None, None, None):
            return False
        self.order = self.platform = self.source = None
        self.update()
        self.changed.emit()
        return True

    def step_platform(self, delta: int):
        """The next (+1) / previous (-1) platform, none before the first and after the last."""
        choices = [None] + self._platforms
        index = (choices.index(self.platform) + delta) % len(choices)
        self.platform = choices[index]
        self.update()
        self.changed.emit()

    def choose(self, kind: str, value: str | None):
        """A click: an order is chosen; a platform or source toggles."""
        if kind == "order":
            self.order = value
        elif kind == "platform":
            self.platform = None if self.platform == value else value
        else:
            self.source = None if self.source == value else value
        self.update()
        self.changed.emit()

    # --- the controller's cursor ---

    def set_lit(self, lit: bool, from_below: bool = False):
        """The controller's focus on it: its cursor on the first cell (from above) or the last line's
        first (from below)."""
        self._lit = lit
        if lit and self._cells:
            line = self._cells[-1].line if from_below else 0
            self._cursor = next(i for i, c in enumerate(self._cells) if c.line == line)
        self.update()

    def move(self, d_line: int, d_cell: int) -> bool:
        """The cursor a line up/down (to the nearest cell) or a cell left/right. False: none that way."""
        if self._cursor is None:
            return False
        here = self._cells[self._cursor]
        if d_cell:
            target = self._cursor + d_cell
            if not 0 <= target < len(self._cells) or self._cells[target].line != here.line:
                return False
        else:
            line = [i for i, c in enumerate(self._cells) if c.line == here.line + d_line]
            if not line:
                return False
            target = min(line, key=lambda i: abs(self._cells[i].rect.center().x() - here.rect.center().x()))
        self._cursor = target
        self.update()
        return True

    def activate(self):
        if self._cursor is not None:
            cell = self._cells[self._cursor]
            self.choose(cell.kind, cell.value)

    # --- layout ---

    def _layout(self):
        width = self.width()
        cells = []
        y = 0.0
        line = 0
        order_width = (width - SPACING * (len(ORDERS) - 1)) / len(ORDERS)
        for i, (_, key) in enumerate(ORDERS):
            cells.append(Cell("order", key, QRectF(i * (order_width + SPACING), y, order_width, ORDER_HEIGHT), line))
        y += ORDER_HEIGHT + LINE_SPACING
        line += 1
        per_line = max(1, int((width + SPACING) // (PLATFORM_CELL + SPACING)))
        for i, platform in enumerate(self._platforms):
            if i and i % per_line == 0:
                y += PLATFORM_CELL + SPACING
                line += 1
            x = (i % per_line) * (PLATFORM_CELL + SPACING)
            cells.append(Cell("platform", platform, QRectF(x, y, PLATFORM_CELL, PLATFORM_CELL), line))
        if self._platforms:
            y += PLATFORM_CELL + LINE_SPACING
            line += 1
        per_line = max(1, int((width + SPACING) // (SOURCE_CELL + SPACING)))
        for i, source in enumerate(self._sources):
            if i and i % per_line == 0:
                y += SOURCE_CELL + SPACING
                line += 1
            x = (i % per_line) * (SOURCE_CELL + SPACING)
            cells.append(Cell("source", source, QRectF(x, y, SOURCE_CELL, SOURCE_CELL), line))
        if self._sources:
            y += SOURCE_CELL
        self._cells = cells
        if self._cursor is not None and self._cursor >= len(cells):
            self._cursor = None
        height = round(y)
        if self.minimumHeight() != height:
            self.setFixedHeight(height)
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize().width() != event.size().width():
            self._layout()

    # --- painting ---

    def _icon(self, platform: str) -> QPixmap | None:
        if platform not in self._icons:
            name = PLATFORM_ICONS.get(platform, ("", ""))[0]
            pixmap = QPixmap(str(RETROARCH_ICONS / f"{name}.png")) if name else QPixmap()
            self._icons[platform] = None if pixmap.isNull() else pixmap
        return self._icons[platform]

    def _chosen(self, cell: Cell) -> bool:
        return {"order": self.order, "platform": self.platform, "source": self.source}[cell.kind] == cell.value

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            font = QFont(self.font())
            font.setPixelSize(ORDER_FONT_PX)
            for i, cell in enumerate(self._cells):
                chosen = self._chosen(cell)
                p.setOpacity(1.0)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(CHOSEN_BACKGROUND if chosen else CELL_BACKGROUND)
                if cell.kind != "source" or chosen:
                    p.drawRoundedRect(cell.rect, 4, 4)
                if self._lit and i == self._cursor:
                    p.setPen(QPen(QColor(ACCENT), 1))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRoundedRect(cell.rect.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
                if cell.kind == "order":
                    p.setFont(font)
                    p.setPen(QColor(TEXT if chosen else TEXT_SECONDARY))
                    label = next(label for label, key in ORDERS if key == cell.value)
                    p.drawText(cell.rect, Qt.AlignmentFlag.AlignCenter, label)
                    continue
                chosen_one = self.platform if cell.kind == "platform" else self.source
                p.setOpacity(UNCHOSEN_OPACITY if chosen_one is not None and not chosen else 1.0)
                if cell.kind == "platform":
                    self._paint_platform(p, cell)
                else:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(get_source_color(cell.value)))
                    p.drawEllipse(cell.rect.center(), SOURCE_DOT / 2, SOURCE_DOT / 2)

    def _paint_platform(self, p: QPainter, cell: Cell):
        inner = cell.rect.adjusted(PLATFORM_PADDING, PLATFORM_PADDING, -PLATFORM_PADDING, -PLATFORM_PADDING)
        if cell.value == WINDOWS_ICON:  # Four panes
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("white"))
            pane = inner.width() * 0.36
            gap = inner.width() * 0.06
            left = inner.center().x() - pane - gap / 2
            top = inner.center().y() - pane - gap / 2
            for dx in (0, pane + gap):
                for dy in (0, pane + gap):
                    p.drawRect(QRectF(left + dx, top + dy, pane, pane))
            return
        icon = self._icon(cell.value)
        if icon is None:  # No icon: its name, small
            font = QFont(self.font())
            font.setPixelSize(8)
            p.setFont(font)
            p.setPen(QColor(TEXT))
            p.drawText(cell.rect, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, cell.value)
            return
        p.drawPixmap(inner, icon, QRectF(icon.rect()))
        number = PLATFORM_ICONS.get(cell.value, ("", ""))[1]
        if number:  # Its number, bottom right, on a dark disc
            r = 5.5
            centre = QPointF(cell.rect.right() - r - 1, cell.rect.bottom() - r - 1)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(20, 20, 20, 220))
            p.drawEllipse(centre, r, r)
            font = QFont(self.font())
            font.setPixelSize(9)
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor("white"))
            p.drawText(QRectF(centre.x() - r, centre.y() - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, number)

    # --- mouse ---

    def _cell_at(self, pos) -> Cell | None:
        return next((c for c in self._cells if c.rect.contains(QPointF(pos))), None)

    def mousePressEvent(self, event):
        cell = self._cell_at(event.position())
        if cell is not None and event.button() == Qt.MouseButton.LeftButton:
            self.choose(cell.kind, cell.value)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            cell = self._cell_at(event.position() if hasattr(event, "position") else event.pos())
            if cell is None or cell.kind == "order":
                QToolTip.hideText()
            else:
                name = cell.value if cell.kind == "platform" else get_source_name(cell.value)
                count = self._counts.get((cell.kind, cell.value))
                QToolTip.showText(event.globalPos(), name if count is None else f"{name} ({count})", self)
            return True
        return super().event(event)
