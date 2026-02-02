"""Main desktop window for the launcher."""

import logging
import os
import subprocess
from datetime import datetime

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import QMainWindow, QWidget, QHBoxLayout, QSplitter, QApplication

from ...core.database import LauncherDB
from ...core.models import Game
from ...core.cover_art import CoverArtManager
from ...core.navigation import NavigationManager, FocusPanel
from ...core.process import ProcessManager
from ...core.game_config import GameConfigManager
from ...core.game_links import GameLinksManager
from ...core.config import Config
from ...core.nextcloud import NextcloudMonitor
from ...core.save_sessions import SyncState
from ...features import SaveSyncController, GameLaunchController
from ..themes import get_dark_stylesheet
from ..widgets.sidebar import Sidebar
from ..widgets.game_detail import GameDetail
from ..widgets.cover_picker import CoverPickerDialog
from ..widgets.game_setup_dialog import GameSetupDialog
from ..widgets.ludusavi_status import LudusaviStatus
from ..widgets.save_conflict_dialog import SaveConflictDialog

log = logging.getLogger("launcher.main_window")


class DesktopMainWindow(QMainWindow):
    """Main window for desktop mode."""

    def __init__(self):
        super().__init__()
        log.info("Initializing main window")

        # Core services
        self.db = LauncherDB()
        self.config = Config()
        self.cover_manager = CoverArtManager()
        self.game_config_manager = GameConfigManager()
        self.game_links_manager = GameLinksManager()
        self.nextcloud_monitor = NextcloudMonitor(parent=self)
        self.process_manager = ProcessManager(self)
        self.navigation = NavigationManager(self)

        # Controllers
        self.save_sync = SaveSyncController(self.config, parent=self)
        self.game_launch = GameLaunchController(
            self.config,
            self.game_config_manager,
            self.process_manager,
            self.nextcloud_monitor,
            parent=self,
        )

        # State
        self.games: list[Game] = []
        self._selected_game: Game | None = None
        self._pending_game: Game | None = None
        self._controller_scrolling = False
        self._startup_sync_done = False
        self._current_conflict_info = None

        # Setup
        self._setup_window()
        self._setup_ui()
        self._load_games()
        self._connect_signals()
        self._setup_controllers()
        self._start_services()

        log.info("Main window initialized")

    # --- Setup ---

    def _setup_window(self):
        self.setWindowTitle("Game Library")
        self.setMinimumSize(1200, 700)
        self.resize(1400, 900)
        self.setStyleSheet(get_dark_stylesheet())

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
        self.game_detail.set_links_manager(self.game_links_manager)
        self.splitter.addWidget(self.game_detail)

        self.splitter.setSizes([250, 950])
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)

    def _load_games(self):
        self.games = self.db.get_all_games()
        self.games.sort(key=lambda g: (-g.source_count, g.title.lower()))
        self.sidebar.set_games(self.games)

        configured = set(self.game_config_manager.get_all_configured_games())
        self.sidebar.set_configured_games(configured)

        if self.games:
            self.sidebar.select_game(self.games[0])
            self._on_game_selected(self.games[0])

        log.info(f"Loaded {len(self.games)} games")

    def _connect_signals(self):
        # Sidebar
        self.sidebar.game_selected.connect(self._on_game_selected)
        self.sidebar.visible_games_changed.connect(self._on_visible_games_changed)
        self.sidebar.sync_requested.connect(self._on_manual_sync)

        # Detail panel
        self.game_detail.change_cover_requested.connect(self._on_change_art)
        self.game_detail.play_requested.connect(self._on_play_game)
        self.game_detail.setup_requested.connect(self._on_setup_game)
        self.game_detail.ludusavi_indicator.retry_requested.connect(self._on_retry_backup)
        self.game_detail.ludusavi_indicator.conflict_clicked.connect(self._on_conflict_clicked)

        # Cover manager
        self.cover_manager.cover_loaded.connect(self._on_hero_loaded)
        self.cover_manager.icon_loaded.connect(self._on_icon_loaded)
        self.cover_manager.logo_loaded.connect(self._on_logo_loaded)

        # Process manager
        self.process_manager.game_started.connect(self._on_game_started)
        self.process_manager.game_stopped.connect(self._on_game_stopped)
        self.process_manager.ready_to_show.connect(self._on_ready_to_show)

        # Navigation
        self.navigation.back_pressed.connect(lambda: self.navigation.set_focus(FocusPanel.SIDEBAR))
        self.navigation.start_pressed.connect(self._on_nav_start)
        self.navigation.focus_changed.connect(self._on_focus_changed)
        self.navigation.source_filter_prev.connect(self._cycle_source_filter(-1))
        self.navigation.source_filter_next.connect(self._cycle_source_filter(1))
        self.navigation.scrolling_started.connect(lambda: setattr(self, '_controller_scrolling', True))
        self.navigation.direction_released.connect(self._on_direction_released)

        # Nextcloud
        self.nextcloud_monitor.status_changed.connect(
            lambda s: self.sidebar.set_nextcloud_status(s)
        )

    def _setup_controllers(self):
        # Save sync controller
        self.save_sync.status_changed.connect(self._on_sync_status_changed)
        self.save_sync.conflict_detected.connect(self._on_conflict_detected)

        # Game launch controller
        self.game_launch.set_pre_launch_hook(
            lambda title: self.save_sync.mark_needs_backup(title)
        )
        self.game_launch.set_cleanup_hook(self._cleanup_for_exec)

    def _start_services(self):
        self.navigation.set_sidebar_list(self.sidebar.game_list)
        self.navigation.set_detail_panel(self.game_detail)
        self.navigation.start()

        self.nextcloud_monitor.start(poll_interval_ms=1000)
        self.cover_manager.start_sync(self.games)

        self._start_nextcloud_if_gamescope()

    # --- Game Selection ---

    def _on_game_selected(self, game: Game):
        self._selected_game = game
        self._pending_game = game
        if not self._controller_scrolling:
            self._load_game_detail(game)

    def _on_direction_released(self):
        self._controller_scrolling = False
        if self._pending_game:
            self._load_game_detail(self._pending_game)

    def _load_game_detail(self, game: Game):
        self.game_detail.set_game(game)
        self.game_detail.set_game_configured(
            self.game_config_manager.has_config(game.normalized_title)
        )

        # Load art
        hero = self.cover_manager.load_hero(game)
        if hero:
            self.game_detail.set_hero(hero)
        logo = self.cover_manager.load_logo(game)
        if logo:
            self.game_detail.set_logo(logo)

        # Check sync status
        auto_sync = self._startup_sync_done
        self.save_sync.check_status_and_sync(game.title, auto_sync=auto_sync)

    # --- Save Sync Handlers ---

    def _on_sync_status_changed(self, game_title: str, status: LudusaviStatus):
        if self._selected_game and self._selected_game.title == game_title:
            self.game_detail.set_ludusavi_status(status)

    def _on_conflict_detected(self, game_title: str, conflict_info):
        self._current_conflict_info = conflict_info

    def _on_conflict_clicked(self):
        if self._current_conflict_info and self._selected_game:
            self._show_conflict_dialog(self._selected_game.title, self._current_conflict_info)

    def _show_conflict_dialog(self, game_title: str, conflict_info):
        dialog = SaveConflictDialog(game_title, conflict_info, parent=self)
        if dialog.exec() == SaveConflictDialog.DialogCode.Accepted:
            chosen_id = dialog.get_chosen_session_id()
            if chosen_id:
                chose_backup = chosen_id == conflict_info.backup_session.session_id
                if chose_backup:
                    self.save_sync.restore_game(game_title)
                else:
                    self.save_sync.backup_game(game_title)

    def _on_retry_backup(self):
        if self._selected_game:
            self.save_sync.backup_game(self._selected_game.title)

    def _on_manual_sync(self):
        log.info("Manual sync requested")
        result = self.save_sync.run_startup_sync()
        if result.get("conflicts"):
            # Handle conflicts one by one
            for title in result["conflicts"]:
                state, info = self.save_sync.get_sync_state(title)
                if info:
                    self._show_conflict_dialog(title, info)
        self._startup_sync_done = True
        self.sidebar.set_last_synced(datetime.now().strftime("%H:%M"))
        if self._selected_game:
            self.save_sync.check_status_and_sync(self._selected_game.title, auto_sync=False)

    # --- Game Launch ---

    def _on_play_game(self, game: Game):
        # Check for conflicts first
        state, conflict_info = self.save_sync.get_sync_state(game.title)
        if state == SyncState.CONFLICT and conflict_info:
            self._current_conflict_info = conflict_info
            self._show_conflict_dialog(game.title, conflict_info)
            return

        self.game_launch.launch(game.title, game.normalized_title)

    def _on_setup_game(self, game: Game):
        dialog = GameSetupDialog(game, self.game_config_manager, self)
        dialog.config_saved.connect(self._on_game_config_saved)
        dialog.exec()

    def _on_game_config_saved(self, normalized_title: str, config):
        is_configured = config is not None
        self.sidebar.set_game_configured(normalized_title, is_configured)
        if self._selected_game and self._selected_game.normalized_title == normalized_title:
            self.game_detail.set_game_configured(is_configured)

    def _on_nav_start(self):
        if self._selected_game:
            if self.game_config_manager.has_config(self._selected_game.normalized_title):
                self._on_play_game(self._selected_game)
            else:
                self._on_setup_game(self._selected_game)

    # --- Process Events ---

    def _on_game_started(self, title: str):
        log.info(f"Game started: {title}")

    def _on_game_stopped(self, title: str):
        log.info(f"Game stopped: {title}")
        if self.config.ludusavi_auto_backup:
            self.save_sync.backup_game(title)

    def _on_ready_to_show(self):
        self.showNormal()
        self.activateWindow()
        self.raise_()

    # --- Art ---

    def _on_hero_loaded(self, game_id: int, pixmap: QPixmap):
        if self.game_detail.current_game and self.game_detail.current_game.id == game_id:
            self.game_detail.set_hero(pixmap)

    def _on_icon_loaded(self, game_id: int, pixmap: QPixmap):
        self.sidebar.set_game_icon(game_id, pixmap)

    def _on_logo_loaded(self, game_id: int, pixmap: QPixmap):
        if self.game_detail.current_game and self.game_detail.current_game.id == game_id:
            self.game_detail.set_logo(pixmap)

    def _on_visible_games_changed(self, visible_games: list):
        for game in visible_games:
            icon = self.cover_manager.load_icon(game)
            if icon:
                self.sidebar.set_game_icon(game.id, icon)

    def _on_change_art(self, game: Game):
        dialog = CoverPickerDialog(game, self)
        dialog.hero_selected.connect(lambda p: self._set_art(game, "hero", p))
        dialog.icon_selected.connect(lambda p: self._set_art(game, "icon", p))
        dialog.logo_selected.connect(lambda p: self._set_art(game, "logo", p))
        dialog.exec()

    def _set_art(self, game: Game, art_type: str, pixmap: QPixmap):
        if art_type == "hero":
            self.cover_manager.set_cover(game, pixmap)
            if self.game_detail.current_game and self.game_detail.current_game.id == game.id:
                self.game_detail.set_hero(pixmap)
        elif art_type == "icon":
            self.cover_manager.set_icon(game, pixmap)
            self.sidebar.set_game_icon(game.id, pixmap)
        elif art_type == "logo":
            self.cover_manager.set_logo(game, pixmap)
            if self.game_detail.current_game and self.game_detail.current_game.id == game.id:
                self.game_detail.set_logo(pixmap)

    # --- Navigation ---

    def _on_focus_changed(self, panel: FocusPanel):
        self.sidebar.set_sidebar_focused(panel == FocusPanel.SIDEBAR)

    def _cycle_source_filter(self, direction: int):
        def _cycle():
            combo = self.sidebar.source_filter
            new_idx = (combo.currentIndex() + direction) % combo.count()
            combo.setCurrentIndex(new_idx)
        return _cycle

    # --- Startup ---

    def run_startup_restore(self):
        """Run startup sync (called from main.py after window shown)."""
        result = self.save_sync.run_startup_sync()
        self._startup_sync_done = True

        if result.get("conflicts"):
            for title in result["conflicts"]:
                state, info = self.save_sync.get_sync_state(title)
                if info:
                    self._show_conflict_dialog(title, info)

        self.sidebar.set_last_synced(datetime.now().strftime("%H:%M"))
        if self._selected_game:
            self.save_sync.check_status_and_sync(self._selected_game.title, auto_sync=False)

    def has_pending_backup(self) -> bool:
        return self.save_sync.has_pending_backup()

    def run_pending_backup_async(self):
        game_title = self.save_sync.run_pending_backup()
        if game_title:
            self.game_detail.set_ludusavi_status(LudusaviStatus.LOCAL_NEWER)

    # --- Gamescope/Nextcloud ---

    def _is_gamescope(self) -> bool:
        return not os.environ.get("KDE_SESSION_VERSION")

    def _start_nextcloud_if_gamescope(self):
        if not self._is_gamescope():
            return
        result = subprocess.run(["pgrep", "-x", "nextcloud"], capture_output=True)
        if result.returncode != 0:
            log.info("Starting Nextcloud (gamescope mode)")
            subprocess.Popen(["nextcloud", "--background"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _stop_nextcloud_if_gamescope(self):
        if self._is_gamescope():
            subprocess.run(["pkill", "-x", "nextcloud"], capture_output=True)

    # --- Cleanup ---

    def _cleanup_for_exec(self):
        """Cleanup before exec (exit_after_launch mode)."""
        self.navigation.stop()
        self.nextcloud_monitor.stop()
        self.process_manager.cleanup()
        self.cover_manager.stop()
        self.db.close()

    def closeEvent(self, event):
        self.hide()
        self._cleanup_for_exec()
        self._stop_nextcloud_if_gamescope()
        super().closeEvent(event)
