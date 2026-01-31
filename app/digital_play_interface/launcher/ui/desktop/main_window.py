"""Main desktop window for the launcher."""

import logging
import os
import shlex
import sys

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QHBoxLayout, QSplitter, QFrame, QVBoxLayout,
    QApplication,
)

from ...core.database import LauncherDB
from ...core.models import Game
from ...core.cover_art import CoverArtManager
from ...core.navigation import NavigationManager, FocusPanel
from ...core.process import ProcessManager, LaunchConfig
from ...core.game_config import GameConfigManager
from ...core.game_links import GameLinksManager
from ...core.ludusavi import LudusaviManager
from ...core.config import Config
from ...core.nextcloud import NextcloudMonitor
from ...core.save_sessions import SessionManager
from ..themes import get_dark_stylesheet
from ..widgets.sidebar import Sidebar
from ..widgets.game_detail import GameDetail
from ..widgets.cover_picker import CoverPickerDialog
from ..widgets.game_setup_dialog import GameSetupDialog
from ..widgets.ludusavi_progress_dialog import LudusaviProgressDialog, OperationType
from ..widgets.ludusavi_settings_dialog import LudusaviSettingsDialog
from ..widgets.ludusavi_status import LudusaviStatus
from ..widgets.save_conflict_dialog import SaveConflictDialog

log = logging.getLogger("launcher.main_window")


