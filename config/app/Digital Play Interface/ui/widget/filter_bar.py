"""The sidebar's filter: three kinds of choices, in two FilterBars.

Under the search box, one line under the other:
    [Date] [A-Z] [# Sources] [# Top 5s]      what to list, in what order: one always chosen
    (o) (o) (o) ...                       a source: its ranking (none chosen: every source)
Down the window's left edge, a column (PlatformBar):
    (icon)                                a platform: its games only (none chosen: all)
    (icon)
    ...

The platforms are their logos (paths.PLATFORM_LOGOS: one SVG a platform, kept out of git, their
black turned white for the dark background), else RetroArch's menu icons (its "monochrome" theme,
retroarch-assets-xmb), in release order, as big as the column's height lets them; a source is a circle in its colour (the
one of the rank dots in each game's row). A chosen platform or source chosen again lets it go.
The sidebar applies the three together (Sidebar._filter_games). Driven by the mouse (a click; a source's name on hover) or the
controller (a cursor moved cell to cell: move(), activate(); ui/input/navigation.py).
"""

from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPixmap
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import QLabel, QWidget

from paths import PLATFORM_LOGOS
from ..input.input_mode import focus_shown, mode as input_mode
from ..theme import TEXT, TEXT_SECONDARY, get_shown_source_name, get_source_color

FILTER_TOP_5 = "__top_5__"
FILTER_ALPHABETICAL = "__alphabetical__"
FILTER_DATE = "__date__"
# The first line: (label, key); None: the games on most sources first
ORDERS = [
    ("Date", FILTER_DATE),
    ("A-Z", FILTER_ALPHABETICAL),
    ("# Sources", None),
    ("# Top 5s", FILTER_TOP_5),
]
RANK_RANGES = {  # A rank filter -> (min_rank, max_rank)
    FILTER_TOP_5: (1, 5),
}

RETROARCH_ICONS = Path("/usr/share/retroarch/assets/xmb/monochrome/png")
# A platform (its library folder's name, without the date) -> its RetroArch icon, and its number, drawn on it
# (a family's consoles look alike); one RetroArch has no icon of its own for has the one before's
# (PlayStation 5, Switch 2). Windows: drawn (WINDOWS_ICON).
PLATFORM_ICONS = {
    "Arcade": ("FBNeo - Arcade Games", ""),  # (A cabinet; MAME's own is its name)
    "Family Computer": ("Nintendo - Family Computer Disk System", ""),
    "Sega Mark III": ("Sega - Master System - Mark III", ""),
    "Mega Drive": ("Sega - Mega Drive - Genesis", ""),
    "Game Boy": ("Nintendo - Game Boy", ""),
    "Sega Game Gear": ("Sega - Game Gear", ""),
    "Super Famicom": ("Nintendo - Super Nintendo Entertainment System", ""),
    "PC Engine Super CD-ROM²": ("NEC - PC Engine CD - TurboGrafx-CD", ""),
    "PlayStation": ("Sony - PlayStation", "1"),
    "Nintendo 64": ("Nintendo - Nintendo 64", "64"),
    "Game Boy Color": ("Nintendo - Game Boy Color", ""),
    "Sega Dreamcast": ("Sega - Dreamcast", ""),
    "PlayStation 2": ("Sony - PlayStation 2", "2"),
    "Game Boy Advance": ("Nintendo - Game Boy Advance", ""),
    "Nintendo GameCube": ("Nintendo - GameCube", ""),
    "Xbox": ("Microsoft - Xbox", ""),
    "Nintendo DS": ("Nintendo - Nintendo DS", ""),
    "PlayStation Portable": ("Sony - PlayStation Portable", ""),
    "Xbox 360": ("Microsoft - Xbox 360", "360"),
    "PlayStation 3": ("Sony - PlayStation 3", "3"),
    "Nintendo Wii": ("Nintendo - Wii", ""),
    "Nintendo 3DS": ("Nintendo - Nintendo 3DS", ""),
    "Nintendo Wii U": ("Nintendo - Wii U", ""),
    "PlayStation 4": ("Sony - PlayStation 4", "4"),
    "Nintendo Switch": ("Nintendo - Switch", "1"),
    "PlayStation 5": ("Sony - PlayStation 4", "5"),
    "Nintendo Switch 2": ("Nintendo - Switch", "2"),
    "Android": ("Google - Android (Misc)", ""),
}
WINDOWS_ICON = "Windows"

