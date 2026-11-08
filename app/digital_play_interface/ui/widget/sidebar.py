"""Sidebar with search, source filter, and game list."""

from PyQt6.QtCore import Qt, pyqtSignal, QSize, QRect, QTimer, QPoint
from PyQt6.QtGui import QPixmap, QIcon, QPainter, QColor, QBrush
from PyQt6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem,
    QLabel, QStyledItemDelegate, QStyleOptionViewItem, QStyle, QComboBox,
    QApplication, QPushButton,
)

from library import Game
from save.dropbox import SyncStatus
from ..theme import (
    SOURCES, get_source_color, get_source_name,
    TEXT, TEXT_SECONDARY, TEXT_CONFIGURED, TEXT_INCOMPATIBLE,
    ACCENT, BACKGROUND_HOVER,
    BACKGROUND_SELECTED, BACKGROUND_SELECTED_UNFOCUSED,
)
from .dropbox_status import DropboxStatusIndicator

ICON_SIZE = 24
DOT_SIZE = 3
DOT_SPACING = 1
DOT_MARGIN = 4
DOTS_PER_ROW = 4
SCROLL_DEBOUNCE_MS = 150

CONFIGURED_ROLE = Qt.ItemDataRole.UserRole + 1
INSTALLED_ROLE = Qt.ItemDataRole.UserRole + 2
INCOMPATIBLE_ROLE = Qt.ItemDataRole.UserRole + 3

# Filter key constants
FILTER_TOP_5 = "__top_5__"
FILTER_TOP_5_10 = "__top_5_10__"
FILTER_TOP_10_25 = "__top_10_25__"
FILTER_TOP_25_50 = "__top_25_50__"
FILTER_ALPHABETICAL = "__alphabetical__"
FILTER_SEPARATOR_PREFIX = "__separator"
FILTER_TAG_PREFIX = "__tag__"

# Maps rank filter keys to (min_rank, max_rank) ranges
_RANK_FILTERS = {
    FILTER_TOP_5: (1, 5),
    FILTER_TOP_5_10: (6, 10),
    FILTER_TOP_10_25: (11, 25),
    FILTER_TOP_25_50: (26, 50),
}


class DropDownComboBox(QComboBox):
    """ComboBox that always shows popup below."""

    def showPopup(self):
        super().showPopup()
        popup = self.view().window()
        pos = self.mapToGlobal(QPoint(0, self.height()))
        popup.move(pos)


