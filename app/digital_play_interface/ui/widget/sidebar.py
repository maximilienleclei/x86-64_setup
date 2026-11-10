"""Sidebar with search, source filter, and game list."""

import math

from PyQt6.QtCore import Qt, pyqtSignal, QSize, QRect, QRectF, QTimer, QElapsedTimer
from PyQt6.QtGui import QPixmap, QIcon, QPainter, QColor, QBrush, QLinearGradient
from PyQt6.QtWidgets import (
    QFrame, QVBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
    QStyledItemDelegate, QStyleOptionViewItem, QStyle, QComboBox,
    QHBoxLayout, QScrollBar, QWidget,
)

from library import Game
from ..theme import (
    SOURCES, get_source_color, get_source_name,
    TEXT, TEXT_SECONDARY, TEXT_CONFIGURED, TEXT_INCOMPATIBLE,
    ACCENT, BACKGROUND_HOVER,
    BACKGROUND_SELECTED, BACKGROUND_SELECTED_UNFOCUSED,
    SIDEBAR_ICON_SIZE, STORAGE_COLORS, set_style,
)

ICON_SIZE = SIDEBAR_ICON_SIZE
DOT_SIZE = 3
DOT_SPACING = 1
DOT_MARGIN = 4
DOTS_PER_ROW = 4
SCROLL_DEBOUNCE_MS = 150
DATE_WIDTH_SAMPLE = "0000-00-00"  # Date column width (YYYY-MM-DD)
DATE_GAP = 4  # Between the date and the icon (same as squares -> name)
DOTS_DATE_GAP = 6  # Between the rank dots and the date
HIGHLIGHT_FADE_START = 0.25  # Row highlights fade out linearly from this fraction of the row...
HIGHLIGHT_FADE_END = 0.75  # ...to nothing at this one (transparent beyond)
NAME_GAP = 4  # Between the storage squares and the name
STORAGE_SQUARE = 3  # Install storage squares, stacked in a column right of the icon...
STORAGE_SPACING = 1  # ...one fixed slot per storage (7 squares: about the icon's height)
STORAGE_GAP = 3  # Between the icon and the squares
NAME_END_PADDING = 8  # After the longest name
NAME_MAX_WIDTH = 260  # Name column width cap; longer names are elided, and scroll when selected
MARQUEE_SPEED = 40  # px/s
MARQUEE_START_PAUSE_MS = 300  # Still once selected, then loops without stopping
MARQUEE_GAP = 40  # px between the end of the name and its next copy
MARQUEE_DEFAULT_HZ = 60.0  # If the screen's refresh rate is unknown
LIST_LEFT_MARGIN = 3  # Window edge -> list scrollbar (its handle has a 2px margin of its own)
FIELD_WIDTH_SHARE = 0.575  # Search box and filter width, fraction of their row (half, +15%)
FIELD_INDENT = 5  # Search box and filter: extra indent, so they keep their 8px from the edge
SCROLLBAR_HANDLE = "#6a6a6a"
SCROLLBAR_HANDLE_HOVER = "#8a8a8a"
FIELD_BACKGROUND = "rgba(45, 45, 45, 80)"  # Search box and filter (theme: opaque #2d2d2d)
FIELD_BACKGROUND_LIT = "rgba(56, 56, 56, 140)"  # Controller-highlighted (theme: opaque #383838)
FIELD_BORDER = "transparent"  # No visible border (kept transparent, so sizes don't change)

# Search box / filter while they have the controller's focus
_SEARCH_LIT_STYLE = f"QLineEdit {{ background-color: {FIELD_BACKGROUND_LIT}; border: 1px solid {ACCENT}; }}"
_FILTER_LIT_STYLE = f"""
                QComboBox {{
                    combobox-popup: 0;
                    background-color: {FIELD_BACKGROUND_LIT};
                    color: {TEXT};
                    border: 1px solid {ACCENT};
                    padding: 8px;
                    border-radius: 4px;
                }}
                QComboBox::drop-down {{ border: none; width: 24px; }}
                QComboBox::down-arrow {{ margin-right: 8px; }}
            """

CONFIGURED_ROLE = Qt.ItemDataRole.UserRole + 1
INSTALLED_ROLE = Qt.ItemDataRole.UserRole + 2
INCOMPATIBLE_ROLE = Qt.ItemDataRole.UserRole + 3
STORAGES_ROLE = Qt.ItemDataRole.UserRole + 4  # Storage labels the game is installed on