ORDER_HEIGHT = 20  # The first line's buttons
ORDER_FONT_PX = 11
ORDER_PADDING = 8  # Between a button's label and its edges
PLATFORM_CELL = 34  # A platform's height at most (its logo, or icon in a square, PLATFORM_PADDING of it from its edges)
PLATFORM_PADDING = 0.12
SOURCE_CELL = 18  # A source's square (its circle inside)
SOURCE_DOT = 10
SOURCE_CELL_MIN = 14  # Smaller, to keep them on one line
SPACING = 3  # Between two cells of a line
LINE_SPACING = 6  # Between two lines
TIP_GAP = 5  # A source's name: this far right (or left) of its dot, centred on it (the dots under it hidden)
CELL_BACKGROUND = QColor(45, 45, 45, 80)  # As the search box (sidebar.FIELD_BACKGROUND)
CHOSEN_BACKGROUND = QColor(255, 255, 255, 70)  # The chosen cell of a line: lighter, over any hero
# The cursor (controller or mouse) on a cell: lighter still, no outline (as the buttons' hover)
CURSOR_BACKGROUND = QColor(255, 255, 255, 40)
CHOSEN_CURSOR_BACKGROUND = QColor(255, 255, 255, 110)


@dataclass(frozen=True)
class Cell:
    kind: str  # "order", "platform" or "source"
    value: str | None
    rect: QRectF
    line: int  # Its line (in the platforms' column, each one its own)