class GameItemDelegate(QStyledItemDelegate):
    """Custom delegate to draw source color dots."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._source_order = list(SOURCES.keys())
        self._num_rows = (len(self._source_order) + DOTS_PER_ROW - 1) // DOTS_PER_ROW
        self._sidebar_focused = True

    def set_sidebar_focused(self, focused: bool):
        self._sidebar_focused = focused

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index):
        painter.save()

        if option.state & QStyle.StateFlag.State_Selected:
            color = BACKGROUND_SELECTED if self._sidebar_focused else BACKGROUND_SELECTED_UNFOCUSED
            painter.fillRect(option.rect, QColor(color))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(option.rect, QColor(BACKGROUND_HOVER))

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
                color = QColor(get_source_color(source_id))
                painter.setBrush(QBrush(color))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(dot_x, int(dot_y), DOT_SIZE, DOT_SIZE)

        dots_width = DOTS_PER_ROW * cell_size + DOT_MARGIN

        # Draw icon
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        icon_x = rect.left() + dots_width
        icon_y = y_center - ICON_SIZE // 2
        if icon and not icon.isNull():
            icon.paint(painter, icon_x, icon_y, ICON_SIZE, ICON_SIZE)

        # Draw text
        text = index.data(Qt.ItemDataRole.DisplayRole)
        text_x = icon_x + ICON_SIZE + 8
        text_rect = QRect(text_x, rect.top(), rect.right() - text_x, rect.height())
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
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, text)

        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        return QSize(option.rect.width(), ICON_SIZE + 8)


class Sidebar(QFrame):
    """Left sidebar with search, source filter, and game list."""

    game_selected = pyqtSignal(Game)
    visible_games_changed = pyqtSignal(list)
    sync_requested = pyqtSignal()
    fullscreen_requested = pyqtSignal()

    # Fixed filter indices (before dynamic sources and tags)
    _FIXED_FILTERS = [
        ("Most Sources", None),
        ("Top 5", FILTER_TOP_5),
        ("Top 5-10", FILTER_TOP_5_10),
        ("Top 10-25", FILTER_TOP_10_25),
        ("Top 25-50", FILTER_TOP_25_50),
        ("A-Z", FILTER_ALPHABETICAL),
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.games: list[Game] = []
        self._game_items: dict[int, QListWidgetItem] = {}
        self._game_icons: dict[int, QIcon] = {}
        self._configured_games: set[str] = set()
        self._installed_games: set[str] = set()
        self._incompatible_games: set[str] = set()
        self._current_source_filter: str | None = None
        self._all_tags: list[str] = []  # Unique tags from games
        self._scroll_timer: QTimer | None = None  # Debounce scroll events
        self._pending_visible_emit = False  # Prevent multiple queued emits

        self.setMinimumWidth(250)
        self.setMaximumWidth(400)

        # Transparent so the window-wide hero shows through (dimmed by the backdrop)
        self.setObjectName("sidebar")
        self.setStyleSheet(
            "#sidebar, #sidebar QListWidget, #sidebar QListWidget > QWidget, "
            "#sidebar QScrollBar:vertical { background: transparent; }"
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 0)
        layout.setSpacing(8)

        # Top row: fullscreen toggle + search
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(6)

        self.fullscreen_button = QPushButton("⛶")
        self.fullscreen_button.setToolTip("Toggle fullscreen (F11)")
        self.fullscreen_button.setFixedSize(28, 28)
        self.fullscreen_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.fullscreen_button.setStyleSheet(f"""
            QPushButton {{
                background-color: rgba(255, 255, 255, 20);
                color: {TEXT};
                border: none;
                border-radius: 3px;
                font-size: 16px;
            }}
            QPushButton:hover {{ background-color: rgba(255, 255, 255, 45); }}
            QPushButton:pressed {{ background-color: rgba(255, 255, 255, 70); }}
        """)
        self.fullscreen_button.clicked.connect(self.fullscreen_requested.emit)
        top_row.addWidget(self.fullscreen_button)

        # Search
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search games...")
        self.search_box.textChanged.connect(self._rebuild_list)
        top_row.addWidget(self.search_box)
        layout.addLayout(top_row)

        # Source filter
        self.source_filter = DropDownComboBox()
        self._populate_filter_dropdown()
        self.source_filter.currentIndexChanged.connect(self._on_filter_changed)
        layout.addWidget(self.source_filter)

        # Status row
        status_row = QHBoxLayout()
        status_row.setContentsMargins(8, 4, 8, 4)
        status_row.setSpacing(8)

        self.dropbox_indicator = DropboxStatusIndicator()
        status_row.addWidget(self.dropbox_indicator)

        self._sync_btn_style = f"""
            QPushButton {{
                background-color: #3d6a99;
                color: {TEXT};
                border: none;
                border-radius: 3px;
                padding: 4px 8px;
                font-size: 11px;
            }}
            QPushButton:hover {{
                background-color: #4a7fb3;
            }}
            QPushButton:pressed {{
                background-color: #2d5a89;
            }}
        """
        self._sync_btn_style_highlight = f"""
            QPushButton {{
                background-color: #4a7fb3;
                color: {TEXT};
                border: none;
                border-radius: 3px;
                padding: 4px 8px;
                font-size: 11px;
            }}
        """
        self.sync_button = QPushButton("Sync")
        self.sync_button.setFixedWidth(50)
        self.sync_button.setStyleSheet(self._sync_btn_style)
        self.sync_button.clicked.connect(self.sync_requested.emit)
        status_row.addWidget(self.sync_button)

        self.last_synced_label = QLabel("")
        self.last_synced_label.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 11px;")
        status_row.addWidget(self.last_synced_label)

        status_row.addStretch()
        layout.addLayout(status_row)

        # Game list
        self.game_list = QListWidget()
        self.game_list.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        self.game_list.setItemDelegate(GameItemDelegate(self.game_list))
        self.game_list.setMouseTracking(True)
        self.game_list.viewport().setAutoFillBackground(False)
        self.game_list.itemClicked.connect(self._on_item_clicked)
        self.game_list.verticalScrollBar().valueChanged.connect(self._on_scroll)
        layout.addWidget(self.game_list)

    def _populate_filter_dropdown(self):
        """Populate the filter dropdown with fixed filters, sources, and tags."""
        self.source_filter.clear()

        # Fixed filters
        for label, value in self._FIXED_FILTERS:
            self.source_filter.addItem(label, value)

        # Separator-like item (disabled)
        self.source_filter.addItem("── Sources ──", "__separator_sources__")
        idx = self.source_filter.count() - 1
        self.source_filter.model().item(idx).setEnabled(False)

        # Source filters
        for source_id in SOURCES.keys():
            self.source_filter.addItem(get_source_name(source_id), source_id)

        # Tags/Collections (if any)
        if self._all_tags:
            self.source_filter.addItem("── Collections ──", "__separator_tags__")
            idx = self.source_filter.count() - 1
            self.source_filter.model().item(idx).setEnabled(False)

            for tag in sorted(self._all_tags):
                self.source_filter.addItem(tag, f"__tag__{tag}")

    def set_games(self, games: list[Game]):
        """Set the game list and populate the sidebar."""
        self.games = games
        self._game_icons.clear()

        # Collect all unique tags
        tags_set = set()
        for game in games:
            tags_set.update(game.tags)
        self._all_tags = sorted(tags_set)

        # Repopulate dropdown with tags
        self._populate_filter_dropdown()

        self._rebuild_list()
        self._update_filter_counts()

    def _update_filter_counts(self):
        """Update game counts in dropdown labels."""
        for i in range(self.source_filter.count()):
            data = self.source_filter.itemData(i)
            # Skip separator items
            if isinstance(data, str) and data.startswith(FILTER_SEPARATOR_PREFIX):
                continue

            # Count games for this filter
            count = self._count_games_for_filter(data)
            base_label = self._get_base_label(i, data)
            self.source_filter.setItemText(i, f"{base_label} ({count})")

    def _get_base_label(self, index: int, data) -> str:
        """Get the base label for a filter option (without count)."""
        if index < len(self._FIXED_FILTERS):
            return self._FIXED_FILTERS[index][0]
        elif isinstance(data, str) and data.startswith(FILTER_TAG_PREFIX):
            return data[len(FILTER_TAG_PREFIX):]
        elif data in SOURCES:
            return get_source_name(data)
        return self.source_filter.itemText(index).split(" (")[0]

    def _filter_games(self, filter_data: str | None) -> list[Game]:
        """Return games matching a filter (unsorted)."""
        if filter_data is None or filter_data == FILTER_ALPHABETICAL:
            return list(self.games)
        if filter_data in _RANK_FILTERS:
            lo, hi = _RANK_FILTERS[filter_data]
            return [g for g in self.games if lo <= g.best_rank <= hi]
        if isinstance(filter_data, str) and filter_data.startswith(FILTER_TAG_PREFIX):
            tag = filter_data[len(FILTER_TAG_PREFIX):]
            return [g for g in self.games if tag in g.tags]
        if filter_data in SOURCES:
            return [g for g in self.games if filter_data in g.source_ids]
        return []

    def _count_games_for_filter(self, filter_data: str | None) -> int:
        """Count how many games match a filter."""
        return len(self._filter_games(filter_data))

    def set_configured_games(self, configured: set[str]):
        self._configured_games = configured
        self._refresh_item_roles()

    def set_installed_games(self, installed: set[str]):
        self._installed_games = installed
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

    def set_game_installed(self, normalized_title: str, installed: bool):
        if installed:
            self._installed_games.add(normalized_title)
        else:
            self._installed_games.discard(normalized_title)
        self._refresh_item_roles()

    def _refresh_item_roles(self):
        for item in self._game_items.values():
            game = item.data(Qt.ItemDataRole.UserRole)
            if game:
                title = game.normalized_title
                item.setData(CONFIGURED_ROLE, title in self._configured_games)
                item.setData(INSTALLED_ROLE, title in self._installed_games)
                item.setData(INCOMPATIBLE_ROLE, title in self._incompatible_games)
        self.game_list.viewport().update()

    def set_sidebar_focused(self, focused: bool):
        delegate = self.game_list.itemDelegate()
        if isinstance(delegate, GameItemDelegate):
            delegate.set_sidebar_focused(focused)
            self.game_list.viewport().update()

    def set_dropbox_status(self, status: SyncStatus):
        self.dropbox_indicator.set_status(status)

    def set_last_synced(self, time_str: str):
        self.last_synced_label.setText(f"Last: {time_str}" if time_str else "")

    def set_game_icon(self, game_id: int, pixmap: QPixmap):
        dpr = QApplication.primaryScreen().devicePixelRatio() if QApplication.primaryScreen() else 1.0
        physical_size = int(ICON_SIZE * dpr)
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
            games = sorted(self.games, key=lambda g: g.title.lower())
        elif source_filter in _RANK_FILTERS:
            games = sorted(self._filter_games(source_filter), key=lambda g: g.best_rank)
        elif source_filter and source_filter.startswith(FILTER_TAG_PREFIX):
            games = sorted(
                self._filter_games(source_filter),
                key=lambda g: (-g.source_count, g.title.lower())
            )
        elif source_filter:
            # Filter by source, excluding fallen-off games (curr_rank == -1)
            filtered = [(g, g.get_ranking(source_filter)) for g in self.games]
            filtered = [(g, r) for g, r in filtered if r and r.curr_rank != -1]
            filtered.sort(key=lambda x: x[1].rank)
            games = [g for g, _ in filtered]
        else:
            games = sorted(self.games, key=lambda g: (-g.source_count, g.title.lower()))

        for game in games:
            if query and query not in game.normalized_title:
                continue

            item = QListWidgetItem(game.title)
            item.setData(Qt.ItemDataRole.UserRole, game)
            title = game.normalized_title
            item.setData(CONFIGURED_ROLE, title in self._configured_games)
            item.setData(INSTALLED_ROLE, title in self._installed_games)
            item.setData(INCOMPATIBLE_ROLE, title in self._incompatible_games)
            if game.id in self._game_icons:
                item.setIcon(self._game_icons[game.id])
            self._game_items[game.id] = item
            self.game_list.addItem(item)

        QTimer.singleShot(100, self._emit_visible_games)

    def _on_filter_changed(self, index: int):
        data = self.source_filter.currentData()
        # Skip separator items
        if isinstance(data, str) and data.startswith(FILTER_SEPARATOR_PREFIX):
            return
        self._current_source_filter = data
        self._rebuild_list()

    def _on_item_clicked(self, item: QListWidgetItem):
        game = item.data(Qt.ItemDataRole.UserRole)
        if game:
            self.game_selected.emit(game)

    def _on_scroll(self):
        """Handle scroll with debouncing to prevent overwhelming icon loading."""
        # Cancel any pending timer
        if self._scroll_timer is not None:
            self._scroll_timer.stop()
            self._scroll_timer.deleteLater()

        # Set up new timer - only emit after scrolling stops for 150ms
        self._scroll_timer = QTimer()
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._emit_visible_games)
        self._scroll_timer.start(SCROLL_DEBOUNCE_MS)

    def _emit_visible_games(self):
        """Emit visible games for icon loading. Debounced to prevent crashes."""
        # Prevent re-entry
        if self._pending_visible_emit:
            return
        self._pending_visible_emit = True

        try:
            visible = []
            viewport = self.game_list.viewport()
            if not viewport:
                return

            visible_rect = viewport.rect()
            for i in range(self.game_list.count()):
                item = self.game_list.item(i)
                if item and self.game_list.visualItemRect(item).intersects(visible_rect):
                    game = item.data(Qt.ItemDataRole.UserRole)
                    if game:
                        visible.append(game)

            if visible:
                self.visible_games_changed.emit(visible)
        finally:
            self._pending_visible_emit = False

    # --- controller highlight ---

    def set_sync_highlighted(self, highlighted: bool):
        if highlighted:
            self.sync_button.setStyleSheet(self._sync_btn_style_highlight)
        else:
            self.sync_button.setStyleSheet(self._sync_btn_style)

    def set_filter_highlighted(self, highlighted: bool):
        if highlighted:
            self.source_filter.setStyleSheet(f"""
                QComboBox {{
                    background-color: {BACKGROUND_HOVER};
                    color: {TEXT};
                    border: 1px solid {ACCENT};
                    padding: 8px;
                    border-radius: 4px;
                }}
                QComboBox::drop-down {{ border: none; width: 24px; }}
                QComboBox::down-arrow {{ margin-right: 8px; }}
            """)
        else:
            self.source_filter.setStyleSheet("")
