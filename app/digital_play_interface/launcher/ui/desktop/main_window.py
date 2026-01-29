"""Main desktop window for the launcher."""

import logging

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QSplitter, QFrame, QVBoxLayout,
)

from ...core.database import LauncherDB
from ...core.models import Game
from ...core.cover_art import CoverArtManager
from ..themes import get_dark_stylesheet
from ..widgets.sidebar import Sidebar
from ..widgets.game_detail import GameDetail
from ..widgets.cover_picker import CoverPickerDialog

log = logging.getLogger("launcher.main_window")


class DesktopMainWindow(QMainWindow):
    """Main window for desktop mode."""

    def __init__(self):
        super().__init__()
        log.info("DesktopMainWindow: initializing")
        self.db = LauncherDB()
        self.games: list[Game] = []
        self.cover_manager = CoverArtManager()

        self._setup_window()
        self._setup_ui()
        self._load_games()
        self._connect_signals()
        log.info("DesktopMainWindow: initialization complete")

    def _setup_window(self):
        """Configure window properties."""
        self.setWindowTitle("Game Library")
        self.setMinimumSize(1200, 700)
        self.resize(1400, 900)
        self.setStyleSheet(get_dark_stylesheet())

    def _setup_ui(self):
        """Set up the main UI layout."""
        # Central widget
        central = QWidget()
        self.setCentralWidget(central)

        # Main layout with splitter
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Splitter for resizable panels
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(self.splitter)

        # Left sidebar (game list)
        self.sidebar = Sidebar()
        self.splitter.addWidget(self.sidebar)

        # Right: detail panel
        self.game_detail = GameDetail()
        self.splitter.addWidget(self.game_detail)

        # Set splitter sizes (sidebar: 250 minimum, detail: stretch)
        self.splitter.setSizes([250, 950])
        self.splitter.setStretchFactor(0, 0)  # Sidebar doesn't stretch
        self.splitter.setStretchFactor(1, 1)  # Detail stretches

    def _load_games(self):
        """Load games from database."""
        log.info("DesktopMainWindow: loading games from database")
        self.games = self.db.get_all_games()
        log.info(f"DesktopMainWindow: loaded {len(self.games)} games")

        # Sort by source count (descending), then by title
        self.games.sort(key=lambda g: (-g.source_count, g.title.lower()))

        # Update sidebar
        self.sidebar.set_games(self.games)
        log.info("DesktopMainWindow: games set in sidebar")

        # Select first game by default
        if self.games:
            self.sidebar.select_game(self.games[0])
            self._on_game_selected(self.games[0])

    def _connect_signals(self):
        """Connect widget signals."""
        # Sidebar signals
        self.sidebar.game_selected.connect(self._on_game_selected)
        self.sidebar.visible_games_changed.connect(self._on_visible_games_changed)

        # Detail panel signals
        self.game_detail.change_cover_requested.connect(self._on_change_art)

        # Cover manager signals
        self.cover_manager.cover_loaded.connect(self._on_hero_loaded)
        self.cover_manager.icon_loaded.connect(self._on_icon_loaded)
        self.cover_manager.logo_loaded.connect(self._on_logo_loaded)
        self.cover_manager.sync_progress.connect(self._on_sync_progress)
        self.cover_manager.sync_finished.connect(self._on_sync_finished)

        # Start art sync in background
        self.cover_manager.start_sync(self.games)

    def _on_hero_loaded(self, game_id: int, pixmap: QPixmap):
        """Handle hero loaded/fetched."""
        if (self.game_detail.current_game and
            self.game_detail.current_game.id == game_id):
            self.game_detail.set_hero(pixmap)

    def _on_icon_loaded(self, game_id: int, pixmap: QPixmap):
        """Handle icon loaded/fetched."""
        self.sidebar.set_game_icon(game_id, pixmap)

    def _on_logo_loaded(self, game_id: int, pixmap: QPixmap):
        """Handle logo loaded/fetched."""
        if (self.game_detail.current_game and
            self.game_detail.current_game.id == game_id):
            self.game_detail.set_logo(pixmap)

    def _on_sync_progress(self, current: int, total: int, game_title: str):
        """Handle art sync progress."""
        self.setWindowTitle(f"Game Library - Syncing art ({current}/{total})")

    def _on_sync_finished(self, heroes: int, icons: int, logos: int):
        """Handle art sync completion."""
        self.setWindowTitle("Game Library")
        total = heroes + icons + logos
        if total > 0:
            log.info(f"Art sync complete: {heroes} heroes, {icons} icons, {logos} logos downloaded")

    def _on_visible_games_changed(self, visible_games: list):
        """Load icons for visible games."""
        for game in visible_games:
            icon = self.cover_manager.load_icon(game)
            if icon:
                self.sidebar.set_game_icon(game.id, icon)

    def _on_game_selected(self, game: Game):
        """Handle game selection from sidebar."""
        log.debug(f"DesktopMainWindow: game selected: {game.title}")
        self.game_detail.set_game(game)

        # Load hero (lazy - evicts previous)
        hero = self.cover_manager.load_hero(game)
        if hero:
            self.game_detail.set_hero(hero)

        # Load logo (lazy - evicts previous)
        logo = self.cover_manager.load_logo(game)
        if logo:
            self.game_detail.set_logo(logo)

    def _on_change_art(self, game: Game):
        """Open art picker dialog for a game."""
        dialog = CoverPickerDialog(game, self)
        dialog.hero_selected.connect(lambda pixmap: self._on_hero_changed(game, pixmap))
        dialog.icon_selected.connect(lambda pixmap: self._on_icon_changed(game, pixmap))
        dialog.logo_selected.connect(lambda pixmap: self._on_logo_changed(game, pixmap))
        dialog.exec()

    def _on_hero_changed(self, game: Game, pixmap: QPixmap):
        """Handle hero selection from picker."""
        self.cover_manager.set_cover(game, pixmap)
        if (self.game_detail.current_game and
            self.game_detail.current_game.id == game.id):
            self.game_detail.set_hero(pixmap)

    def _on_icon_changed(self, game: Game, pixmap: QPixmap):
        """Handle icon selection from picker."""
        self.cover_manager.set_icon(game, pixmap)
        self.sidebar.set_game_icon(game.id, pixmap)

    def _on_logo_changed(self, game: Game, pixmap: QPixmap):
        """Handle logo selection from picker."""
        self.cover_manager.set_logo(game, pixmap)
        if (self.game_detail.current_game and
            self.game_detail.current_game.id == game.id):
            self.game_detail.set_logo(pixmap)

    def closeEvent(self, event):
        """Clean up on close."""
        self.cover_manager.stop()
        self.db.close()
        super().closeEvent(event)