class FilterBar(QWidget):
    """The choices of some kinds ("order", "source"; "platform": PlatformBar), each kind in lines."""
    changed = pyqtSignal()
    VERTICAL = False
    ORDERS_LINE = True  # Its first line: the orders (SourceBar: none, the sources only)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.order: str | None = None
        self.platform: str | None = None
        self.source: str | None = None
        self._platforms: list[str] = []
        self._sources: list[str] = []
        self._icons: dict[str, QPixmap | None] = {}
        self._logos: dict[tuple[str, int, int], QImage | None] = {}
        self._cells: list[Cell] = []
        # The one cursor (index in _cells), the controller's and the mouse's: lighter while lit or
        # while the mouse is over a cell (it moves the cursor there)
        self._cursor: int | None = None
        self._lit = False
        self._hovered = False
        self._tip: QLabel | None = None  # A source's name (_update_tip)
        self._tip_span: tuple[Cell, float, float] | None = None  # (Its source, its left, its right): the dots under it hidden
        self.setMouseTracking(True)
        input_mode.changed.connect(self._on_input_mode)

    # --- contents ---

    def set_choices(self, platforms: list[str] = (), sources: list[str] = ()):
        """The platforms (in their order) and sources there are (a PlatformBar: platforms only)."""
        self._platforms, self._sources = list(platforms), list(sources)
        if self.platform not in self._platforms:
            self.platform = None
        self._layout()
        self._update_tip()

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
        """The controller's focus on it: its cursor on the first line (from above) or the last (from below),
        on its chosen cell (the order sorting the list, the source filtering it), else its first."""
        self._lit = lit
        if lit and self._cells:
            self._cursor = self._entry_cell(self._cells[-1].line if from_below else 0)
        self._update_tip()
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
        self._update_tip()
        self.update()
        return True

    def move_to_end(self, direction: int) -> bool:
        """The cursor to the first (-1) or the last (1) cell. False: it's there already."""
        if self._cursor is None or not self._cells:
            return False
        target = 0 if direction < 0 else len(self._cells) - 1
        if target == self._cursor:
            return False
        self._cursor = target
        self._update_tip()
        self.update()
        return True

    def cursor_height(self) -> float | None:
        """The middle of the cursor's cell, down from the top (None: no cursor)."""
        if self._cursor is None or self._cursor >= len(self._cells):
            return None
        return self._cells[self._cursor].rect.center().y()

    def cursor_to_height(self, y: float):
        """The cursor on the line nearest y (down from the top), on its first cell (Right from the platforms'
        column: the cell next to it, whichever is chosen)."""
        if not self._cells:
            return
        nearest = min(self._cells, key=lambda c: abs(c.rect.center().y() - y))
        self._cursor = next(i for i, c in enumerate(self._cells) if c.line == nearest.line)
        self._update_tip()
        self.update()

    def _entry_cell(self, line: int) -> int:
        """Where the cursor lands entering a line: its chosen cell, else its first."""
        cells = [i for i, c in enumerate(self._cells) if c.line == line]
        return next((i for i in cells if self._chosen(self._cells[i])), cells[0])

    def activate(self):
        if self._cursor is not None:
            cell = self._cells[self._cursor]
            self.choose(cell.kind, cell.value)

    # --- layout ---

    def _layout(self):
        self._tip_span = None  # (Its cells are new: placed again by the caller's _update_tip, if any)
        if self.VERTICAL:
            self._layout_column()
            return
        width = self.width()
        cells = []
        y = 0.0
        line = 0
        metrics = QFontMetricsF(self._order_font())  # Each as wide as its label and ORDER_PADDING each side
        x = 0.0
        if self.ORDERS_LINE:
            for label, key in ORDERS:
                order_width = metrics.horizontalAdvance(label) + 2 * ORDER_PADDING
                cells.append(Cell("order", key, QRectF(x, y, order_width, ORDER_HEIGHT), line))
                x += order_width + SPACING
            y += ORDER_HEIGHT
            line += 1
        if self._sources and cells:
            y += LINE_SPACING
        # The sources on one line, their squares smaller if need be (down to SOURCE_CELL_MIN), else on more
        count = max(1, len(self._sources))
        side = max(SOURCE_CELL_MIN, min(SOURCE_CELL, (width + SPACING) / count - SPACING))
        per_line = max(1, int((width + SPACING) // (side + SPACING)))
        for i, source in enumerate(self._sources):
            if i and i % per_line == 0:
                y += side + SPACING
                line += 1
            x = (i % per_line) * (side + SPACING)
            cells.append(Cell("source", source, QRectF(x, y, side, side), line))
        if self._sources:
            y += side
        self._cells = cells
        if self._cursor is not None and self._cursor >= len(cells):
            self._cursor = None
        height = round(y)
        if self.minimumHeight() != height:
            self.setFixedHeight(height)
        self.update()

    def _layout_column(self):
        """The platforms one under the other, from the top, each as big as the height lets it
        (PLATFORM_CELL at most), centred across the width."""
        n = len(self._platforms)
        cell = min(PLATFORM_CELL, (self.height() - SPACING * (n - 1)) / n if n else PLATFORM_CELL)
        self._cells = [Cell("platform", platform, QRectF(0, i * (cell + SPACING), self.width(), cell), i)
                       for i, platform in enumerate(self._platforms)]
        if self._cursor is not None and self._cursor >= len(self._cells):
            self._cursor = None
        self.update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.oldSize() != event.size():
            self._layout()
            self._update_tip()

    # --- painting ---

    def _order_font(self) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(ORDER_FONT_PX)
        return font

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
            font = self._order_font()
            for i, cell in enumerate(self._cells):
                if self._covered(cell):
                    continue  # Under a source's name: hidden
                chosen = self._chosen(cell)
                p.setOpacity(1.0)
                p.setPen(Qt.PenStyle.NoPen)
                # The cursor of the input used last: the controller's (lit) or the mouse's (hovered)
                cursor = (self._lit if focus_shown() else self._hovered) and i == self._cursor
                if cursor:
                    p.setBrush(CHOSEN_CURSOR_BACKGROUND if chosen else CURSOR_BACKGROUND)
                else:
                    p.setBrush(CHOSEN_BACKGROUND if chosen else CELL_BACKGROUND)
                if cell.kind != "source" or chosen or cursor:
                    p.drawRoundedRect(cell.rect, 4, 4)
                if cell.kind == "order":
                    p.setFont(font)
                    p.setPen(QColor(TEXT if chosen else TEXT_SECONDARY))
                    label = next(label for label, key in ORDERS if key == cell.value)
                    p.drawText(cell.rect, Qt.AlignmentFlag.AlignCenter, label)
                    continue
                p.setOpacity(1.0)  # (The others aren't dimmed: only the chosen one's background shows it)
                if cell.kind == "platform":
                    self._paint_platform(p, cell)
                else:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QColor(get_source_color(cell.value)))
                    p.drawEllipse(cell.rect.center(), SOURCE_DOT / 2, SOURCE_DOT / 2)

    def _logo(self, platform: str, width: int, height: int) -> QImage | None:
        """Its logo drawn width x height (screen pixels), fitted and centred, black turned white; None: none."""
        key = (platform, width, height)
        if key not in self._logos:
            self._logos[key] = _render_logo(PLATFORM_LOGOS / f"{platform}.svg", width, height)
        return self._logos[key]

    def _paint_platform(self, p: QPainter, cell: Cell):
        pad = cell.rect.height() * PLATFORM_PADDING
        device = p.deviceTransform()
        logo_rect = cell.rect.adjusted(pad * 2, pad, -pad * 2, -pad)
        size = device.mapRect(logo_rect)
        logo = self._logo(cell.value, round(size.width()), round(size.height()))
        if logo is not None:
            p.drawImage(logo_rect, logo)
            return
        side = cell.rect.height()  # No logo: its icon, in a square in the middle
        square = QRectF(cell.rect.center().x() - side / 2, cell.rect.top(), side, side)
        cell = Cell(cell.kind, cell.value, square, cell.line)
        inner = cell.rect.adjusted(pad, pad, -pad, -pad)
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
        if number:  # Its number, bottom right, on a dark pill as wide as it needs
            r = cell.rect.width() * 0.16
            font = QFont(self.font())
            font.setPixelSize(max(6, round(r * 1.6)))
            font.setBold(True)
            width = max(2 * r, QFontMetricsF(font).horizontalAdvance(number) + r)
            badge = QRectF(cell.rect.right() - width, cell.rect.bottom() - 2 * r, width, 2 * r)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(20, 20, 20, 220))
            p.drawRoundedRect(badge, r, r)
            p.setFont(font)
            p.setPen(QColor("white"))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, number)

    # --- mouse ---

    def _cell_at(self, pos) -> Cell | None:
        return next((c for c in self._cells if c.rect.contains(QPointF(pos))), None)

    def mouseMoveEvent(self, event):
        cell = self._cell_at(event.position())
        cursor = self._cells.index(cell) if cell is not None else self._cursor
        if cursor != self._cursor or self._hovered != (cell is not None):
            self._cursor, self._hovered = cursor, cell is not None
            self.update()
            self._update_tip()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self._hovered:
            self._hovered = False
            self.update()
            self._update_tip()

    def hideEvent(self, event):
        super().hideEvent(event)
        if self._tip is not None:
            self._tip.hide()
        self._tip_span = None

    def mousePressEvent(self, event):
        cell = self._cell_at(event.position())
        if cell is not None and event.button() == Qt.MouseButton.LeftButton:
            self._cursor = self._cells.index(cell)  # One cursor: the controller's goes where the mouse chose
            self.choose(cell.kind, cell.value)
            self._update_tip()

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            return True  # No tooltip of Qt's: a source's name is _tip
        return super().event(event)

    def _on_input_mode(self):
        """The last input used changed: its cursor shown (the controller's or the mouse's)."""
        self.update()
        self._update_tip()

    def tip_cell(self) -> Cell | None:
        """The source whose name shows: under the cursor of the input used last (the controller's while
        lit, the mouse's while it's over a cell)."""
        on = self._lit if focus_shown() else self._hovered
        cell = self._cells[self._cursor] if on and self._cursor is not None and self._cursor < len(self._cells) else None
        return cell if cell is not None and cell.kind == "source" and self.isVisible() else None

    def _update_tip(self):
        """The name of tip_cell()'s source, right of its dot, over the dots after it: a label of this
        window's (the interface is drawn scaled, the label with it; a tooltip of Qt's would not be)."""
        cell = self.tip_cell()
        if cell is None:
            if self._tip is not None:
                self._tip.hide()
            if self._tip_span is not None:
                self._tip_span = None
                self.update()
            return
        window = self.window()
        if self._tip is None or self._tip.parent() is not window:
            self._tip = QLabel(window)
            self._tip.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            # No background: the dots it covers are hidden instead (_covered)
            self._tip.setStyleSheet(f"QLabel {{ background: transparent; color: {TEXT}; border: none; padding: 0; }}")
        self._tip.setText(get_shown_source_name(cell.value))
        self._tip.adjustSize()
        center = cell.rect.center()
        if self._tip_on_left(cell):
            x = center.x() - SOURCE_DOT / 2 - TIP_GAP - self._tip.width()
        else:
            x = center.x() + SOURCE_DOT / 2 + TIP_GAP
        at = QPointF(x, center.y() - self._tip.height() / 2)
        self._tip.move(self.mapTo(window, at.toPoint()))
        self._tip.raise_()
        self._tip.show()
        span = (cell, at.x(), at.x() + self._tip.width())
        if span != self._tip_span:
            self._tip_span = span
            self.update()

    def _tip_on_left(self, cell: Cell) -> bool:
        """A source's name goes left of its dot past the middle of the line (16 sources: after the 9th,
        μ rating | SteamDB), over the dots before it, so it stays on the line."""
        sources = [c for c in self._cells if c.kind == "source"]
        return sources.index(cell) > len(sources) // 2

    def _covered(self, cell: Cell) -> bool:
        """A source under the name shown (those after the one named, or before it: _tip_on_left)."""
        if self._tip_span is None or cell.kind != "source":
            return False
        named, left, right = self._tip_span
        return cell is not named and cell.rect.right() > left and cell.rect.left() < right


