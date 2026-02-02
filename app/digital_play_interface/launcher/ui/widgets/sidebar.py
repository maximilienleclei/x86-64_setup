"""Sidebar widget with search and game list."""

import logging
import time

from PyQt6.QtCore import Qt, pyqtSignal, QSize, QRect, QTimer, QPoint
from PyQt6.QtGui import QPixmap, QIcon, QPainter, QColor, QBrush, QPen
from PyQt6.QtWidgets import (
    QFrame, QVBoxLayout, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QLabel,
    QStyledItemDelegate, QStyleOptionViewItem, QStyle, QComboBox, QApplication, QPushButton,
)


class DropDownComboBox(QComboBox):
    """ComboBox that always shows popup below, not aligned to selected item."""

    def showPopup(self):
        """Show popup always below the combobox."""
        super().showPopup()
        # Move popup to be directly below the combobox
        popup = self.view().window()
        pos = self.mapToGlobal(QPoint(0, self.height()))
        popup.move(pos)

from ...core.models import Game
from ...core.sources import get_source_color, get_source_name, SOURCES
from ...core.nextcloud import SyncStatus
from .nextcloud_status import NextcloudStatusIndicator
from ..themes import STEAM_TEXT_DIM, STEAM_TEXT, STEAM_DARK_BG_HOVER, STEAM_DARK_BG_SELECTED, STEAM_DARK_BG_SELECTED_DIM

log = logging.getLogger("launcher.sidebar")

# Icon size in sidebar
ICON_SIZE = 24
DOT_SIZE = 3
DOT_SPACING = 1
DOT_MARGIN = 4
DOTS_PER_ROW = 4  # 14 sources in 4 columns (4 rows)

# Custom data role for configured status
CONFIGURED_ROLE = Qt.ItemDataRole.UserRole + 1


class GameItemDelegate(QStyledItemDelegate):
    """Custom delegate to draw source color dots before game icon."""

    def __init__(self, parent=None):
        super().__init__(parent)
        # Fixed order for consistent dot positions
        self._source_order = list(SOURCES.keys())
        self._num_rows = (len(self._source_order) + DOTS_PER_ROW - 1) // DOTS_PER_ROW
        self._sidebar_focused = True  # Whether sidebar has focus (vs detail panel)

    def set_sidebar_focused(self, focused: bool):
        """Set whether the sidebar has focus (affects selection highlight)."""
        self._sidebar_focused = focused

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index):
        """Paint item with source dots, icon, and title."""
        painter.save()

        # Draw selection/hover background (dimmed when sidebar not focused)
        if option.state & QStyle.StateFlag.State_Selected:
            color = STEAM_DARK_BG_SELECTED if self._sidebar_focused else STEAM_DARK_BG_SELECTED_DIM
            painter.fillRect(option.rect, QColor(color))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(option.rect, QColor(STEAM_DARK_BG_HOVER))

        game = index.data(Qt.ItemDataRole.UserRole)
        if not game:
            painter.restore()
            return

        rect = option.rect
        y_center = rect.center().y()

        # Draw source dots in 4x4 grid
        source_ids = game.source_ids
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

        # Calculate dots column width
        dots_width = DOTS_PER_ROW * cell_size + DOT_MARGIN

        # Draw icon
        icon = index.data(Qt.ItemDataRole.DecorationRole)
        icon_x = rect.left() + dots_width
        icon_y = y_center - ICON_SIZE // 2
        if icon and not icon.isNull():
            icon.paint(painter, icon_x, icon_y, ICON_SIZE, ICON_SIZE)

        # Draw title (white if configured, grey if not)
        text = index.data(Qt.ItemDataRole.DisplayRole)
        text_x = icon_x + ICON_SIZE + 8
        text_rect = QRect(text_x, rect.top(), rect.right() - text_x, rect.height())
        is_configured = index.data(CONFIGURED_ROLE)
        text_color = STEAM_TEXT if is_configured else STEAM_TEXT_DIM
        painter.setPen(QColor(text_color))
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, text)

        painter.restore()

    def sizeHint(self, option: QStyleOptionViewItem, index) -> QSize:
        """Return size hint for item."""
        return QSize(option.rect.width(), ICON_SIZE + 8)


