"""Main application window."""

import logging
from datetime import datetime

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QMainWindow, QWidget, QHBoxLayout, QSplitter, QMessageBox

from library import Game, get_all_games
from play.config import has_config
from saves.nextcloud import StatusPoller as NextcloudPoller, SyncStatus, is_available as nextcloud_available

from .theme import DARK_THEME
from .interface import ArtService, SavesService, PlayService
from .widgets import Sidebar, GameDetail, LudusaviStatus
from .widgets.dialog import ArtPickerDialog, SetupDialog
from .input import NavigationManager, FocusPanel

log = logging.getLogger("ui.window")


class MainWindow(QMainWindow):
    """Main application window."""

    _nextcloud_status_changed = pyqtSignal(SyncStatus)

    def __init__(self):
        super().__init__()
        log.info("Initializing main window")

        # Services
        self.art_service = ArtService(self)
        self.saves_service = SavesService(self)
        self.play_service = PlayService(self)
        self.navigation = NavigationManager(self)

        # State
        self.games: list[Game] = []
        self._selected_game: Game | None = None
        self._controller_scrolling = False
        self._nextcloud_poller: NextcloudPoller | None = None

        self._setup_window()
        self._setup_ui()
        self._connect_signals()
        self._load_games()
        self._start_services()

        log.info("Main window initialized")

    def _setup_window(self):
        self.setWindowTitle("Video Games Interface")
        self.setMinimumSize(1200, 700)
        self.resize(1400, 900)
        self.setStyleSheet(DARK_THEME)

    def _setup_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        layout.addWidget(self.splitter)

        self.sidebar = Sidebar()
        self.splitter.addWidget(self.sidebar)

        self.game_detail = GameDetail()
        self.splitter.addWidget(self.game_detail)

        self.splitter.setSizes([250, 950])
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setCollapsible(0, False)  # Prevent sidebar from being fully hidden

    def _load_games(self):
        self.games = get_all_games()
        self.games.sort(key=lambda g: (-g.source_count, g.title.lower()))
        self.sidebar.set_games(self.games)

        # Mark configured games
        configured = {g.normalized_title for g in self.games if has_config(g.normalized_title)}
        self.sidebar.set_configured_games(configured)

        if self.games:
            self.sidebar.select_game(self.games[0])
            self._on_game_selected(self.games[0])

        log.info(f"Loaded {len(self.games)} games")

    def _connect_signals(self):
        # Sidebar
        self.sidebar.game_selected.connect(self._on_game_selected)
        self.sidebar.visible_games_changed.connect(self._on_visible_games)
        self.sidebar.sync_requested.connect(self._on_sync_requested)

        # Detail panel
        self.game_detail.play_requested.connect(self._on_play)
        self.game_detail.setup_requested.connect(self._on_setup)
        self.game_detail.change_cover_requested.connect(self._on_change_cover)
        self.game_detail.ludusavi_indicator.retry_requested.connect(self._on_retry_backup)

        # Art service
        self.art_service.hero_loaded.connect(self._on_hero_loaded)
        self.art_service.icon_loaded.connect(self._on_icon_loaded)
        self.art_service.logo_loaded.connect(self._on_logo_loaded)

        # Play service
        self.play_service.game_started.connect(self._on_game_started)
        self.play_service.game_stopped.connect(self._on_game_stopped)
        self.play_service.launch_error.connect(self._on_launch_error)

        # Saves service
        self.saves_service.backup_finished.connect(self._on_backup_finished)
        self.saves_service.restore_finished.connect(self._on_restore_finished)

        # Navigation
        self.navigation.back_pressed.connect(lambda: self.navigation.set_focus(FocusPanel.SIDEBAR))
        self.navigation.start_pressed.connect(self._on_start_pressed)
        self.navigation.focus_changed.connect(self._on_focus_changed)
        self.navigation.scrolling_started.connect(lambda: setattr(self, '_controller_scrolling', True))
        self.navigation.direction_released.connect(self._on_direction_released)

    def _start_services(self):
        self.navigation.set_sidebar_list(self.sidebar.game_list)
        self.navigation.set_detail_panel(self.game_detail)
        self.navigation.start()

        # Start Nextcloud status polling
        if nextcloud_available():
            from pathlib import Path
            sync_folder = str(Path.home() / "cloud")
            self._nextcloud_status_changed.connect(self.sidebar.set_nextcloud_status)
            self._nextcloud_poller = NextcloudPoller(sync_folder, self._nextcloud_status_changed.emit)
            self._nextcloud_poller.start()

        # Load initial icons
        for game in self.games[:30]:
            self.art_service.load_icon(game.id, game.title, game.normalized_title)

    # --- Game Selection ---

    def _on_game_selected(self, game: Game):
        self._selected_game = game
        if not self._controller_scrolling:
            self._load_game_detail(game)

    def _on_direction_released(self):
        self._controller_scrolling = False
        if self._selected_game:
            self._load_game_detail(self._selected_game)

    def _load_game_detail(self, game: Game):
        self.game_detail.set_game(game)
        self.game_detail.set_game_configured(has_config(game.normalized_title))

        # Load art
        self.art_service.load_hero(game.id, game.title, game.normalized_title)
        self.art_service.load_logo(game.id, game.title, game.normalized_title)

        # Check save status
        if self.saves_service.is_available:
            has_changes = self.saves_service.check_local_changes(game.title)
            status = LudusaviStatus.LOCAL_NEWER if has_changes else LudusaviStatus.SYNCED
        else:
            status = LudusaviStatus.NO_BACKUP
        self.game_detail.set_ludusavi_status(status)

    # --- Art ---

    def _on_hero_loaded(self, game_id: int, pixmap: QPixmap):
        if self._selected_game and self._selected_game.id == game_id:
            self.game_detail.set_hero(pixmap)

    def _on_icon_loaded(self, game_id: int, pixmap: QPixmap):
        self.sidebar.set_game_icon(game_id, pixmap)

    def _on_logo_loaded(self, game_id: int, pixmap: QPixmap):
        if self._selected_game and self._selected_game.id == game_id:
            self.game_detail.set_logo(pixmap)

    def _on_visible_games(self, games: list[Game]):
        for game in games:
            self.art_service.load_icon(game.id, game.title, game.normalized_title)

    def _on_change_cover(self, game: Game):
        dialog = ArtPickerDialog(game, self)
        dialog.hero_selected.connect(lambda p: self._on_hero_changed(game.id, p))
        dialog.icon_selected.connect(lambda p: self._on_icon_changed(game.id, p))
        dialog.logo_selected.connect(lambda p: self._on_logo_changed(game.id, p))
        dialog.exec()

    def _on_hero_changed(self, game_id: int, pixmap: QPixmap):
        self.art_service.update_hero(game_id, pixmap)
        if self._selected_game and self._selected_game.id == game_id:
            self.game_detail.set_hero(pixmap)

    def _on_icon_changed(self, game_id: int, pixmap: QPixmap):
        self.art_service.update_icon(game_id, pixmap)
        self.sidebar.set_game_icon(game_id, pixmap)

    def _on_logo_changed(self, game_id: int, pixmap: QPixmap):
        self.art_service.update_logo(game_id, pixmap)
        if self._selected_game and self._selected_game.id == game_id:
            self.game_detail.set_logo(pixmap)

    # --- Play ---

    def _on_play(self, game: Game):
        self.play_service.launch(game.title, game.normalized_title)

    def _on_setup(self, game: Game):
        dialog = SetupDialog(game, self)
        dialog.config_saved.connect(self._on_config_saved)
        dialog.exec()

    def _on_config_saved(self, normalized_title: str, config):
        is_configured = config is not None
        self.sidebar.set_game_configured(normalized_title, is_configured)
        if self._selected_game and self._selected_game.normalized_title == normalized_title:
            self.game_detail.set_game_configured(is_configured)

    def _on_start_pressed(self):
        if self._selected_game:
            if has_config(self._selected_game.normalized_title):
                self._on_play(self._selected_game)
            else:
                self._on_setup(self._selected_game)

    def _on_game_started(self, title: str):
        log.info(f"Game started: {title}")

    def _on_game_stopped(self, title: str):
        log.info(f"Game stopped: {title}")
        if self.saves_service.is_available:
            self.saves_service.backup_game_async(title)

    def _on_launch_error(self, title: str, error: str):
        QMessageBox.warning(self, "Launch Error", f"Failed to launch '{title}':\n\n{error}")

    # --- Saves ---

    def _on_sync_requested(self):
        if self._selected_game and self.saves_service.is_available:
            self.game_detail.set_ludusavi_status(LudusaviStatus.BACKING_UP)
            self.saves_service.backup_game_async(self._selected_game.title)
        self.sidebar.set_last_synced(datetime.now().strftime("%H:%M"))

    def _on_retry_backup(self):
        if self._selected_game and self.saves_service.is_available:
            self.game_detail.set_ludusavi_status(LudusaviStatus.BACKING_UP)
            self.saves_service.backup_game_async(self._selected_game.title)

    def _on_backup_finished(self, title: str, result):
        if self._selected_game and self._selected_game.title == title:
            if result.success:
                self.game_detail.set_ludusavi_status(LudusaviStatus.SYNCED)
            else:
                self.game_detail.set_ludusavi_status(LudusaviStatus.FAILED)

    def _on_restore_finished(self, title: str, result):
        if self._selected_game and self._selected_game.title == title:
            if result.success:
                self.game_detail.set_ludusavi_status(LudusaviStatus.SYNCED)
            else:
                self.game_detail.set_ludusavi_status(LudusaviStatus.FAILED)

    # --- Navigation ---

    def _on_focus_changed(self, panel: FocusPanel):
        self.sidebar.set_sidebar_focused(panel == FocusPanel.SIDEBAR)

    # --- Cleanup ---

    def closeEvent(self, event):
        self.navigation.stop()
        if self._nextcloud_poller:
            self._nextcloud_poller.stop()
        self.art_service.cancel_all()
        self.saves_service.cancel_all()
        self.play_service.cleanup()
        super().closeEvent(event)
