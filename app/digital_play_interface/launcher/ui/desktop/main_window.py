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
from ...core.save_sessions import SessionManager, SyncState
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
        self._current_conflict_game: Game | None = None  # Game with active conflict
        self._current_conflict_info = None  # ConflictInfo for active conflict
        self._pending_conflict = None  # Context for async conflict resolution
        self._skip_next_auto_restore = False  # Skip restore after startup (prevents double-restore)
        self._startup_sync_done = False  # Defer auto-actions until startup sync completes

        self._setup_window()
        self._setup_ui()
        self._load_games()
        self._connect_signals()
        self._setup_navigation()
        self._setup_nextcloud_monitor()
        self._start_nextcloud_if_gamescope()
        log.info("DesktopMainWindow: initialization complete")

    def _is_gamescope(self) -> bool:
        """Check if running under gamescope (not KDE)."""
        # If KDE_SESSION_VERSION is set, we're in KDE desktop
        # If not set, assume gamescope/Steam Deck session
        return not os.environ.get("KDE_SESSION_VERSION")

    def _start_nextcloud_if_gamescope(self):
        """Start Nextcloud client if running under gamescope."""
        if not self._is_gamescope():
            return

        import subprocess
        # Check if already running
        result = subprocess.run(["pgrep", "-x", "nextcloud"], capture_output=True)
        if result.returncode == 0:
            log.info("Nextcloud already running")
            return

        log.info("Starting Nextcloud (gamescope mode)")
        subprocess.Popen(
            ["nextcloud", "--background"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _stop_nextcloud_if_gamescope(self):
        """Stop Nextcloud client if running under gamescope."""
        if not self._is_gamescope():
            return

        import subprocess
        log.info("Stopping Nextcloud (gamescope mode)")
        subprocess.run(["pkill", "-x", "nextcloud"], capture_output=True)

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
        self.sidebar.sync_requested.connect(self._on_manual_sync)

        # Detail panel signals
        self.game_detail.change_cover_requested.connect(self._on_change_art)
        self.game_detail.play_requested.connect(self._on_play_game)
        self.game_detail.setup_requested.connect(self._on_setup_game)
        self.game_detail.ludusavi_indicator.retry_requested.connect(self._on_ludusavi_retry)
        self.game_detail.ludusavi_indicator.conflict_clicked.connect(self._on_conflict_clicked)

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

        # Check Ludusavi backup status for this game
        self._update_ludusavi_status_for_game(game)

    def _update_ludusavi_status_for_game(self, game: Game):
        """Update Ludusavi status indicator based on game's backup status.

        Handles sync state detection and triggers auto-restore/backup/conflict dialog.
        First checks for local changes, then combines with session state to determine action.
        """
        if not LudusaviManager.is_available():
            self.game_detail.set_ludusavi_status(LudusaviStatus.NO_BACKUP)
            return

        # Store current game for conflict handling
        self._current_conflict_game = game

        # Check sync state using session tracking (but don't act yet)
        sync_state, conflict_info = self.session_manager.get_sync_state(game.title)
        log.debug(f"Sync state for {game.title}: {sync_state.name}")

        # If already a session conflict, show it immediately
        if sync_state == SyncState.CONFLICT:
            self.game_detail.set_ludusavi_status(LudusaviStatus.CONFLICT)
            self._current_conflict_info = conflict_info
            return

        # Capture and clear the skip flag (prevents double-restore after startup)
        skip_restore = self._skip_next_auto_restore
        self._skip_next_auto_restore = False

        # Defer auto-actions until startup sync completes (just show status)
        defer_actions = not self._startup_sync_done

        # Handle sync states - no async check needed, flag file tells us everything
        if sync_state == SyncState.NO_BACKUP:
            self.game_detail.set_ludusavi_status(LudusaviStatus.NO_BACKUP)
        elif sync_state == SyncState.LOCAL_AHEAD:
            # Local has changes that need backup
            self.game_detail.set_ludusavi_status(LudusaviStatus.LOCAL_NEWER)
            if not defer_actions:
                log.info(f"Local ahead for {game.title}, backing up...")
                QTimer.singleShot(500, lambda: self._auto_backup_game_async(game))
        elif sync_state == SyncState.BACKUP_AHEAD:
            # Backup is ahead, need to restore
            if skip_restore:
                log.debug(f"Skipping auto-restore for {game.title} (already restored at startup)")
                self.game_detail.set_ludusavi_status(LudusaviStatus.SYNCED)
            elif defer_actions:
                self.game_detail.set_ludusavi_status(LudusaviStatus.BACKUP_NEWER)
            else:
                log.info(f"Backup ahead for {game.title}, restoring...")
                self.game_detail.set_ludusavi_status(LudusaviStatus.BACKUP_NEWER)
                QTimer.singleShot(1500, lambda: self._auto_restore_game(game))
        else:
            # SYNCED
            self.game_detail.set_ludusavi_status(LudusaviStatus.SYNCED)

    def _create_local_vs_backup_conflict(self, game_title: str):
        """Create a ConflictInfo for local changes vs backup ahead scenario."""
        from ..core.save_sessions import ConflictInfo, SaveSession
        import time

        # Get the backup session info
        backup_session_id = self.session_manager.get_backup_session_id(game_title)
        backup_session = None
        if backup_session_id:
            tree = self.session_manager._load_merged_session_history(game_title)
            if tree:
                backup_session = tree.get_session(backup_session_id)

        # Create a virtual "local" session representing unsaved local changes
        local_session = SaveSession(
            session_id="local_unsaved",
            timestamp=time.time(),
            machine_id=self.session_manager._machine_id,
            machine_name=self.session_manager._machine_name,
            parent_session_id=None,
        )

        return ConflictInfo(
            local_session=local_session,
            backup_session=backup_session,
            common_ancestor_id=None,
            common_ancestor=None,
        )

    def _auto_backup_game_async(self, game: Game):
        """Auto-backup a game when local saves are ahead (runs in background thread)."""
        # Only proceed if still viewing this game
        if not self._selected_game or self._selected_game.title != game.title:
            return

        self.game_detail.set_ludusavi_status(LudusaviStatus.BACKING_UP)

        from ..widgets.ludusavi_progress_dialog import LudusaviWorker, OperationType
        self._auto_backup_worker = LudusaviWorker(
            self.ludusavi_manager,
            OperationType.BACKUP_GAME,
            game.title
        )
        self._auto_backup_worker.finished.connect(
            lambda result: self._on_auto_backup_game_finished(game, result)
        )
        self._auto_backup_worker.start()

    def _on_auto_backup_game_finished(self, game: Game, result):
        """Handle auto-backup completion."""
        self._auto_backup_worker = None

        if result.success:
            # Create session snapshot
            session = self.session_manager.create_session(game.title)
            if session:
                log.info(f"Auto-backup complete, created session {session.session_id[:8]}... for {game.title}")
            QTimer.singleShot(1000, lambda: self._set_status_if_selected(game.title, LudusaviStatus.SYNCED))
        else:
            log.error(f"Auto-backup failed for {game.title}: {result.error_message}")
            self._set_status_if_selected(game.title, LudusaviStatus.FAILED)

    def _auto_restore_game(self, game: Game):
        """Auto-restore a game when backup is ahead (runs in background thread)."""
        log.info(f"Auto-restoring newer backup for {game.title}")

        # Get the backup session ID to restore
        backup_session_id = self.session_manager.get_backup_session_id(game.title)
        if not backup_session_id:
            log.warning(f"Could not find backup session for {game.title}")
            self._set_status_if_selected(game.title, LudusaviStatus.SYNCED)
            return

        # Restore session files to main backup location (this is fast, file copy)
        if not self.session_manager.restore_session_files(game.title, backup_session_id):
            log.warning(f"Failed to restore session files for {game.title}")
            self._set_status_if_selected(game.title, LudusaviStatus.FAILED)
            return

        # Show RESTORING status (only if still viewing this game)
        self._set_status_if_selected(game.title, LudusaviStatus.RESTORING)

        # Run Ludusavi restore in background thread
        from ..widgets.ludusavi_progress_dialog import LudusaviWorker, OperationType
        self._restore_worker = LudusaviWorker(
            self.ludusavi_manager,
            OperationType.RESTORE_GAME,
            game.title
        )
        self._restore_worker.finished.connect(
            lambda result: self._on_auto_restore_finished(game, backup_session_id, result)
        )
        self._restore_worker.start()

    def _on_auto_restore_finished(self, game: Game, backup_session_id: str, result):
        """Handle auto-restore completion."""
        if result.success:
            # Update local session pointer to match backup
            self.session_manager.update_local_session_to(game.title, backup_session_id)
            log.info(f"Auto-restore complete for {game.title}")
            # Show RESTORING for at least 1s total, then SYNCED (only if still viewing this game)
            QTimer.singleShot(1000, lambda: self._set_status_if_selected(game.title, LudusaviStatus.SYNCED))
        else:
            log.error(f"Auto-restore failed for {game.title}: {result.error_message}")
            self._set_status_if_selected(game.title, LudusaviStatus.FAILED)

        # Clean up worker reference
        self._restore_worker = None

    def _resolve_conflict_async(self, game_title: str, conflict, on_complete: callable = None):
        """Resolve conflict with smooth animation. Calls on_complete(success) when done.

        Args:
            game_title: The game title
            conflict: ConflictInfo object
            on_complete: Optional callback called with True/False when resolution finishes
        """
        dialog = SaveConflictDialog(game_title, conflict, parent=self)
        if dialog.exec() != SaveConflictDialog.DialogCode.Accepted:
            if on_complete:
                on_complete(False)
            return

        chosen_id = dialog.get_chosen_session_id()
        if not chosen_id:
            if on_complete:
                on_complete(False)
            return

        chose_backup = chosen_id == conflict.backup_session.session_id
        discarded_id = conflict.local_session.session_id if chose_backup else conflict.backup_session.session_id

        log.info(f"Resolving conflict for {game_title}: chose {'backup' if chose_backup else 'local'}")

        # Store context for completion handler
        self._pending_conflict = {
            'game_title': game_title,
            'chosen_id': chosen_id,
            'discarded_id': discarded_id,
            'chose_backup': chose_backup,
            'on_complete': on_complete,
        }

        # Start async worker with smooth animation
        from ..widgets.ludusavi_progress_dialog import LudusaviWorker, OperationType
        if chose_backup:
            self.game_detail.set_ludusavi_status(LudusaviStatus.RESTORING)
            worker = LudusaviWorker(
                self.ludusavi_manager,
                OperationType.RESTORE_GAME,
                game_title,
                pre_operation=lambda: self.session_manager.restore_session_files(game_title, chosen_id)
            )
        else:
            self.game_detail.set_ludusavi_status(LudusaviStatus.BACKING_UP)
            worker = LudusaviWorker(
                self.ludusavi_manager,
                OperationType.BACKUP_GAME,
                game_title
            )

        worker.finished.connect(self._on_conflict_worker_finished)
        self._conflict_worker = worker
        worker.start()

    def _on_conflict_worker_finished(self, result):
        """Handle async conflict resolution completion."""
        info = self._pending_conflict
        self._pending_conflict = None
        self._conflict_worker = None

        game_title = info['game_title']
        chosen_id = info['chosen_id']
        discarded_id = info['discarded_id']
        chose_backup = info['chose_backup']
        on_complete = info['on_complete']

        if result.success:
            self.session_manager.resolve_conflict(game_title, chosen_id, discarded_id)
            if not chose_backup:
                self.session_manager.create_session(game_title)
            log.info(f"Conflict resolution complete for {game_title}")
            # Show status for a bit longer, then SYNCED
            QTimer.singleShot(1000, lambda: self._finish_conflict_resolution(game_title, on_complete, True))
        else:
            log.error(f"Conflict resolution failed for {game_title}: {result.error_message}")
            self._set_status_if_selected(game_title, LudusaviStatus.FAILED)
            if on_complete:
                on_complete(False)

    def _finish_conflict_resolution(self, game_title: str, on_complete: callable, success: bool):
        """Finish conflict resolution - show SYNCED and call completion callback."""
        self._set_status_if_selected(game_title, LudusaviStatus.SYNCED)
        if on_complete:
            on_complete(success)

    def _on_conflict_clicked(self):
        """Handle click on conflict status indicator."""
        if self._current_conflict_info and self._current_conflict_game:
            self._resolve_conflict_async(
                self._current_conflict_game.title,
                self._current_conflict_info
            )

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

        # Migrate legacy backup if needed
        if not self.session_manager.has_session_tracking(game.title):
            session = self.session_manager.migrate_existing_backup(game.title)
            if session:
                log.info(f"Migrated legacy backup for {game.title}")

        # Check for save conflicts before launching
        conflict = self.session_manager.check_for_conflict(game.title)
        if conflict:
            log.info(f"Save conflict detected for {game.title} before launch")
            self._current_conflict_info = conflict
            self._current_conflict_game = game
            self._resolve_conflict_async(
                game.title,
                conflict,
                on_complete=lambda success: self._launch_game_internal(game) if success else None
            )
            return

        # No conflict, launch directly
        self._launch_game_internal(game)

    def _launch_game_internal(self, game: Game):
        """Actually launch the game (after any conflict resolution)."""
        config = self.game_config_manager.get_config(game.normalized_title)
        if not config:
            return

        # Mark game as needing backup (creates flag file)
        self.session_manager.set_needs_backup(game.title)

        # Wait for Nextcloud to sync the flag (if online)
        self._wait_for_nextcloud_sync_then_launch(game, config)

    def _wait_for_nextcloud_sync_then_launch(self, game: Game, config):
        """Wait for Nextcloud to sync, then launch the game."""
        from ...core.nextcloud import NextcloudStatus

        # Check if Nextcloud is online
        if self.nextcloud_monitor.status not in (NextcloudStatus.OK, NextcloudStatus.SYNC):
            # Nextcloud offline - proceed without waiting
            log.info("Nextcloud offline, launching without sync wait")
            self._do_launch_game(game, config)
            return

        # If already syncing, wait for it to finish; otherwise trigger a check
        if self.nextcloud_monitor.status == NextcloudStatus.OK:
            # Wait briefly for sync to start (file was just created)
            QTimer.singleShot(500, lambda: self._check_nextcloud_sync_and_launch(game, config, 0))
        else:
            # Already syncing, wait for completion
            self._check_nextcloud_sync_and_launch(game, config, 0)

    def _check_nextcloud_sync_and_launch(self, game: Game, config, attempts: int):
        """Check Nextcloud status and launch when synced (or timeout)."""
        from ...core.nextcloud import NextcloudStatus

        max_attempts = 10  # 5 seconds total (500ms * 10)

        if self.nextcloud_monitor.status == NextcloudStatus.OK:
            # Sync complete (or was already synced)
            log.info("Nextcloud synced, launching game")
            self._do_launch_game(game, config)
        elif attempts >= max_attempts:
            # Timeout - launch anyway
            log.warning("Nextcloud sync timeout, launching anyway")
            self._do_launch_game(game, config)
        else:
            # Still syncing, check again
            QTimer.singleShot(500, lambda: self._check_nextcloud_sync_and_launch(game, config, attempts + 1))

    def _do_launch_game(self, game: Game, config):
        """Actually launch the game process."""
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

                # Save game title for backup on next launcher start
                from ...core.config import get_config_dir
                pending_backup_file = get_config_dir() / "pending_backup_game.txt"
                pending_backup_file.write_text(game.title)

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

        # Run backup in background thread
        from ..widgets.ludusavi_progress_dialog import LudusaviWorker, OperationType
        self._backup_worker = LudusaviWorker(
            self.ludusavi_manager,
            OperationType.BACKUP_GAME,
            title
        )
        self._backup_worker.finished.connect(
            lambda result: self._on_auto_backup_finished(title, result)
        )
        self._backup_worker.start()

    def _on_auto_backup_finished(self, title: str, result):
        """Handle auto-backup completion."""
        if result.success:
            log.info(f"Auto-backup complete for {title}: {result.games_processed} games processed")
            # Create session snapshot for conflict tracking
            session = self.session_manager.create_session(title)
            if session:
                log.info(f"Created session {session.session_id[:8]}... for {title}")
            # Clear the needs_backup flag since backup succeeded
            self.session_manager.clear_needs_backup(title)
            # Show BACKING_UP for at least 1s total, then SYNCED (only if still viewing this game)
            QTimer.singleShot(1000, lambda: self._set_status_if_selected(title, LudusaviStatus.SYNCED))
            self._last_backup_game = None
        else:
            log.warning(f"Auto-backup failed for {title}: {result.error_message}")
            self._set_status_if_selected(title, LudusaviStatus.FAILED)
            self._last_backup_game = title  # Store for retry

        # Clean up worker reference
        self._backup_worker = None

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

    def has_pending_backup(self) -> bool:
        """Check if there's a pending backup from exit_after_launch mode."""
        from ...core.config import get_config_dir
        pending_backup_file = get_config_dir() / "pending_backup_game.txt"
        return pending_backup_file.exists()

    def run_pending_backup_async(self):
        """Run pending backup asynchronously with visible status indicator.

        Called after window is shown for post-game restarts.
        """
        from ...core.config import get_config_dir
        pending_backup_file = get_config_dir() / "pending_backup_game.txt"

        if not pending_backup_file.exists():
            return

        game_title = pending_backup_file.read_text().strip()
        pending_backup_file.unlink()  # Delete the file

        if not game_title:
            return

        log.info(f"Found pending backup for: {game_title}")

        if not LudusaviManager.is_available():
            log.warning("Ludusavi not available, skipping pending backup")
            return

        if not self.config.ludusavi_auto_backup:
            log.debug("Auto-backup disabled, skipping pending backup")
            return

        # Show LOCAL_NEWER first (local saves are ahead after playing)
        self.game_detail.set_ludusavi_status(LudusaviStatus.LOCAL_NEWER)
        self._pending_backup_title = game_title

        # After 1s, start the backup
        QTimer.singleShot(1000, self._start_pending_backup)

    def _start_pending_backup(self):
        """Start the actual backup after showing LOCAL_NEWER."""
        title = getattr(self, '_pending_backup_title', None)
        if not title:
            return

        # Only show BACKING_UP if still viewing this game
        if self._selected_game and self._selected_game.title == title:
            self.game_detail.set_ludusavi_status(LudusaviStatus.BACKING_UP)

        # Run backup in background thread
        from ..widgets.ludusavi_progress_dialog import LudusaviWorker, OperationType
        self._backup_worker = LudusaviWorker(
            self.ludusavi_manager,
            OperationType.BACKUP_GAME,
            title
        )
        self._backup_worker.finished.connect(self._on_pending_backup_finished)
        self._backup_worker.start()

    def _on_pending_backup_finished(self, result):
        """Handle pending backup completion."""
        title = getattr(self, '_pending_backup_title', 'Unknown')
        if result.success:
            # Create session snapshot
            session = self.session_manager.create_session(title)
            if session:
                log.info(f"Created session {session.session_id[:8]}... for {title}")
            log.info(f"Pending backup complete for {title}")
            # Show BACKING_UP for at least 1s total, then SYNCED (only if still viewing this game)
            QTimer.singleShot(1000, lambda: self._set_status_if_selected(title, LudusaviStatus.SYNCED))
        else:
            log.error(f"Pending backup failed for {title}: {result.error_message}")
            self._set_status_if_selected(title, LudusaviStatus.FAILED)

        # Clean up
        self._backup_worker = None
        self._pending_backup_title = None

    def _set_status_if_selected(self, game_title: str, status: LudusaviStatus):
        """Set Ludusavi status only if the given game is still selected."""
        if self._selected_game and self._selected_game.title == game_title:
            self.game_detail.set_ludusavi_status(status)

    def run_startup_restore(self) -> bool:
        """Run sync on startup if enabled. Returns True if sync was performed."""
        if not self.config.ludusavi_restore_on_startup:
            log.debug("Startup sync disabled")
            self._startup_sync_done = True
            self._refresh_selected_game_status()
            return False

        if not LudusaviManager.is_available():
            log.warning("Ludusavi not available, skipping startup sync")
            self._startup_sync_done = True
            self._refresh_selected_game_status()
            return False

        # Categorize all games by sync state
        local_ahead_games = []
        backup_ahead_games = []
        conflicted_games = []

        games_with_backups = self.session_manager.get_games_with_backups()
        for game_title in games_with_backups:
            sync_state, _ = self.session_manager.get_sync_state(game_title)
            if sync_state == SyncState.LOCAL_AHEAD:
                local_ahead_games.append(game_title)
            elif sync_state == SyncState.BACKUP_AHEAD:
                backup_ahead_games.append(game_title)
            elif sync_state == SyncState.CONFLICT:
                conflicted_games.append(game_title)

        log.info(f"Startup sync: {len(local_ahead_games)} to backup, {len(backup_ahead_games)} to restore, {len(conflicted_games)} conflicts")

        # Backup LOCAL_AHEAD games
        for game_title in local_ahead_games:
            log.info(f"Startup backup for {game_title}")
            result = self.ludusavi_manager.backup_game(game_title)
            if result.success:
                session = self.session_manager.create_session(game_title)
                if session:
                    log.info(f"Created session {session.session_id[:8]}... for {game_title}")
                self.session_manager.clear_needs_backup(game_title)
            else:
                log.warning(f"Startup backup failed for {game_title}: {result.error_message}")

        # Restore BACKUP_AHEAD games
        for game_title in backup_ahead_games:
            backup_session_id = self.session_manager.get_backup_session_id(game_title)
            if backup_session_id:
                # Copy session files to main backup folder
                self.session_manager.restore_session_files(game_title, backup_session_id)

        # Run global Ludusavi restore for all BACKUP_AHEAD games
        if backup_ahead_games:
            log.info(f"Running startup restore for {len(backup_ahead_games)} games...")
            result = self.ludusavi_manager.restore_all(skip_games=conflicted_games + local_ahead_games)
            if result.success:
                log.info(f"Startup restore complete: {result.games_processed} games")
                # Update session pointers for restored games
                for game_title in backup_ahead_games:
                    backup_session_id = self.session_manager.get_backup_session_id(game_title)
                    if backup_session_id:
                        self.session_manager.update_local_session_to(game_title, backup_session_id)
            else:
                log.warning(f"Startup restore failed: {result.error_message}")

        # Mark startup sync as done
        self._startup_sync_done = True

        # Update last synced time
        from datetime import datetime
        self.sidebar.set_last_synced(datetime.now().strftime("%H:%M"))

        # Resolve conflicts via dialogs
        if conflicted_games:
            self._start_startup_conflict_resolution(conflicted_games)
        else:
            # Skip auto actions since startup sync just completed
            self._skip_next_auto_restore = True
            self._refresh_selected_game_status()

        return True

    def _refresh_selected_game_status(self):
        """Refresh Ludusavi status for the currently selected game."""
        if self._selected_game:
            self._update_ludusavi_status_for_game(self._selected_game)

    def _on_manual_sync(self):
        """Handle manual sync button press."""
        log.info("Manual sync requested")
        self.run_startup_restore()

    def _get_conflicted_games(self) -> list[str]:
        """Get list of game titles that have save conflicts."""
        conflicted = []
        games_with_backups = self.session_manager.get_games_with_backups()

        for game_title in games_with_backups:
            # Migrate legacy backups if needed
            if not self.session_manager.has_session_tracking(game_title):
                session = self.session_manager.migrate_existing_backup(game_title)
                if session:
                    log.info(f"Migrated legacy backup for {game_title}")

            # Check for conflicts
            conflict = self.session_manager.check_for_conflict(game_title)
            if conflict is not None:
                conflicted.append(game_title)

        return conflicted

    def _start_startup_conflict_resolution(self, game_titles: list[str]):
        """Start resolving conflicts for multiple games at startup (queue-based async)."""
        self._startup_conflict_queue = list(game_titles)
        self._resolve_next_startup_conflict()

    def _resolve_next_startup_conflict(self):
        """Process the next game in the startup conflict queue."""
        # Check if queue is empty
        if not hasattr(self, '_startup_conflict_queue') or not self._startup_conflict_queue:
            self._startup_conflict_queue = None
            # Skip auto-restore since startup restore/conflicts just completed
            self._skip_next_auto_restore = True
            self._refresh_selected_game_status()
            return

        game_title = self._startup_conflict_queue.pop(0)
        conflict = self.session_manager.check_for_conflict(game_title)
        if conflict is None:
            # No conflict anymore, skip to next
            self._resolve_next_startup_conflict()
            return

        log.info(f"Resolving startup conflict for {game_title}")

        # Find the Game object and navigate to it
        game = None
        for g in self.games:
            if g.title == game_title:
                game = g
                break

        if game:
            self.sidebar.select_game(game)
            self._selected_game = game
            self.game_detail.set_game(game)
            hero = self.cover_manager.load_hero(game)
            if hero:
                self.game_detail.set_hero(hero)
            logo = self.cover_manager.load_logo(game)
            if logo:
                self.game_detail.set_logo(logo)
            QApplication.processEvents()

        self._current_conflict_game = game
        self._current_conflict_info = conflict

        # Resolve with callback to continue queue
        self._resolve_conflict_async(
            game_title,
            conflict,
            on_complete=lambda success: self._resolve_next_startup_conflict()
        )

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
        self._stop_nextcloud_if_gamescope()
        super().closeEvent(event)