# Filter key constants
FILTER_TOP_5 = "__top_5__"
FILTER_TOP_5_10 = "__top_5_10__"
FILTER_TOP_10_25 = "__top_10_25__"
FILTER_TOP_25_50 = "__top_25_50__"
FILTER_ALPHABETICAL = "__alphabetical__"
FILTER_DATE = "__date__"
FILTER_SEPARATOR_PREFIX = "__separator"  # Item data of the filter's separator rows (not selectable)

# Maps rank filter keys to (min_rank, max_rank) ranges
_RANK_FILTERS = {
    FILTER_TOP_5: (1, 5),
    FILTER_TOP_5_10: (6, 10),
    FILTER_TOP_10_25: (11, 25),
    FILTER_TOP_25_50: (26, 50),
}


class DropDownComboBox(QComboBox):
    """ComboBox whose popup drops down below it.

    `combobox-popup: 0` (in the stylesheet) makes Qt place the list below the box
    itself. Fusion's default centres the list on the current item, which on Wayland
    (window position unknown to Qt) got clamped/cropped when not fullscreen. Moving
    the popup after showing it doesn't work on Wayland either.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMaxVisibleItems(40)


class GameItemDelegate(QStyledItemDelegate):
    """Draws a game row: source color dots, release date, icon, name."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source_order = list(SOURCES.keys())
        self._num_rows = (len(self._source_order) + DOTS_PER_ROW - 1) // DOTS_PER_ROW
        # Made once: paint() runs for every row on screen, on every repaint
        self._source_brushes = {s: QBrush(QColor(get_source_color(s))) for s in self._source_order}
        self._storage_colors = [(label, QColor(color)) for label, color in STORAGE_COLORS.items()]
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
        elif option.state & QStyle.StateFlag.State_MouseOver:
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

        # Text color (date and name), by install/config state
        is_incompatible = index.data(INCOMPATIBLE_ROLE)
        is_installed = index.data(INSTALLED_ROLE)
        is_configured = index.data(CONFIGURED_ROLE)
        if is_incompatible:
            text_color = TEXT_INCOMPATIBLE
        elif is_installed:
            text_color = TEXT
        elif is_configured:
            text_color = TEXT_CONFIGURED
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

        # Install storage squares: one fixed slot per storage, top to bottom
        storages = index.data(STORAGES_ROLE) or ()
        squares_x = icon_x + ICON_SIZE + STORAGE_GAP
        cell = STORAGE_SQUARE + STORAGE_SPACING
        squares_top = y_center - (len(self._storage_colors) * cell - STORAGE_SPACING) // 2
        for i, (label, color) in enumerate(self._storage_colors):
            if label in storages:
                painter.fillRect(squares_x, squares_top + i * cell, STORAGE_SQUARE, STORAGE_SQUARE, color)

        # Draw text
        text = index.data(Qt.ItemDataRole.DisplayRole)
        text_x = squares_x + STORAGE_SQUARE + NAME_GAP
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

    @staticmethod
    def name_offset(metrics) -> int:
        """x of the game name in a row (dots, date and icon come before it)."""
        dots_width = DOTS_PER_ROW * (DOT_SIZE + DOT_SPACING) + DOT_MARGIN
        date_width = metrics.horizontalAdvance(DATE_WIDTH_SAMPLE)
        return (dots_width + DOTS_DATE_GAP + date_width + DATE_GAP + ICON_SIZE
                + STORAGE_GAP + STORAGE_SQUARE + NAME_GAP)

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        return QSize(option.rect.width(), ICON_SIZE + 8)