DARK = 60  # A logo's pixel darker than this (grey level) is drawn white: black on the dark background


def _render_logo(path: Path, width: int, height: int) -> QImage | None:
    """An SVG logo fitted into width x height, its dark parts white (their colours kept)."""
    if width < 2 or height < 2 or not path.is_file():
        return None
    renderer = QSvgRenderer(str(path))
    if not renderer.isValid():
        return None
    box = renderer.viewBoxF().size() if not renderer.viewBoxF().isEmpty() else renderer.defaultSize().toSizeF()
    if box.width() <= 0 or box.height() <= 0:
        return None
    scale = min(width / box.width(), height / box.height())
    target = QRectF(0, 0, box.width() * scale, box.height() * scale)
    target.moveCenter(QPointF(width / 2, height / 2))
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    with QPainter(image) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(p, target)
    # Where it is dark (grey level of the colour itself, not of its transparency): white, at its opacity
    straight = image.convertToFormat(QImage.Format.Format_ARGB32)
    opaque = QImage(straight)
    with QPainter(opaque) as p:
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOver)
        p.fillRect(opaque.rect(), QColor("white"))  # (Transparent: white, so not "dark")
    grey = opaque.convertToFormat(QImage.Format.Format_Grayscale8)
    table = bytes(255 if v < DARK else 0 for v in range(256))
    data = grey.constBits().asstring(grey.sizeInBytes()).translate(table)
    mask = QImage(data, grey.width(), grey.height(), grey.bytesPerLine(), QImage.Format.Format_Alpha8).copy()
    white = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    white.fill(QColor("white"))
    with QPainter(white) as p:
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        p.drawImage(0, 0, mask)
        p.drawImage(0, 0, image)  # (Its opacity)
    with QPainter(image) as p:
        p.drawImage(0, 0, white)
    return image