class Sidebar(QFrame):
    """Left sidebar with search box, source filter, and game list."""

    game_selected = pyqtSignal(Game)
    visible_games_changed = pyqtSignal(list)  # list of visible Game objects
    sync_requested = pyqtSignal()  # Manual sync button pressed

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sidebar_frame")
        self.games: list[Game] = []
        self._game_items: dict[int, QListWidgetItem] = {}
        self._game_icons: dict[int, QIcon] = {}
        self._configured_games: set[str] = set()  # Normalized titles of configured games
        self._current_source_filter: str | None = None
        self._scroll_timer: QTimer | None = None
        self._last_icon_load_time: float = 0  # For throttling icon loads
        self._initial_load_done: bool = False  # Track if first icon load completed

        self.setMinimumWidth(250)
        self.setMaximumWidth(400)

        # Layout
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 0)  # Left, top, right padding; no bottom (list goes to edge)
        layout.setSpacing(8)

        # Search box
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search games...")
        self.search_box.textChanged.connect(self._on_search_changed)
        layout.addWidget(self.search_box)

        # Source filter dropdown
        self.source_filter = DropDownComboBox()
        self.source_filter.addItem("Most Sources", None)
        self.source_filter.addItem("Top 5", "__top_5__")
        self.source_filter.addItem("Top 5-10", "__top_5_10__")
        self.source_filter.addItem("Top 10-25", "__top_10_25__")
        self.source_filter.addItem("Top 25-50", "__top_25_50__")
        self.source_filter.addItem("A-Z (Alphabetical)", "__alphabetical__")
        for source_id in SOURCES.keys():
            self.source_filter.addItem(get_source_name(source_id), source_id)
        self.source_filter.currentIndexChanged.connect(self._on_source_filter_changed)
        layout.addWidget(self.source_filter)

        # Status row: Nextcloud indicator | Sync button | Last synced time
        status_row = QHBoxLayout()
        status_row.setContentsMargins(8, 4, 8, 4)
        status_row.setSpacing(8)

        self.nextcloud_indicator = NextcloudStatusIndicator()
        status_row.addWidget(self.nextcloud_indicator)

        self.sync_button = QPushButton("Sync")
        self.sync_button.setFixedWidth(50)
        self.sync_button.setStyleSheet(f"""
            QPushButton {{
                background-color: #3d6a99;
                color: {STEAM_TEXT};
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
        """)
        self.sync_button.clicked.connect(self.sync_requested.emit)
        status_row.addWidget(self.sync_button)

        self.last_synced_label = QLabel("")
        self.last_synced_label.setStyleSheet(
            f"color: {STEAM_TEXT_DIM}; font-size: 11px; background-color: transparent; border-radius: 3px; padding: 2px 4px;"
        )
        status_row.addWidget(self.last_synced_label)

        status_row.addStretch()

        layout.addLayout(status_row)

        # Game list with icons and source dots
        self.game_list = QListWidget()
        self.game_list.setIconSize(QSize(ICON_SIZE, ICON_SIZE))
        self.game_list.setItemDelegate(GameItemDelegate(self.game_list))
        self.game_list.setMouseTracking(True)  # For hover effects
        self.game_list.itemClicked.connect(self._on_item_clicked)
        self.game_list.verticalScrollBar().valueChanged.connect(self._on_scroll)
        layout.addWidget(self.game_list)

    def set_games(self, games: list[Game]):
        """Set the game list."""
        log.info(f"Sidebar.set_games: received {len(games)} games")
        self.games = games
        self._game_icons: dict[int, QIcon] = {}
        self._rebuild_list()

    def set_configured_games(self, configured_titles: set[str]):
        """Set which games are configured (by normalized title)."""
        self._configured_games = configured_titles
        # Update existing items
        for game_id, item in self._game_items.items():
            game = item.data(Qt.ItemDataRole.UserRole)
            if game:
                is_configured = game.normalized_title in self._configured_games
                item.setData(CONFIGURED_ROLE, is_configured)
        # Trigger repaint
        self.game_list.viewport().update()

    def set_game_configured(self, normalized_title: str, configured: bool):
        """Update configuration status for a single game."""
        if configured:
            self._configured_games.add(normalized_title)
        else:
            self._configured_games.discard(normalized_title)
        # Update the item if it exists
        for game_id, item in self._game_items.items():
            game = item.data(Qt.ItemDataRole.UserRole)
            if game and game.normalized_title == normalized_title:
                item.setData(CONFIGURED_ROLE, configured)
                break
        # Trigger repaint
        self.game_list.viewport().update()

    def set_sidebar_focused(self, focused: bool):
        """Set whether the sidebar has focus (dims selection when unfocused)."""
        delegate = self.game_list.itemDelegate()
        if isinstance(delegate, GameItemDelegate):
            delegate.set_sidebar_focused(focused)
            self.game_list.viewport().update()

    def _rebuild_list(self):
        """Rebuild the game list with current filter and sort."""
        self._game_items.clear()
        self.game_list.clear()
        self._initial_load_done = False  # Reset for new list

        source_filter = self._current_source_filter
        query = self.search_box.text().lower().strip()

        # Filter and sort games
        if source_filter == "__alphabetical__":
            # Show all, sorted alphabetically by title
            games_to_show = sorted(self.games, key=lambda g: g.title.lower())
        elif source_filter == "__top_5__":
            # Games with best rank 1-5, sorted by best rank
            filtered = [g for g in self.games if g.best_rank <= 5]
            games_to_show = sorted(filtered, key=lambda g: (g.best_rank, g.title.lower()))
        elif source_filter == "__top_5_10__":
            # Games with best rank 6-10 (not in top 5 of any), sorted by best rank
            filtered = [g for g in self.games if 6 <= g.best_rank <= 10]
            games_to_show = sorted(filtered, key=lambda g: (g.best_rank, g.title.lower()))
        elif source_filter == "__top_10_25__":
            # Games with best rank 11-25 (not in top 10 of any), sorted by best rank
            filtered = [g for g in self.games if 11 <= g.best_rank <= 25]
            games_to_show = sorted(filtered, key=lambda g: (g.best_rank, g.title.lower()))
        elif source_filter == "__top_25_50__":
            # Games with best rank 26-50 (not in top 25 of any), sorted by best rank
            filtered = [g for g in self.games if 26 <= g.best_rank <= 50]
            games_to_show = sorted(filtered, key=lambda g: (g.best_rank, g.title.lower()))
        elif source_filter:
            # Filter to games in this source, sort by rank in that source
            filtered = []
            for game in self.games:
                ranking = game.get_ranking(source_filter)
                if ranking:
                    filtered.append((game, ranking.rank))
            filtered.sort(key=lambda x: x[1])  # Sort by rank
            games_to_show = [g for g, _ in filtered]
            log.debug(f"Sidebar._rebuild_list: filtered to {len(games_to_show)} games for source {source_filter}")
        else:
            # Show all, sorted by source count then title
            games_to_show = sorted(self.games, key=lambda g: (-g.source_count, g.title.lower()))

        for game in games_to_show:
            # Apply search filter
            if query and query not in game.normalized_title:
                continue

            item = QListWidgetItem(game.title)
            item.setData(Qt.ItemDataRole.UserRole, game)
            item.setData(CONFIGURED_ROLE, game.normalized_title in self._configured_games)
            if game.id in self._game_icons:
                item.setIcon(self._game_icons[game.id])
            self._game_items[game.id] = item
            self.game_list.addItem(item)

        log.debug(f"Sidebar._rebuild_list: showing {self.game_list.count()} games")
        self._update_count()
        # Emit visible games after a short delay (let UI settle)
        QTimer.singleShot(100, self._emit_visible_games)

    def _update_count(self):
        """Update the game count in the dropdown for the current filter."""
        visible = self.game_list.count()
        total = len(self.games)
        current_idx = self.source_filter.currentIndex()

        # Base labels for each filter option
        base_labels = {
            0: "Most Sources",
            1: "Top 5",
            2: "Top 5-10",
            3: "Top 10-25",
            4: "Top 25-50",
            5: "A-Z (Alphabetical)",
        }

        # Update current dropdown item with count
        if current_idx in base_labels:
            base = base_labels[current_idx]
            if visible == total:
                self.source_filter.setItemText(current_idx, f"{base} ({visible})")
            else:
                self.source_filter.setItemText(current_idx, f"{base} ({visible}/{total})")
        elif current_idx > 5:
            # Source-specific filter
            source_id = self.source_filter.currentData()
            if source_id:
                source_name = get_source_name(source_id)
                self.source_filter.setItemText(current_idx, f"{source_name} ({visible})")

    def set_nextcloud_status(self, status: SyncStatus):
        """Update Nextcloud sync status indicator."""
        self.nextcloud_indicator.set_status(status)

    def set_last_synced(self, time_str: str, flash: bool = True):
        """Update the last synced time label with optional flash effect."""
        if time_str:
            self.last_synced_label.setText(f"Last: {time_str}")
            if flash:
                self._flash_last_synced()
        else:
            self.last_synced_label.setText("")

    def _flash_last_synced(self):
        """Smoothly pulsate the last synced label background."""
        self._pulse_step = 0
        self._pulse_direction = 1  # 1 = fading in, -1 = fading out
        self._pulse_cycles = 0
        self._pulse_timer = QTimer(self)
        self._pulse_timer.timeout.connect(self._do_pulse)
        self._pulse_timer.start(50)  # Update every 50ms for smooth animation

    def _do_pulse(self):
        """Execute one step of smooth pulse animation."""
        import math

        self._pulse_step += self._pulse_direction * 0.1

        # Reverse direction at peaks
        if self._pulse_step >= 1.0:
            self._pulse_step = 1.0
            self._pulse_direction = -1
        elif self._pulse_step <= 0.0:
            self._pulse_step = 0.0
            self._pulse_direction = 1
            self._pulse_cycles += 1

        # Stop after 3 cycles
        if self._pulse_cycles >= 3:
            self._pulse_timer.stop()
            self.last_synced_label.setStyleSheet(
                f"color: {STEAM_TEXT_DIM}; font-size: 11px; background-color: transparent; border-radius: 3px; padding: 2px 4px;"
            )
            return

        # Interpolate background color: transparent -> #3d6a99
        # #3d6a99 = RGB(61, 106, 153)
        r = int(61 * self._pulse_step)
        g = int(106 * self._pulse_step)
        b = int(153 * self._pulse_step)
        alpha = self._pulse_step

        # Interpolate text color: dim -> white
        text_color = f"rgba(255, 255, 255, {0.5 + 0.5 * self._pulse_step})" if self._pulse_step > 0.3 else STEAM_TEXT_DIM

        self.last_synced_label.setStyleSheet(
            f"color: {text_color}; font-size: 11px; background-color: rgba({r}, {g}, {b}, {alpha}); border-radius: 3px; padding: 2px 4px;"
        )

    def _on_source_filter_changed(self, index: int):
        """Handle source filter selection."""
        self._current_source_filter = self.source_filter.currentData()
        self._rebuild_list()

    def _on_search_changed(self, text: str):
        """Handle search text changes."""
        self._rebuild_list()

    def _on_item_clicked(self, item: QListWidgetItem):
        """Handle list item click."""
        game = item.data(Qt.ItemDataRole.UserRole)
        if game:
            self.game_selected.emit(game)

    def select_game(self, game: Game | None):
        """Select a game in the list."""
        if game and game.id in self._game_items:
            item = self._game_items[game.id]
            self.game_list.setCurrentItem(item)
            self.game_list.scrollToItem(item)
        else:
            self.game_list.clearSelection()

    def clear_search(self):
        """Clear the search box."""
        self.search_box.clear()

    def set_game_icon(self, game_id: int, pixmap: QPixmap):
        """Set icon for a game in the list."""
        # Get device pixel ratio for HiDPI support
        dpr = 1.0
        screen = QApplication.primaryScreen()
        if screen:
            dpr = screen.devicePixelRatio()

        # Scale pixmap to physical pixel size for sharp rendering
        physical_size = int(ICON_SIZE * dpr)
        scaled = pixmap.scaled(
            physical_size, physical_size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        scaled.setDevicePixelRatio(dpr)
        icon = QIcon(scaled)
        self._game_icons[game_id] = icon

        # Update item if it exists
        if game_id in self._game_items:
            self._game_items[game_id].setIcon(icon)

    def _on_scroll(self):
        """Handle scroll events - load icons immediately (throttled) and after settling."""
        # Emit immediately if enough time has passed (throttle to 50ms)
        now = time.time()
        if now - self._last_icon_load_time >= 0.05:  # 50ms throttle
            self._last_icon_load_time = now
            self._emit_visible_games()

        # Also emit after scrolling stops to catch anything missed
        if self._scroll_timer is not None:
            self._scroll_timer.stop()

        self._scroll_timer = QTimer()
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._emit_visible_games)
        self._scroll_timer.start(100)  # Final check after 100ms

    def _emit_visible_games(self):
        """Emit signal with currently visible games."""
        visible_games = []
        viewport = self.game_list.viewport()
        if not viewport:
            return

        # On initial load, load more items to avoid visibility detection issues
        if not self._initial_load_done:
            self._initial_load_done = True
            # Load first 30 items (more than any viewport would show)
            for i in range(min(30, self.game_list.count())):
                item = self.game_list.item(i)
                if item:
                    game = item.data(Qt.ItemDataRole.UserRole)
                    if game:
                        visible_games.append(game)
        else:
            # Normal visibility detection for scroll events
            visible_rect = viewport.rect()

            for i in range(self.game_list.count()):
                item = self.game_list.item(i)
                item_rect = self.game_list.visualItemRect(item)

                # Check if item is visible
                if item_rect.intersects(visible_rect):
                    game = item.data(Qt.ItemDataRole.UserRole)
                    if game:
                        visible_games.append(game)

        if visible_games:
            log.debug(f"Sidebar._emit_visible_games: {len(visible_games)} games visible")
            self.visible_games_changed.emit(visible_games)