class DesktopMainWindow(QMainWindow):
    """Main window for desktop mode."""

    def __init__(self):
        super().__init__()
        log.info("DesktopMainWindow: initializing")
        self.db = LauncherDB()
        self.games: list[Game] = []
        self.config = Config()
        self.cover_manager = CoverArtManager()
        self.navigation = NavigationManager(self)
        self.process_manager = ProcessManager(self)
        self.game_config_manager = GameConfigManager()
        self.game_links_manager = GameLinksManager()
        self.ludusavi_manager = LudusaviManager(self.config)
        self.session_manager = SessionManager(self.config)
        self.nextcloud_monitor = NextcloudMonitor(parent=self)
        self._selected_game: Game | None = None
        self._pending_game: Game | None = None  # Game waiting for detail load
        self._detail_timer: QTimer | None = None  # Debounce timer for detail panel
        self._controller_scrolling: bool = False  # True when holding a direction
        self._last_backup_game: str | None = None  # Last game that failed backup (for retry)

        self._setup_window()
        self._setup_ui()
        self._load_games()
        self._connect_signals()
        self._setup_navigation()
        self._setup_nextcloud_monitor()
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
        self.game_detail.set_links_manager(self.game_links_manager)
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

        # Set configured games for visual indication
        configured_titles = set(self.game_config_manager.get_all_configured_games())
        self.sidebar.set_configured_games(configured_titles)
        log.info(f"DesktopMainWindow: {len(configured_titles)} games configured")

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
        self.game_detail.play_requested.connect(self._on_play_game)
        self.game_detail.setup_requested.connect(self._on_setup_game)
        self.game_detail.ludusavi_indicator.retry_requested.connect(self._on_ludusavi_retry)

        # Cover manager signals
        self.cover_manager.cover_loaded.connect(self._on_hero_loaded)
        self.cover_manager.icon_loaded.connect(self._on_icon_loaded)
        self.cover_manager.logo_loaded.connect(self._on_logo_loaded)
        self.cover_manager.sync_progress.connect(self._on_sync_progress)
        self.cover_manager.sync_finished.connect(self._on_sync_finished)

        # Start art sync in background
        self.cover_manager.start_sync(self.games)

        # Process manager signals
        self.process_manager.game_started.connect(self._on_game_started)
        self.process_manager.game_stopped.connect(self._on_game_stopped)
        self.process_manager.ready_to_show.connect(self._on_ready_to_show)

        # Navigation signals
        self.navigation.select_pressed.connect(self._on_nav_select)
        self.navigation.back_pressed.connect(self._on_nav_back)
        self.navigation.start_pressed.connect(self._on_nav_start)
        self.navigation.focus_changed.connect(self._on_focus_changed)
        self.navigation.source_filter_prev.connect(self._on_source_filter_prev)
        self.navigation.source_filter_next.connect(self._on_source_filter_next)
        self.navigation.scrolling_started.connect(self._on_scrolling_started)
        self.navigation.direction_released.connect(self._on_direction_released)
        self.navigation.controller_status.connect(self._on_controller_status)

    def _setup_navigation(self):
        """Set up gamepad navigation."""
        self.navigation.set_sidebar_list(self.sidebar.game_list)
        self.navigation.set_detail_panel(self.game_detail)
        self.navigation.start()
        log.info("Navigation manager initialized")

    def _setup_nextcloud_monitor(self):
        """Set up Nextcloud sync status monitoring."""
        self.nextcloud_monitor.status_changed.connect(self._on_nextcloud_status_changed)
        self.nextcloud_monitor.start(poll_interval_ms=1000)  # Poll every 1 second
        log.info("Nextcloud monitor started")

    def _on_nextcloud_status_changed(self, status):
        """Handle Nextcloud status change."""
        self.sidebar.set_nextcloud_status(status)
        log.debug(f"Nextcloud status: {status.name}")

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
        self._selected_game = game
        self._pending_game = game

        # If controller is scrolling, don't load yet - wait for direction release
        if self._controller_scrolling:
            return

        # Mouse click or other selection - load immediately
        self._load_detail_for_pending_game()

    def _on_scrolling_started(self):
        """Handle controller navigation starting."""
        self._controller_scrolling = True

    def _on_direction_released(self):
        """Handle controller direction released - load pending game immediately."""
        self._controller_scrolling = False
        if self._pending_game:
            self._load_detail_for_pending_game()

    def _load_detail_for_pending_game(self):
        """Load detail panel for the pending game (called after debounce)."""
        game = self._pending_game
        if not game:
            return

        log.debug(f"DesktopMainWindow: loading detail for: {game.title}")
        self.game_detail.set_game(game)

        # Update play/setup button state
        is_configured = self.game_config_manager.has_config(game.normalized_title)
        self.game_detail.set_game_configured(is_configured)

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

    # --- Game launching handlers ---

    def _on_play_game(self, game: Game):
        """Handle play button click - launch the game."""
        config = self.game_config_manager.get_config(game.normalized_title)
        if not config:
            log.warning(f"No config for game: {game.title}")
            return

        # Check for save conflicts before launching
        if not self._check_game_conflict(game.title):
            log.info(f"Game launch cancelled due to conflict resolution: {game.title}")
            return

        try:
            command = config.get_launch_command()

            # If exit_after_launch is enabled, exec into the game (frees launcher memory)
            if self.config.exit_after_launch:
                log.info(f"Exec launching game (exit_after_launch): {game.title}")
                log.debug(f"Command: {command}")

                # Clean up before exec (don't quit - we're replacing the process)
                self.navigation.stop()
                self.nextcloud_monitor.stop()
                self.process_manager.cleanup()
                self.cover_manager.stop()
                self.db.close()

                # Flush logs before exec
                logging.shutdown()

                # Create marker file so launcher-loop.sh knows to restart
                marker = "/tmp/game_launcher_restart"
                open(marker, "w").close()

                # Replace this process with the game
                # Use shell to handle complex commands (pipes, env vars, etc.)
                os.execvp("/bin/sh", ["/bin/sh", "-c", command])
                # Never returns - process is replaced

            # Normal mode: spawn game as subprocess
            launch_config = LaunchConfig(command=command)
            if self.process_manager.launch_game(game.title, launch_config):
                log.info(f"Launching game: {game.title}")
        except ValueError as e:
            log.error(f"Failed to launch {game.title}: {e}")

    def _on_setup_game(self, game: Game):
        """Handle setup button click - open setup dialog."""
        dialog = GameSetupDialog(game, self.game_config_manager, self)
        dialog.config_saved.connect(self._on_game_config_saved)
        dialog.exec()

    def _on_game_config_saved(self, normalized_title: str, config):
        """Handle game config saved/removed."""
        is_configured = config is not None

        # Update sidebar to grey/ungrey the game
        self.sidebar.set_game_configured(normalized_title, is_configured)

        # Update play button if this is the currently selected game
        if self._selected_game and self._selected_game.normalized_title == normalized_title:
            self.game_detail.set_game_configured(is_configured)

        # Update Ludusavi config to pick up any new proton prefixes
        if is_configured:
            self.ludusavi_manager.ensure_config()

        log.info(f"Game config {'saved' if is_configured else 'removed'}: {normalized_title}")

    # --- Navigation handlers ---

    def _on_nav_select(self):
        """Handle select/confirm from gamepad."""
        # If in sidebar, this could launch or show detail
        log.debug("Navigation: select pressed")

    def _on_nav_back(self):
        """Handle back from gamepad."""
        # Switch focus to sidebar
        self.navigation.set_focus(FocusPanel.SIDEBAR)

    def _on_nav_start(self):
        """Handle start button - launch selected game."""
        if self._selected_game:
            if self.game_config_manager.has_config(self._selected_game.normalized_title):
                self._on_play_game(self._selected_game)
            else:
                self._on_setup_game(self._selected_game)

    def _on_focus_changed(self, panel: FocusPanel):
        """Handle focus change between panels."""
        log.debug(f"Focus changed to: {panel.name}")
        # Dim sidebar selection when focus is on detail panel
        self.sidebar.set_sidebar_focused(panel == FocusPanel.SIDEBAR)

    def _on_source_filter_prev(self):
        """Cycle to previous source filter (LB)."""
        combo = self.sidebar.source_filter
        current = combo.currentIndex()
        if current > 0:
            combo.setCurrentIndex(current - 1)
        else:
            combo.setCurrentIndex(combo.count() - 1)  # Wrap to end

    def _on_source_filter_next(self):
        """Cycle to next source filter (RB)."""
        combo = self.sidebar.source_filter
        current = combo.currentIndex()
        if current < combo.count() - 1:
            combo.setCurrentIndex(current + 1)
        else:
            combo.setCurrentIndex(0)  # Wrap to beginning

    def _on_controller_status(self, connected: bool, name: str):
        """Handle controller connection status change."""
        if connected:
            log.info(f"Controller connected: {name}")
        else:
            log.info("Controller disconnected")

    # --- Process manager handlers ---

    def _on_game_started(self, title: str):
        """Handle game started."""
        log.info(f"Game started: {title}")
        # Optionally minimize launcher
        # self.showMinimized()

    def _on_game_stopped(self, title: str):
        """Handle game stopped."""
        log.info(f"Game stopped: {title}")
        self._run_auto_backup(title)

    def _run_auto_backup(self, title: str):
        """Run auto-backup for a game and update status indicator."""
        if not self.config.ludusavi_auto_backup:
            return

        log.info(f"Auto-backup triggered for: {title}")
        self.game_detail.set_ludusavi_status(LudusaviStatus.BACKING_UP)

        result = self.ludusavi_manager.backup_game(title)
        if result.success:
            log.info(f"Auto-backup complete for {title}: {result.games_processed} games processed")
            # Create session snapshot for conflict tracking
            session = self.session_manager.create_session(title)
            if session:
                log.info(f"Created session {session.session_id[:8]}... for {title}")
            self.game_detail.set_ludusavi_status(LudusaviStatus.SYNCED)
            self._last_backup_game = None
        else:
            log.warning(f"Auto-backup failed for {title}: {result.error_message}")
            self.game_detail.set_ludusavi_status(LudusaviStatus.FAILED)
            self._last_backup_game = title  # Store for retry

    def _on_ludusavi_retry(self):
        """Handle retry request from Ludusavi indicator."""
        if hasattr(self, '_last_backup_game') and self._last_backup_game:
            self._run_auto_backup(self._last_backup_game)

    def _on_ready_to_show(self):
        """Handle kill combo - show launcher."""
        log.info("Kill combo triggered - showing launcher")
        self.showNormal()
        self.activateWindow()
        self.raise_()

    # --- Ludusavi handlers ---

    def _on_backup_all(self):
        """Handle backup all saves menu action."""
        dialog = LudusaviProgressDialog(
            OperationType.BACKUP_ALL,
            self.ludusavi_manager,
            parent=self,
        )
        dialog.exec()
        result = dialog.get_result()
        if result and result.success:
            log.info(f"Backup all complete: {result.games_processed} games")
        elif result and result.error_message:
            log.warning(f"Backup all failed: {result.error_message}")

    def _on_restore_all(self):
        """Handle restore all saves menu action."""
        dialog = LudusaviProgressDialog(
            OperationType.RESTORE_ALL,
            self.ludusavi_manager,
            parent=self,
        )
        dialog.exec()
        result = dialog.get_result()
        if result and result.success:
            log.info(f"Restore all complete: {result.games_processed} games")
        elif result and result.error_message:
            log.warning(f"Restore all failed: {result.error_message}")

    def _on_ludusavi_settings(self):
        """Handle Ludusavi settings menu action."""
        dialog = LudusaviSettingsDialog(self.config, self)
        dialog.backup_all_requested.connect(self._on_backup_all)
        dialog.restore_all_requested.connect(self._on_restore_all)
        dialog.exec()

    def run_startup_restore(self) -> bool:
        """Run restore on startup if enabled. Returns True if restore was performed."""
        # Set initial Ludusavi status to synced (assume saves are in sync)
        self.game_detail.set_ludusavi_status(LudusaviStatus.SYNCED)

        if not self.config.ludusavi_restore_on_startup:
            log.debug("Startup restore disabled")
            return False

        if not LudusaviManager.is_available():
            log.warning("Ludusavi not available, skipping startup restore")
            return False

        # Check for save conflicts before restoring
        conflicts_resolved = self._check_and_resolve_conflicts()

        log.info("Running startup restore...")
        dialog = LudusaviProgressDialog(
            OperationType.RESTORE_ALL,
            self.ludusavi_manager,
            allow_skip=True,
            parent=self,
        )
        dialog.exec()
        result = dialog.get_result()
        if result and result.success:
            log.info(f"Startup restore complete: {result.games_processed} games")
            self.game_detail.set_ludusavi_status(LudusaviStatus.SYNCED)
            return True
        elif result and result.error_message:
            log.warning(f"Startup restore: {result.error_message}")
        return False

    def _check_and_resolve_conflicts(self) -> int:
        """Check all games for save conflicts and show resolution dialogs.

        Returns the number of conflicts resolved.
        """
        resolved_count = 0
        games_with_backups = self.session_manager.get_games_with_backups()

        for game_title in games_with_backups:
            # Migrate legacy backups if needed
            if not self.session_manager.has_session_tracking(game_title):
                session = self.session_manager.migrate_existing_backup(game_title)
                if session:
                    log.info(f"Migrated legacy backup for {game_title}")

            # Check for conflicts
            conflict = self.session_manager.check_for_conflict(game_title)
            if conflict is None:
                continue

            log.info(f"Save conflict detected for {game_title}")

            # Show conflict resolution dialog
            dialog = SaveConflictDialog(game_title, conflict, parent=self)
            result = dialog.exec()

            if result == SaveConflictDialog.DialogCode.Accepted:
                chosen_id = dialog.get_chosen_session_id()
                if chosen_id:
                    # Determine which was discarded
                    discarded_id = (
                        conflict.backup_session.session_id
                        if chosen_id == conflict.local_session.session_id
                        else conflict.local_session.session_id
                    )
                    # Resolve the conflict
                    self.session_manager.resolve_conflict(game_title, chosen_id, discarded_id)

                    # If user chose backup, restore those files before Ludusavi restore
                    if dialog.chose_backup():
                        self.session_manager.restore_session_files(
                            game_title,
                            conflict.backup_session.session_id
                        )

                    resolved_count += 1
                    log.info(f"Resolved conflict for {game_title}: kept {chosen_id[:8]}...")
            else:
                log.info(f"User cancelled conflict resolution for {game_title}")

        return resolved_count

    def _check_game_conflict(self, game_title: str) -> bool:
        """Check for save conflict for a specific game before launching.

        Returns True if game should launch, False if cancelled.
        """
        # Migrate legacy backup if needed
        if not self.session_manager.has_session_tracking(game_title):
            session = self.session_manager.migrate_existing_backup(game_title)
            if session:
                log.info(f"Migrated legacy backup for {game_title}")

        # Check for conflict
        conflict = self.session_manager.check_for_conflict(game_title)
        if conflict is None:
            return True  # No conflict, proceed with launch

        log.info(f"Save conflict detected for {game_title} before launch")

        # Show conflict resolution dialog
        dialog = SaveConflictDialog(game_title, conflict, parent=self)
        result = dialog.exec()

        if result != SaveConflictDialog.DialogCode.Accepted:
            return False  # User cancelled

        chosen_id = dialog.get_chosen_session_id()
        if not chosen_id:
            return False

        # Determine which was discarded
        discarded_id = (
            conflict.backup_session.session_id
            if chosen_id == conflict.local_session.session_id
            else conflict.local_session.session_id
        )

        # Resolve the conflict
        self.session_manager.resolve_conflict(game_title, chosen_id, discarded_id)

        # If user chose backup, restore those files
        if dialog.chose_backup():
            self.session_manager.restore_session_files(
                game_title,
                conflict.backup_session.session_id
            )
            # Run Ludusavi restore for this game to apply the saves
            restore_result = self.ludusavi_manager.restore_game(game_title)
            if restore_result.success:
                log.info(f"Restored saves for {game_title} from backup session")
            else:
                log.warning(f"Failed to restore saves for {game_title}: {restore_result.error_message}")

        log.info(f"Resolved conflict for {game_title}: kept {chosen_id[:8]}...")
        return True  # Proceed with launch

    def closeEvent(self, event):
        """Clean up on close."""
        # Hide window immediately so user sees instant response
        self.hide()

        if self._detail_timer:
            self._detail_timer.stop()
        self.navigation.stop()
        self.nextcloud_monitor.stop()
        self.process_manager.cleanup()
        self.cover_manager.stop()
        self.db.close()
        super().closeEvent(event)