class SourceBar(FilterBar):
    """The sources' line, above the search box."""
    ORDERS_LINE = False


CURRENT_BAR_WIDTH = 1  # The shown game's platform: a bar this thick on each of its cell's four edges
CURRENT_BAR_INSET = 0  # From the cell's edges (the logo is 2 PLATFORM_PADDING of its height in)
CURRENT_BAR_LENGTH = 0.7  # Of the logo's height (left and right) or width (top and bottom), centred


class PlatformBar(FilterBar):
    """The platforms' column, down the window's left edge (its width: PLATFORM_COLUMN). The platform of
    the game on the detail page has a bar on each side of its logo, above and under it (set_current)."""
    VERTICAL = True

    def __init__(self, parent=None):
        super().__init__(parent)
        self._current: set[str] = set()

    def set_current(self, platforms: set[str]):
        """The platforms of the game shown on the detail page (a game may have several: its copies')."""
        if platforms != self._current:
            self._current = set(platforms)
            self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self._current:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(TEXT))
            for cell in self._cells:
                if cell.value in self._current:
                    pad = cell.rect.height() * PLATFORM_PADDING
                    height = (cell.rect.height() - 2 * pad) * CURRENT_BAR_LENGTH
                    width = (cell.rect.width() - 4 * pad) * CURRENT_BAR_LENGTH
                    center = cell.rect.center()
                    inset = CURRENT_BAR_INSET
                    # (Square ends)
                    for x in (cell.rect.left() + inset, cell.rect.right() - inset - CURRENT_BAR_WIDTH):
                        p.drawRect(QRectF(x, center.y() - height / 2, CURRENT_BAR_WIDTH, height))
                    # On whole pixels: a cell's top may be between two, which would blur them
                    for y in (round(cell.rect.top() + inset), round(cell.rect.bottom() - inset) - CURRENT_BAR_WIDTH):
                        p.drawRect(QRectF(center.x() - width / 2, y, width, CURRENT_BAR_WIDTH))

    def set_lit(self, lit: bool, from_below: bool = False):
        """The controller's focus on it: its cursor on the chosen platform, else the first."""
        self._lit = lit
        if lit and self._cells:
            self._cursor = next((i for i, c in enumerate(self._cells) if c.value == self.platform), 0)
        self.update()


PLATFORM_COLUMN = 90  # The platforms' column's width (their logos are wide)
