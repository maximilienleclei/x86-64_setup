"""Sidebar with search, the filter (filter_bar.FilterBar: the order), the platforms (filter_bar.PlatformBar) and the game list.

Each row of the list is painted by game_row.GameItemDelegate, from the row's
item: its game (UserRole), icon, and the *_ROLE data set in _set_item_roles.
"""

import math

from PyQt6.QtCore import Qt, pyqtSignal, QSize, QTimer, QElapsedTimer
from PyQt6.QtGui import QPixmap, QIcon
from PyQt6.QtWidgets import (
    QFrame, QVBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
    QHBoxLayout, QWidget,
)

from library import Game
from play import proton_sync
from play.config import get_install_locations
from play.scan import game_platforms, platform_dates
from play.storage import this_host
from ..input.input_mode import focus_shown, mode as input_mode
from ..theme import HOME_LABELS, home_slot, set_style
from .block_scrollbar import BlockScrollBar
from .filter_bar import (
    FilterBar, PlatformBar, FILTER_ALPHABETICAL, FILTER_CLOUD, FILTER_DATE, FILTER_SIZE, FILTER_UPDATING, PLATFORM_COLUMN,
)
from .game_row import (
    GameItemDelegate, ICON_SIZE, MARQUEE_GAP,
    INSTALLED_ROLE, INCOMPATIBLE_ROLE, STORAGES_ROLE, ELSEWHERE_ROLE, ELSEWHERE_CABLE, ELSEWHERE_SSH,
)

SCROLL_DEBOUNCE_MS = 150
NAME_END_PADDING = 8  # After the longest name
NAME_MAX_WIDTH = 176  # Name column width cap (what leaves the detail panel its 1280px-wide room); longer names are elided, and scroll when selected
MARQUEE_SPEED = 40  # px/s
MARQUEE_START_PAUSE_MS = 300  # Still once selected, then loops without stopping
MARQUEE_DEFAULT_HZ = 60.0  # If the screen's refresh rate is unknown
LIST_LEFT_MARGIN = 3  # Window edge -> list scrollbar (its handle has a 2px margin of its own)
FIELD_WIDTH_SHARE = 0.575  # Search box width, fraction of its row (half, +15%)
FIELD_INDENT = 5  # Search box and filter: extra indent, so they keep their 8px from the edge
FIELD_BACKGROUND = "rgba(45, 45, 45, 80)"  # Search box and filter (theme: opaque #2d2d2d)
FIELD_BACKGROUND_LIT = "rgba(56, 56, 56, 140)"  # Controller-highlighted (theme: opaque #383838)
FIELD_BORDER = "transparent"  # No visible border (kept transparent, so sizes don't change)

# Search box while it has the controller's focus
_SEARCH_LIT_STYLE = f"QLineEdit {{ background-color: {FIELD_BACKGROUND_LIT}; }}"  # (No outline: lighter)