class Sidebar(QFrame):
    """Left sidebar with search, source filter, and game list."""

    game_selected = pyqtSignal(Game)
    visible_games_changed = pyqtSignal(list)

    # Fixed filter indices (before the sources)
    _FIXED_FILTERS = [
        ("Most Sources", None),
        ("Top 5", FILTER_TOP_5),
        ("Top 5-10", FILTER_TOP_5_10),
        ("Top 10-25", FILTER_TOP_10_25),
        ("Top 25-50", FILTER_TOP_25_50),
        ("A-Z", FILTER_ALPHABETICAL),
        ("Release Date", FILTER_DATE),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.games: list[Game] = []
        self._game_items: dict[int, QListWidgetItem] = {}
        self._game_icons: dict[int, QIcon] = {}
        self._configured_games: set[str] = set()
        self._installed_games: set[str] = set()
        self._game_storages: dict[str, list[str]] = {}  # normalized_title -> storage labels
        self._incompatible_games: set[str] = set()
        self._current_source_filter: str | None = None
        # Icons of the rows on screen are asked for once scrolling has stopped this long
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(SCROLL_DEBOUNCE_MS)
        self._scroll_timer.timeout.connect(self._emit_visible_games)

        self.setFixedWidth(250)  # Until set_games fits it to the longest name

        # Transparent so the window-wide hero shows through (dimmed by the backdrop)
        self.setObjectName("sidebar")
        self.setStyleSheet(
            "#sidebar, #sidebar QListWidget, #sidebar QListWidget > QWidget, "
            "#sidebar QScrollBar:vertical { background: transparent; }"
            # Lighter handle than the theme's, so it reads over the hero
            f"#sidebar QScrollBar::handle:vertical {{ background-color: {SCROLLBAR_HANDLE}; }}"
            f"#sidebar QScrollBar::handle:vertical:hover {{ background-color: {SCROLLBAR_HANDLE_HOVER}; }}"
            # Search box and filter: see-through, so the hero shows through them too
            f"#sidebar QLineEdit, #sidebar QComboBox {{ background-color: {FIELD_BACKGROUND}; border-color: {FIELD_BORDER}; }}"
            f"#sidebar QLineEdit:focus {{ border-color: {ACCENT}; }}"
        )

        layout = QVBoxLayout(self)
        # The list (with its scrollbar) hugs the window's left edge more closely
        # than the search box and filter, which are indented by FIELD_INDENT
        layout.setContentsMargins(LIST_LEFT_MARGIN, 8, 8, 0)
        layout.setSpacing(8)

        # Search
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search games...")
        self.search_box.textChanged.connect(self._rebuild_list)
        layout.addLayout(self._indented(self.search_box))

        # Source filter
        self.source_filter = DropDownComboBox()
        self._populate_filter_dropdown()
        self.source_filter.currentIndexChanged.connect(self._on_filter_changed)
        layout.addLayout(self._indented(self.source_filter))

        # Game list
        self.game_list = QListWidget()
        self.game_list.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        self.game_list.setItemDelegate(GameItemDelegate(self.game_list))
        self.game_list.setUniformItemSizes(True)  # Rows are all as tall: Qt measures one, not all 1200
        self.game_list.setMouseTracking(True)
        self.game_list.viewport().setAutoFillBackground(False)
        self.game_list.itemClicked.connect(self._on_item_clicked)
        self.game_list.verticalScrollBar().valueChanged.connect(self._on_scroll)
        self.game_list.currentItemChanged.connect(self._start_marquee)

        # Selected row's name scrolls if it's too long for the name column
        self._marquee_timer = QTimer(self)
        self._marquee_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._marquee_timer.timeout.connect(self._step_marquee)
        self._marquee_clock = QElapsedTimer()
        self._marquee_period = 0  # px scrolled per loop (name + gap)

        # Scrollbar on the left: the list's own (right-hand) one is hidden and this
        # one mirrors it
        self.game_list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_scrollbar = QScrollBar(Qt.Orientation.Vertical)
        inner = self.game_list.verticalScrollBar()
        inner.rangeChanged.connect(self._sync_scrollbar_range)
        inner.valueChanged.connect(self.list_scrollbar.setValue)
        self.list_scrollbar.valueChanged.connect(inner.setValue)
        self._sync_scrollbar_range(inner.minimum(), inner.maximum())

        list_row = QHBoxLayout()
        list_row.setContentsMargins(0, 0, 0, 0)
        list_row.setSpacing(0)
        list_row.addWidget(self.list_scrollbar)
        list_row.addWidget(self.game_list, 1)
        layout.addLayout(list_row)

    @staticmethod
    def _indented(widget: QWidget) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(FIELD_INDENT, 0, 0, 0)
        row.setSpacing(0)
        # FIELD_WIDTH_SHARE of the sidebar's width: the rest of the top is room
        # for the game's logo (it may reach into the sidebar, see
        # hero.LOGO_SIDEBAR_REACH)
        share = round(FIELD_WIDTH_SHARE * 100)
        row.addWidget(widget, share)
        row.addStretch(100 - share)
        return row

    def _sync_scrollbar_range(self, minimum: int, maximum: int):
        inner = self.game_list.verticalScrollBar()
        bar = self.list_scrollbar
        bar.setRange(minimum, maximum)
        bar.setPageStep(inner.pageStep())
        bar.setSingleStep(inner.singleStep())
        bar.setValue(inner.value())
        # Like ScrollBarAsNeeded, but keep its space so the width stays fixed
        size_policy = bar.sizePolicy()
        size_policy.setRetainSizeWhenHidden(True)
        bar.setSizePolicy(size_policy)
        bar.setVisible(maximum > minimum)

    def _populate_filter_dropdown(self):
        """Populate the filter dropdown with fixed filters and sources."""
        self.source_filter.clear()

        # Fixed filters
        for label, value in self._FIXED_FILTERS:
            self.source_filter.addItem(label, value)

        # Separator-like item (disabled)
        self.source_filter.addItem("── Sources ──", f"{FILTER_SEPARATOR_PREFIX}_sources__")
        idx = self.source_filter.count() - 1
        self.source_filter.model().item(idx).setEnabled(False)

        # Source filters
        for source_id in SOURCES.keys():
            self.source_filter.addItem(get_source_name(source_id), source_id)

    def set_games(self, games: list[Game]):
        """Set the game list and populate the sidebar."""
        self.games = games
        self._game_icons.clear()
        self._populate_filter_dropdown()

        self._rebuild_list()
        self._update_filter_counts()
        self._fit_width()

    def _fit_width(self):
        """Fixed width: just wide enough for the longest game name (scrollbar included),
        names capped at NAME_MAX_WIDTH (longer ones scroll when selected)."""
        metrics = self.game_list.fontMetrics()
        longest = max((metrics.horizontalAdvance(g.name) for g in self.games), default=0)
        longest = min(longest, NAME_MAX_WIDTH)
        margins = self.layout().contentsMargins()
        width = (
            margins.left() + margins.right()
            + 2 * self.game_list.frameWidth()
            + self.list_scrollbar.sizeHint().width()
            + GameItemDelegate.name_offset(metrics) + longest + NAME_END_PADDING
        )
        self.setFixedWidth(width)

    def _update_filter_counts(self):
        """Update game counts in dropdown labels."""
        for i in range(self.source_filter.count()):
            data = self.source_filter.itemData(i)
            if self._is_separator(i):
                continue

            # Count games for this filter
            count = self._count_games_for_filter(data)
            base_label = self._get_base_label(i, data)
            self.source_filter.setItemText(i, f"{base_label} ({count})")

    def _get_base_label(self, index: int, data) -> str:
        """Get the base label for a filter option (without count)."""
        if index < len(self._FIXED_FILTERS):
            return self._FIXED_FILTERS[index][0]
        elif data in SOURCES:
            return get_source_name(data)
        return self.source_filter.itemText(index).split(" (")[0]

    def _filter_games(self, filter_data: str | None) -> list[Game]:
        """Return games matching a filter (unsorted)."""
        if filter_data in (None, FILTER_ALPHABETICAL, FILTER_DATE):
            return list(self.games)
        if filter_data in _RANK_FILTERS:
            lo, hi = _RANK_FILTERS[filter_data]
            return [g for g in self.games if lo <= g.best_rank <= hi]
        if filter_data in SOURCES:
            return [g for g in self.games if filter_data in g.source_ids]
        return []

    def _count_games_for_filter(self, filter_data: str | None) -> int:
        """Count how many games match a filter."""
        return len(self._filter_games(filter_data))

    def set_configured_games(self, configured: set[str]):
        self._configured_games = configured
        self._refresh_item_roles()

    def set_installed_games(self, installed: dict[str, list[str]]):
        """Installed games -> the storages they're on."""
        self._installed_games = set(installed)
        self._game_storages = dict(installed)
        self._refresh_item_roles()

    def set_incompatible_games(self, incompatible: set[str]):
        self._incompatible_games = incompatible
        self._refresh_item_roles()

    def set_game_configured(self, normalized_title: str, configured: bool):
        if configured:
            self._configured_games.add(normalized_title)
        else:
            self._configured_games.discard(normalized_title)
        self._refresh_item_roles()

    def set_game_installed(self, normalized_title: str, storages: list[str] | None):
        """storages: where it's installed, None if it isn't."""
        if storages is not None:
            self._installed_games.add(normalized_title)
            self._game_storages[normalized_title] = storages
        else:
            self._installed_games.discard(normalized_title)
            self._game_storages.pop(normalized_title, None)
        self._refresh_item_roles()

    def _set_item_roles(self, item: QListWidgetItem, game: Game):
        """What the row's colour and storage squares are drawn from (GameItemDelegate)."""
        title = game.normalized_title
        item.setData(CONFIGURED_ROLE, title in self._configured_games)
        item.setData(INSTALLED_ROLE, title in self._installed_games)
        item.setData(STORAGES_ROLE, self._game_storages.get(title))
        item.setData(INCOMPATIBLE_ROLE, title in self._incompatible_games)

    def _refresh_item_roles(self):
        for item in self._game_items.values():
            game = item.data(Qt.ItemDataRole.UserRole)
            if game:
                self._set_item_roles(item, game)
        self.game_list.viewport().update()

    def set_sidebar_focused(self, focused: bool):
        delegate = self.game_list.itemDelegate()
        if isinstance(delegate, GameItemDelegate):
            delegate.set_sidebar_focused(focused)
            self.game_list.viewport().update()

    def set_game_icon(self, game_id: int, pixmap: QPixmap):
        dpr = self.game_list.viewport().devicePixelRatioF()
        physical_size = math.ceil(ICON_SIZE * dpr)
        scaled = pixmap.scaled(
            physical_size, physical_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        scaled.setDevicePixelRatio(dpr)
        icon = QIcon(scaled)
        self._game_icons[game_id] = icon
        if game_id in self._game_items:
            self._game_items[game_id].setIcon(icon)

    def reveal_game(self, game: Game):
        """Select a game, clearing the search/filter first if they hide it."""
        if game.id not in self._game_items:
            self.search_box.blockSignals(True)
            self.search_box.clear()
            self.search_box.blockSignals(False)
            if self.source_filter.currentIndex() != 0:
                self.source_filter.setCurrentIndex(0)  # Rebuilds via _on_filter_changed
            if game.id not in self._game_items:
                self._current_source_filter = self.source_filter.currentData()
                self._rebuild_list()
        self.select_game(game)

    def select_game(self, game: Game | None):
        if game and game.id in self._game_items:
            item = self._game_items[game.id]
            self.game_list.setCurrentItem(item)
            self.game_list.scrollToItem(item)
        else:
            self.game_list.clearSelection()

    def _rebuild_list(self):
        """Rebuild the game list applying current search and filter."""
        self._game_items.clear()
        self.game_list.clear()

        query = self.search_box.text().lower().strip()
        source_filter = self._current_source_filter

        # Filter and sort
        if source_filter == FILTER_ALPHABETICAL:
            games = sorted(self.games, key=lambda g: g.name.lower())
        elif source_filter == FILTER_DATE:
            # Oldest first (games.tsv order); undated games last
            games = sorted(self.games, key=lambda g: (not g.release_date, g.release_date, g.name.lower()))
        elif source_filter in _RANK_FILTERS:
            games = sorted(self._filter_games(source_filter), key=lambda g: g.best_rank)
        elif source_filter:
            # Filter by source, excluding fallen-off games (curr_rank == -1)
            filtered = [(g, g.get_ranking(source_filter)) for g in self.games]
            filtered = [(g, r) for g, r in filtered if r and r.curr_rank != -1]
            filtered.sort(key=lambda x: x[1].rank)
            games = [g for g, _ in filtered]
        else:
            games = sorted(self.games, key=lambda g: (-g.source_count, g.name.lower()))

        for game in games:
            if query and query not in game.normalized_title and query not in game.name.lower():
                continue

            item = QListWidgetItem(game.name)
            item.setData(Qt.ItemDataRole.UserRole, game)
            self._set_item_roles(item, game)
            if game.id in self._game_icons:
                item.setIcon(self._game_icons[game.id])
            self._game_items[game.id] = item
            self.game_list.addItem(item)

        QTimer.singleShot(100, self._emit_visible_games)

    # --- Marquee (selected long name scrolls) ---

    def _delegate(self) -> GameItemDelegate:
        return self.game_list.itemDelegate()

    def _start_marquee(self, item: QListWidgetItem | None, _previous=None):
        delegate = self._delegate()
        delegate.marquee_offset = 0.0
        delegate.marquee_game_id = None
        self._marquee_timer.stop()
        game = item.data(Qt.ItemDataRole.UserRole) if item else None
        if game:
            metrics = self.game_list.fontMetrics()
            # Same name column width as GameItemDelegate.paint (rect.right() - text_x)
            column = self.game_list.viewport().width() - 1 - GameItemDelegate.name_offset(metrics)
            name_width = metrics.horizontalAdvance(game.name)
            self._marquee_period = name_width + MARQUEE_GAP
            if name_width > column:
                delegate.marquee_game_id = game.id
                # One step per screen refresh (like frame_pacer)
                screen = self.screen()
                hz = screen.refreshRate() if screen else 0
                self._marquee_timer.setInterval(max(1, int(1000 / (hz if hz >= 1 else MARQUEE_DEFAULT_HZ))))
                self._marquee_clock.start()
                self._marquee_timer.start()
        self.game_list.viewport().update()

    def _step_marquee(self):
        """Short pause, then scroll left forever (the name's copy follows it in).
        Position comes from the elapsed time, so a late tick doesn't slow it down."""
        t = max(self._marquee_clock.nsecsElapsed() / 1e6 - MARQUEE_START_PAUSE_MS, 0)
        offset = (t * MARQUEE_SPEED / 1000) % self._marquee_period
        delegate = self._delegate()
        if offset != delegate.marquee_offset:
            delegate.marquee_offset = offset
            item = self.game_list.currentItem()
            if item:
                self.game_list.viewport().update(self.game_list.visualItemRect(item))

    # --- filter ---

    def _is_separator(self, index: int) -> bool:
        data = self.source_filter.itemData(index)
        return isinstance(data, str) and data.startswith(FILTER_SEPARATOR_PREFIX)

    def filter_index_after(self, index: int, delta: int) -> int | None:
        """The filter delta (+1 / -1) steps from index, skipping separators.
        None: there's none that way."""
        index += delta
        while 0 <= index < self.source_filter.count() and self._is_separator(index):
            index += delta
        return index if 0 <= index < self.source_filter.count() else None

    def cycle_filter(self, delta: int):
        """Switch to the next (+1) / previous (-1) filter, if there's one."""
        index = self.filter_index_after(self.source_filter.currentIndex(), delta)
        if index is not None:
            self.source_filter.setCurrentIndex(index)

    def _on_filter_changed(self, index: int):
        if self._is_separator(index):
            return
        data = self.source_filter.currentData()
        self._current_source_filter = data
        self._rebuild_list()

    def _on_item_clicked(self, item: QListWidgetItem):
        game = item.data(Qt.ItemDataRole.UserRole)
        if game:
            self.game_selected.emit(game)

    def _on_scroll(self):
        """Scrolled: (re)start the wait before loading the icons now on screen."""
        self._scroll_timer.start()

    def reload_visible_icons(self):
        """Re-request icons for visible rows (e.g. after a screen/scale change)."""
        self._emit_visible_games()

    def _emit_visible_games(self):
        """Emit the games on screen (visible_games_changed), for icon loading."""
        games = self.game_list
        if not games.count():
            return
        viewport = games.viewport().rect()
        # Rows have one height: from the row at the top edge to the one at the bottom edge
        first = games.indexAt(viewport.topLeft())
        last = games.indexAt(viewport.bottomLeft())
        first_row = first.row() if first.isValid() else 0
        last_row = last.row() if last.isValid() else games.count() - 1
        visible = [games.item(row).data(Qt.ItemDataRole.UserRole) for row in range(first_row, last_row + 1)]
        visible = [game for game in visible if game]
        if visible:
            self.visible_games_changed.emit(visible)

    # --- controller highlight ---

    def set_search_highlighted(self, highlighted: bool):
        """Controller/keyboard focus on the search box (A/Enter to type)."""
        set_style(self.search_box, _SEARCH_LIT_STYLE if highlighted else "")

    def set_filter_highlighted(self, highlighted: bool):
        set_style(self.source_filter, _FILTER_LIT_STYLE if highlighted else "")