class Sidebar(QFrame):
    """Left sidebar with search, the filter, the platforms and the game list."""

    game_selected = pyqtSignal(Game)
    visible_games_changed = pyqtSignal(list)
    place_changed = pyqtSignal(object)  # The place whose games are shown (None: every place's)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.games: list[Game] = []
        self._game_items: dict[int, QListWidgetItem] = {}
        self._game_icons: dict[int, QIcon] = {}
        self._installed_games: set[str] = set()
        self._game_storages: dict[str, list[str]] = {}  # normalized_title -> storage labels (this machine's)
        self._remote_places: dict[str, set[str]] = {}  # normalized_title -> the other machines' (play.devices.places)
        self._direct_places: set[str] = set()  # Those of a machine over the direct cable (play.devices.direct_places)
        self._job_titles: list[str] = []  # normalized_title of the games with a storage job: running, then waiting
        self._game_sizes: dict[str, int] = {}  # normalized_title -> bytes (play.size_sweep.game_sizes: the Size order)
        self._home = home_slot(this_host())  # This machine's Home's oval
        self.place: str | None = None  # Only the games there (toggle_place()), named as their ovals (_places())
        self._incompatible_games: set[str] = set()
        self._windows_games: set[str] = set()  # Installed in the plugged-in Windows (white too)
        self._game_platforms: dict[int, set[str]] = {}  # Game id -> its platforms (_platforms())
        self._current_game: Game | None = None  # On the detail page (show_current)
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
            # Search box: see-through, so the hero shows through it too
            f"#sidebar QLineEdit {{ background-color: {FIELD_BACKGROUND}; border-color: {FIELD_BORDER}; }}"
            f"#sidebar QLineEdit:focus {{ background-color: {FIELD_BACKGROUND_LIT}; }}"
        )

        # The platforms' column down the window's left edge, then the rest
        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.platform_bar = PlatformBar()
        self.platform_bar.setFixedWidth(PLATFORM_COLUMN)
        self.platform_bar.changed.connect(self._rebuild_list)
        platform_column = QVBoxLayout()
        platform_column.setContentsMargins(0, 8, 0, 8)
        platform_column.addWidget(self.platform_bar)
        outer.addLayout(platform_column)
        layout = self._content = QVBoxLayout()
        outer.addLayout(layout, 1)
        # The list (with its scrollbar) hugs the platforms' column more closely
        # than the search box and filter, which are indented by FIELD_INDENT
        layout.setContentsMargins(LIST_LEFT_MARGIN, 8, 8, 0)
        layout.setSpacing(8)

        # Search
        self.search_box = QLineEdit()
        self._search_lit = False
        input_mode.changed.connect(self._style_search)
        self.search_box.setPlaceholderText("Search games...")
        self.search_box.textChanged.connect(self._rebuild_list)
        layout.addLayout(self._indented(self.search_box))

        # Filter (the orders): the whole width (the game's logo may reach over it, hero.LOGO_SIDEBAR_REACH),
        # up to where the longest names end
        self.filter_bar = FilterBar()
        self.filter_bar.changed.connect(self._on_order_chosen)
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(FIELD_INDENT, 0, NAME_END_PADDING, 0)
        filter_row.addWidget(self.filter_bar)
        layout.addLayout(filter_row)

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
        self.list_scrollbar = BlockScrollBar(Qt.Orientation.Vertical)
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

    def _set_filter_choices(self):
        """The filter's platforms (by release, as their folders' names; those without a folder last, A-Z)."""
        dates = platform_dates()
        platforms = {p for g in self.games for p in self._platforms(g)}
        self.platform_bar.set_choices(
            platforms=sorted(platforms, key=lambda p: (p not in dates, dates.get(p, ""), p.lower())))

    def _platforms(self, game: Game) -> set[str]:
        """Its platforms (play.scan.game_platforms), worked out once per change of what is installed."""
        found = self._game_platforms.get(game.id)
        if found is None:
            found = self._game_platforms[game.id] = game_platforms(
                game.platform, game.system, get_install_locations(game.normalized_title))
        return found

    def show_current(self, game: Game | None):
        """The game on the detail page: its platforms marked in the platforms' column."""
        self._current_game = game
        self.platform_bar.set_current(self._platforms(game) if game is not None else set())

    def set_games(self, games: list[Game]):
        """Set the game list and populate the sidebar."""
        self.games = games
        self._game_icons.clear()
        self._game_platforms.clear()
        self._set_filter_choices()

        self._rebuild_list()
        self._fit_width()

    def _fit_width(self):
        """Fixed width: just wide enough for the longest game name (scrollbar included),
        names capped at NAME_MAX_WIDTH (longer ones scroll when selected)."""
        metrics = self.game_list.fontMetrics()
        longest = max((metrics.horizontalAdvance(g.name) for g in self.games), default=0)
        longest = min(longest, NAME_MAX_WIDTH)
        margins = self._content.contentsMargins()
        width = (
            PLATFORM_COLUMN + margins.left() + margins.right()
            + 2 * self.game_list.frameWidth()
            + self.list_scrollbar.sizeHint().width()
            + GameItemDelegate.name_offset(metrics) + longest + NAME_END_PADDING
        )
        self.setFixedWidth(width)

    def _filter_games(self) -> list[Game]:
        """The games the filter lets through, in its order: of its platform and place (any if none); its choice
        orders them."""
        f = self.filter_bar
        games = self.games
        platform = self.platform_bar.platform
        if platform is not None:
            games = [g for g in games if platform in self._platforms(g)]
        if self.place is not None:
            games = [g for g in games if self._is_there(g)]
        if f.order == FILTER_ALPHABETICAL:  # Reversed: Z-A
            return sorted(games, key=lambda g: g.name.lower(), reverse=f.reversed)
        by_name = sorted(games, key=lambda g: g.name.lower())  # (Python's sort is stable, reverse= too: ties stay A-Z)
        if f.order == FILTER_DATE:  # Oldest first (reversed: newest); undated games last either way
            dated = sorted((g for g in by_name if g.release_date), key=lambda g: g.release_date, reverse=f.reversed)
            return dated + [g for g in by_name if not g.release_date]
        if f.order == FILTER_UPDATING:  # Only those with a storage job: running ones first, then in the queue's order
            place = {title: i for i, title in enumerate(self._job_titles)}
            return sorted((g for g in games if g.normalized_title in place), key=lambda g: place[g.normalized_title])
        if f.order == FILTER_CLOUD:  # Only those to download, from anywhere, that no machine has; oldest first
            games = [g for g in games if self._cloud_only(g)]
            return sorted(games, key=lambda g: (not g.release_date, g.release_date, g.name.lower()))
        if f.order == FILTER_SIZE:  # Biggest first (reversed: smallest); those whose size isn't known yet last
            sizes = self._game_sizes
            known = sorted((g for g in by_name if g.normalized_title in sizes), key=lambda g: sizes[g.normalized_title],
                           reverse=not f.reversed)
            return known + [g for g in by_name if g.normalized_title not in sizes]
        return sorted(games, key=lambda g: (-g.source_count, g.name.lower()))

    def set_storage_jobs(self, titles: list[str]):
        """The games with a storage job (download, copy, move, update, delete), by normalized title: running ones
        first, then those waiting, in the queue's order (the Updating order)."""
        if titles == self._job_titles:
            return
        self._job_titles = list(titles)
        if self.filter_bar.order == FILTER_UPDATING:
            at = self.game_list.verticalScrollBar().value()
            self._rebuild_list()
            self.game_list.verticalScrollBar().setValue(at)

    def set_game_sizes(self, sizes: dict[str, int]):
        """Each game's size (normalized title -> bytes: play.size_sweep.game_sizes()), for the Size order."""
        if sizes == self._game_sizes:
            return
        self._game_sizes = sizes
        if self.filter_bar.order == FILTER_SIZE:
            at = self.game_list.verticalScrollBar().value()
            self._rebuild_list()
            self.game_list.verticalScrollBar().setValue(at)

    def set_installed_games(self, installed: dict[str, list[str]]):
        """Installed games -> the storages they're on."""
        self._installed_games = set(installed)
        self._game_storages = dict(installed)
        self._game_platforms.clear()  # A copy's platform folder tells a game's platform
        self.show_current(self._current_game)  # (Its platforms may have changed)
        self._set_filter_choices()
        self._refresh_places()

    def set_remote_places(self, places: dict[str, set[str]], direct: set[str] = frozenset()):
        """Games -> where they are on the other machines (their ovals: play.devices.places()); direct: those
        places on a machine over the direct cable (play.devices.direct_places())."""
        if places != self._remote_places or direct != self._direct_places:
            self._remote_places = places
            self._direct_places = set(direct)
            self._refresh_places()

    def _places(self, title: str) -> frozenset[str] | None:
        """The ovals of a game: this machine's storages (its Home's for the library), the other machines'."""
        local = {self._home if label in HOME_LABELS else label for label in self._game_storages.get(title, ())}
        return frozenset(local | self._remote_places.get(title, set())) or None

    def _elsewhere(self, title: str) -> str | None:
        """Not on this machine, on another machine's Home or drive: ELSEWHERE_CABLE if one over the direct cable
        has it (its name yellow), else ELSEWHERE_SSH (dark orange). None: here, or on no other machine."""
        there = self._remote_places.get(title)
        if not there or title in self._installed_games or title in self._windows_games:
            return None
        return ELSEWHERE_CABLE if there & self._direct_places else ELSEWHERE_SSH

    def _cloud_only(self, game: Game) -> bool:
        """To download (from Proton Drive, where this machine doesn't keep it: play.proton_sync's cloud-only; from
        Steam; a torrent) and on no machine: not here, on no other machine's Home or plugged-in drive as they last
        said (the Cloud order)."""
        title = game.normalized_title
        downloadable = proton_sync.cloud_path(title) is not None or game.steam_download or game.torrent_download
        return (downloadable and not self._remote_places.get(title)
                and title not in self._installed_games and title not in self._windows_games)

    # --- the place whose games are shown (a storage row opened) ---

    def _is_there(self, game: Game) -> bool:
        return self.place in (self._places(game.normalized_title) or ())

    def toggle_place(self, place: str):
        """Only the games of a machine's Home or a drive, with the search, platform and order as they are;
        the place shown already: every place's again."""
        self._set_place(None if place == self.place else place)
        self._rebuild_list()

    def _on_order_chosen(self):
        """An order chosen: the list in it; the Cloud order lets go of the place shown (its games are on no machine:
        none would be left)."""
        if self.filter_bar.order == FILTER_CLOUD:
            self._set_place(None)
        self._rebuild_list()

    def _set_place(self, place: str | None):
        if place != self.place:
            self.place = place
            self.place_changed.emit(place)

    def _refresh_places(self):
        """Where the games are changed: the ovals, and the list if it shows one place's (or the Cloud order) and they
        aren't the same."""
        follows = self.place is not None or self.filter_bar.order == FILTER_CLOUD
        if follows and {g.id for g in self._shown_games()} != self.listed_ids():
            at = self.game_list.verticalScrollBar().value()
            self._rebuild_list()
            self.game_list.verticalScrollBar().setValue(at)
        self._refresh_item_roles()

    def set_incompatible_games(self, incompatible: set[str], in_windows: set[str] = frozenset()):
        """The games this machine can't play (grey, installed or not); in_windows: those installed in its Windows (white)."""
        self._incompatible_games = incompatible
        self._windows_games = set(in_windows)
        self._refresh_item_roles()

    def set_game_installed(self, normalized_title: str, storages: list[str] | None):
        """storages: where it's installed, None if it isn't."""
        if storages is not None:
            self._installed_games.add(normalized_title)
            self._game_storages[normalized_title] = storages
        else:
            self._installed_games.discard(normalized_title)
            self._game_storages.pop(normalized_title, None)
        self._refresh_places()

    def _set_item_roles(self, item: QListWidgetItem, game: Game):
        """What the row's colour and storage ovals are drawn from (GameItemDelegate)."""
        title = game.normalized_title
        item.setData(INSTALLED_ROLE, title in self._installed_games or title in self._windows_games)
        item.setData(STORAGES_ROLE, self._places(title))
        item.setData(INCOMPATIBLE_ROLE, title in self._incompatible_games)
        item.setData(ELSEWHERE_ROLE, self._elsewhere(title))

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
            self._set_place(None)
            self.platform_bar.blockSignals(True)
            self.platform_bar.reset()
            self.platform_bar.blockSignals(False)
            self.filter_bar.blockSignals(True)
            self.filter_bar.reset()
            self.filter_bar.blockSignals(False)
            self._rebuild_list()
        self.select_game(game)

    def current_game(self) -> Game | None:
        """The game on the detail page (show_current)."""
        return self._current_game

    def listed_ids(self) -> set[int]:
        """The ids of the games the list shows (search and filters applied)."""
        return set(self._game_items)

    def select_game(self, game: Game | None):
        if game and game.id in self._game_items:
            item = self._game_items[game.id]
            self.game_list.setCurrentItem(item)
            self.game_list.scrollToItem(item)
        else:
            self.game_list.clearSelection()

    def _shown_games(self) -> list[Game]:
        """The filter's games that the search finds."""
        query = self.search_box.text().lower().strip()
        return [g for g in self._filter_games() if query in g.normalized_title or query in g.name.lower()]

    def _rebuild_list(self):
        """Rebuild the game list applying current search and filter."""
        self._game_items.clear()
        self.game_list.clear()

        for game in self._shown_games():
            item = QListWidgetItem(game.name)
            item.setData(Qt.ItemDataRole.UserRole, game)
            self._set_item_roles(item, game)
            if game.id in self._game_icons:
                item.setIcon(self._game_icons[game.id])
            self._game_items[game.id] = item
            self.game_list.addItem(item)
        if self._current_game is not None and self._current_game.id in self._game_items:
            self.game_list.setCurrentItem(self._game_items[self._current_game.id])  # The shown game stays selected...
        self.game_list.scrollToTop()  # ...the list showing its top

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

    def clear_filters(self) -> bool:
        """B / Escape: every platform and place, nothing searched, sorted by Date (oldest first), the detail
        page's game selected again (True: something was cleared)."""
        widgets = (self.platform_bar, self.search_box)
        for w in widgets:
            w.blockSignals(True)
        try:
            changed = self.platform_bar.reset()
            changed = self.filter_bar.set_order(FILTER_DATE) or changed
            if self.search_box.text():
                self.search_box.clear()
                changed = True
        finally:
            for w in widgets:
                w.blockSignals(False)
        if self.place is not None:
            self._set_place(None)
            changed = True
        if changed:
            self._rebuild_list()
            self.select_game(self._current_game)
        return changed

    def cycle_filter(self, delta: int):
        """The next (+1) / previous (-1) platform; none chosen before the first (dev/timing.py, dev/snapshot.py)."""
        self.platform_bar.step_platform(delta)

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
        self._search_lit = highlighted
        self._style_search()

    def _style_search(self):
        """Lit while the controller is on it, keys the last input used (input_mode)."""
        set_style(self.search_box, _SEARCH_LIT_STYLE if self._search_lit and focus_shown() else "")

    def set_filter_highlighted(self, highlighted: bool, from_below: bool = False):
        """Controller focus on the filter: its cursor shown (on its last line when come from the list)."""
        self.filter_bar.set_lit(highlighted, from_below)

    def set_platforms_highlighted(self, highlighted: bool):
        """Controller focus on the platforms' column: its cursor shown."""
        self.platform_bar.set_lit(highlighted)
