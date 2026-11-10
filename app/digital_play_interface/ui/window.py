"""Main application window."""

import logging
import os
import subprocess
from pathlib import Path

from PyQt6.QtCore import Qt, QEvent, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import QMainWindow, QWidget, QHBoxLayout, QMessageBox

from library import Game, get_all_games
from play.config import (
    has_config, is_installed, install_storages, get_incompatible_games, set_scanned,
    get_install_locations,
)
from play.emulator import (
    is_emulated, is_web_game, unavailable_reason, browser_command, command as emulator_command,
)
from play import scan as install_scan
from save.dropbox import StatusPoller as DropboxPoller, SyncStatus
from save.session import SyncState, ConflictInfo

from .interface import ArtService, SavesService, GameRunner, StorageService
from .widget import Sidebar, GameDetail, HeroBackdrop, LudusaviStatus, FILTER_SEPARATOR_PREFIX
from .widget.frame_pacer import FramePacer
from .widget.blur_overlay import BlurOverlay
from .widget.window_controls import WindowControls, EdgeResizer
from .widget.dialog import ArtPickerDialog, SetupDialog, ConflictDialog, StorageDialog
from .input import NavigationManager, FocusPanel

log = logging.getLogger("ui.window")

LAST_PLAYED_MARKER = Path("/tmp/game_launcher_last_played")
LAST_FOCUSED_MARKER = Path("/tmp/game_launcher_last_focused")

SYNC_STATE_TO_STATUS = {
    SyncState.NO_BACKUP: LudusaviStatus.NO_BACKUP,
    SyncState.SYNCED: LudusaviStatus.SYNCED,
    SyncState.LOCAL_AHEAD: LudusaviStatus.LOCAL_NEWER,
    SyncState.BACKUP_AHEAD: LudusaviStatus.BACKUP_NEWER,
    SyncState.CONFLICT: LudusaviStatus.CONFLICT,
}


class _InstalledScanWorker(QThread):
    """Scan the game content folders on all drives, then is_installed() every game, off the main thread."""

    finished = pyqtSignal(dict)  # installed normalized_title -> storage labels

    def __init__(self, games):
        super().__init__()
        self._games = games

    def run(self):
        try:
            found = install_scan.Matcher(self._games).match_all(install_scan.scan())
            set_scanned(found)
            install_scan.save_cache(found)
            log.info(f"Install scan: {len(found)} games found on disk")
        except Exception as e:
            log.warning(f"Install scan failed, keeping cached result: {e}")
        self.finished.emit(_installed_storages(self._games))


def _installed_storages(games, titles=None) -> dict[str, list[str]]:
    """Installed games -> the storages (play.scan.STORAGES) they're on. Web Browser
    games are always there (no storage). titles: only check these (else all)."""
    installed = {
        g.normalized_title: install_storages(g.normalized_title)
        for g in games
        if (titles is None or g.normalized_title in titles) and is_installed(g.normalized_title)
    }
    installed.update({g.normalized_title: [] for g in games if is_web_game(g)})
    return installed


def _launchable(game) -> bool:
    """The emulator (or browser) to play it is there; Windows games always are."""
    if is_web_game(game):
        return browser_command(game.source) is not None
    if is_emulated(game.system):
        return unavailable_reason(game.system) is None
    return True


class MainWindow(QMainWindow):
    """Main application window."""

    _dropbox_status_changed = pyqtSignal(SyncStatus)

    def __init__(self):
        super().__init__()
        log.info("Initializing main window")

        # Services
        self.art_service = ArtService(self)
        self.saves_service = SavesService(self)
        self.navigation = NavigationManager(self)
        # Games run as child processes; the interface stays open meanwhile
        self.game_runner = GameRunner(self)
        # Install / copy / move / delete Windows games, one job at a time
        self.storage_service = StorageService(self)

        # State
        self.games: list[Game] = []
        self._selected_game: Game | None = None
        self._installed_games: set[str] = set()
        self._dropbox_poller: DropboxPoller | None = None
        self._conflict_info: ConflictInfo | None = None

        self._setup_window()
        self._setup_ui()
        self._connect_signals()
        self._load_games()
        self._start_services()

        log.info("Main window initialized")

    def _setup_window(self):
        self.setWindowTitle("Video Game Interface")
        # No system title bar: window buttons, moving and resizing are built in
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self._edge_resizer = EdgeResizer(self)
        self.setMinimumSize(720, 400)  # Fits a 3x-scaled MacBook (853x533 logical)
        # If running outside a desktop environment (e.g. gamescope), use fullscreen
        if os.environ.get("XDG_CURRENT_DESKTOP", "").upper() != "KDE":
            self.showFullScreen()
        else:
            self.resize(1400, 900)
        # Theme is applied at app level in apply_theme()
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)
        QShortcut(QKeySequence("F11"), self, activated=self._toggle_fullscreen)

    def _toggle_fullscreen(self):
        WS = Qt.WindowState
        if self.isFullScreen():
            # Only the fullscreen flag is dropped; maximized was set on entry, so
            # KWin goes straight to maximized (fills the screen minus the taskbar)
            # without passing through the old windowed geometry.
            self.setWindowState(WS.WindowMaximized)
        else:
            # Maximized underneath fullscreen, so exiting lands in maximized
            self.setWindowState(WS.WindowMaximized | WS.WindowFullScreen)

    def _setup_ui(self):
        # Hero is painted across the full window width, behind sidebar and detail
        central = HeroBackdrop()
        self.hero_backdrop = central
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Sidebar (fixed width, fits the longest game name) | detail. No divider: the
        # sidebar's darkening fades out into the detail panel (see HeroBackdrop)
        self.sidebar = Sidebar()
        layout.addWidget(self.sidebar)

        self.game_detail = GameDetail()
        layout.addWidget(self.game_detail, 1)

        self.game_detail.set_backdrop(self.hero_backdrop)

        # Window buttons (minimize, fullscreen, close) in the top-right corner;
        # also reachable with the d-pad after the detail panel's buttons
        self.window_controls = WindowControls(central)
        self.window_controls.minimize_requested.connect(self.showMinimized)
        self.window_controls.fullscreen_requested.connect(self._toggle_fullscreen)
        self.window_controls.close_requested.connect(self.close)
        for btn in self.window_controls.buttons():
            self.game_detail.add_nav_button(btn, *self.window_controls.styles_for(btn))
        self.window_controls.update_state(self.isFullScreen())
        self.window_controls.place()

        # Fixed framerate while fullscreen (avoids VRR brightness flicker)
        self.frame_pacer = FramePacer(central)
        self._update_frame_pacer()
        self.hero_backdrop.set_scrim_widget(self.sidebar)

    def _load_games(self):
        self.games = get_all_games()
        self.games.sort(key=lambda g: (-g.source_count, g.name.lower()))
        self.sidebar.set_games(self.games)
        self.storage_service.set_games(self.games)

        # Mark configured and incompatible games (instant)
        configured = {g.normalized_title for g in self.games if has_config(g.normalized_title)}
        # incompatible.json, and games.tsv "Windows Steam" games (don't run here)
        incompatible = get_incompatible_games() | {g.normalized_title for g in self.games if g.windows_only}
        self.sidebar.set_incompatible_games(incompatible)
        self.sidebar.set_configured_games(configured)

        # Show last scan's installed games instantly, then rescan drives in the background
        # (HDDs may need to spin up)
        cached = install_scan.load_cache()
        set_scanned(cached)
        self._set_installed_games(_installed_storages(self.games, titles=set(cached)))
        self._installed_worker = _InstalledScanWorker(self.games)
        self._installed_worker.finished.connect(self._set_installed_games)
        self._installed_worker.start()

        if self.games:
            # Restore last focused game, or fall back to first game
            initial_game = self.games[0]
            if LAST_FOCUSED_MARKER.exists():
                try:
                    last_title = LAST_FOCUSED_MARKER.read_text().strip()
                    for game in self.games:
                        if game.normalized_title == last_title:
                            initial_game = game
                            break
                except OSError:
                    pass
            self.sidebar.select_game(initial_game)
            self._on_game_selected(initial_game)

        # Keyboard focus on the game list, not the search box Qt would pick first
        self.sidebar.game_list.setFocus()

        log.info(f"Loaded {len(self.games)} games")

    def _connect_signals(self):
        # Sidebar
        self.sidebar.game_selected.connect(self._on_game_selected)
        self.sidebar.visible_games_changed.connect(self._on_visible_games)

        # Detail panel
        self.game_detail.play_requested.connect(self._on_play)
        self.game_detail.setup_requested.connect(self._on_setup)
        self.game_detail.storage_requested.connect(self._on_storage)
        self.game_detail.change_cover_requested.connect(self._on_change_cover)
        self.game_detail.go_to_game_requested.connect(self._go_to_game)

        # Art service
        self.art_service.hero_loaded.connect(self._on_hero_loaded)
        self.art_service.icon_loaded.connect(self._on_icon_loaded)
        self.art_service.logo_loaded.connect(self._on_logo_loaded)

        # Game runner
        self.game_runner.started.connect(self._on_game_started)
        self.game_runner.finished.connect(self._on_game_finished)

        # Storage jobs
        self.storage_service.started.connect(lambda job: self._refresh_play_button())
        self.storage_service.finished.connect(self._on_storage_job_finished)

        # Saves service
        self.saves_service.backup_finished.connect(self._on_backup_finished)
        self.saves_service.restore_finished.connect(self._on_restore_finished)

        # Navigation
        self.navigation.focus_changed.connect(self._on_focus_changed)
        self.navigation.shoulder_prev.connect(lambda: self._cycle_filter(-1))
        self.navigation.shoulder_next.connect(lambda: self._cycle_filter(1))
        self.navigation.quit_requested.connect(self.close)
        self.navigation.set_scroll_settle_callback(self._on_scroll_settled)

    def _start_services(self):
        """Initialize navigation, Dropbox poller, and startup sync."""
        self.navigation.set_sidebar_list(self.sidebar.game_list)
        self.navigation.set_sidebar(self.sidebar)
        self.navigation.set_detail_panel(self.game_detail)
        self.navigation.start()

        # Start Dropbox status polling (always start — daemon may come up later)
        self._dropbox_status_changed.connect(
            self.game_detail.set_dropbox_status, Qt.ConnectionType.QueuedConnection
        )
        self._dropbox_poller = DropboxPoller(self._dropbox_status_changed.emit)
        self._dropbox_poller.start()

        # Load initial icons
        for game in self.games[:30]:
            self.art_service.load_icon(game.id, game.title, game.normalized_title)

        # Startup save sync
        if self.saves_service.is_available:
            if LAST_PLAYED_MARKER.exists():
                # A game was still running when the interface last closed: back
                # up its saves now
                self._post_game_backup()
            else:
                # Fresh open — restore all saves from backup
                log.info("Fresh launch, restoring all saves")
                self.saves_service.restore_all_async()

    def _post_game_backup(self):
        """Back up the saves of the game in LAST_PLAYED_MARKER (and clear it)."""
        try:
            last_title = LAST_PLAYED_MARKER.read_text().strip()
            LAST_PLAYED_MARKER.unlink()
        except OSError as e:
            log.warning(f"Failed to read last played marker: {e}")
            return
        if last_title and self.saves_service.is_available:
            log.info(f"Post-game backup for '{last_title}'")
            self._set_ludusavi_status(LudusaviStatus.BACKING_UP, last_title)
            self.saves_service.backup_game_async(last_title)

    # --- Ludusavi Status ---

    def _set_ludusavi_status(self, status: LudusaviStatus, game_title: str | None = None):
        """Update indicator and persist to status history if a new entry was added."""
        text = self.game_detail.set_ludusavi_status(status)
        if text and game_title and self.saves_service.is_available and status != LudusaviStatus.NO_BACKUP:
            self.saves_service.append_status_history(game_title, text)

    # --- Game Selection ---

    def _on_game_selected(self, game: Game):
        self._selected_game = game
        if not self.navigation.is_scrolling:
            self._load_game_detail(game)

    def _go_to_game(self, game: Game):
        """Jump to another game's page (Previous/Next Title)."""
        self.sidebar.reveal_game(game)
        self._selected_game = game
        self._load_game_detail(game)

    def _on_scroll_settled(self):
        if self._selected_game:
            self._load_game_detail(self._selected_game)

    def _load_game_detail(self, game: Game):
        """Load art and save status for the selected game."""
        self.game_detail.set_game(game)
        self._refresh_play_button()

        # Load art
        self.art_service.load_hero(game.id, game.title, game.normalized_title)
        self.art_service.load_logo(game.id, game.title, game.normalized_title)

        # Check save status (instant — uses session system, no subprocess)
        self._conflict_info = None
        if self.saves_service.is_available:
            history = self.saves_service.load_status_history(game.title)
            self.game_detail.backup_section.set_history(history)
        else:
            self.game_detail.backup_section.set_history([])

        if self.saves_service.is_available:
            sync_state, conflict_info = self.saves_service.get_sync_state(game.title)
            self._conflict_info = conflict_info
            status = SYNC_STATE_TO_STATUS[sync_state]

            if sync_state == SyncState.BACKUP_AHEAD:
                session_id = self.saves_service.get_backup_session_id(game.title)
                if session_id:
                    self._set_ludusavi_status(LudusaviStatus.RESTORING, game.title)
                    self.saves_service.restore_and_update_session(game.title, session_id)
                    return
        else:
            status = LudusaviStatus.NO_BACKUP

        self._set_ludusavi_status(status, game.title)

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
        self._exec_blurred(dialog)

    def _exec_blurred(self, dialog):
        """Run a (frameless) dialog over a blurred snapshot of the window."""
        overlay = BlurOverlay(self.hero_backdrop, keep_on_top=(self.frame_pacer,))
        try:
            dialog.exec()
        finally:
            overlay.remove()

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

    def _set_installed_games(self, installed: dict[str, list[str]]):
        self._installed_games = set(installed)
        self.sidebar.set_installed_games(installed)
        self._refresh_play_button()

    def _playable(self, game: Game) -> bool:
        return (game.normalized_title in self._installed_games and _launchable(game)
                and not game.windows_only)

    def _refresh_play_button(self):
        """Play: enabled for an installed, launchable game while no game runs;
        a blue Playing for the game being played."""
        game = self._selected_game
        if not game:
            return
        running = self.game_runner.running_title
        # Not while it's being installed / moved / deleted
        storage_busy = self.storage_service.busy_title == game.normalized_title
        self.game_detail.set_game_playable(
            self._playable(game) and running is None and not storage_busy,
            running=running == game.normalized_title,
        )

    def _open_in_browser(self, game: Game):
        """Web Browser game: a Brave tab; the interface stays open."""
        command = browser_command(game.source)
        if command is None:
            QMessageBox.warning(self, "Launch Error", f"Failed to open '{game.name}':\n\nBrave is not installed")
            return
        try:
            subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            QMessageBox.warning(self, "Launch Error", f"Failed to open '{game.name}':\n\n{e}")

    def _on_play(self, game: Game):
        """Launch game, writing markers for post-game backup."""
        if is_web_game(game):
            self._open_in_browser(game)
            return
        command = None
        if is_emulated(game.system):
            # games.tsv System picks the emulator; it plays the scanned content
            command, reason = emulator_command(game.system, get_install_locations(game.normalized_title))
            if command is None:
                QMessageBox.warning(self, "Launch Error", f"Failed to launch '{game.name}':\n\n{reason}")
                return
        elif not has_config(game.normalized_title):
            # Installed but no launch config yet: set it up first
            self._on_setup(game)
            return
        if self._conflict_info and self._selected_game and self._selected_game.normalized_title == game.normalized_title:
            # Local and backed-up saves both changed: pick one before playing. Resolving
            # starts a restore/backup, so Play is pressed again once it's done.
            self._resolve_conflict()
            return
        # Mark dirty + write marker: its saves are backed up once it exits (or, if
        # the interface is closed meanwhile, when it next starts)
        self.saves_service.mark_needs_backup(game.title)
        try:
            LAST_PLAYED_MARKER.write_text(game.title)
        except OSError as e:
            log.warning(f"Failed to write last played marker: {e}")

        error = self.game_runner.start(game.normalized_title, command)
        if error:
            QMessageBox.warning(self, "Launch Error", f"Failed to launch '{game.name}':\n\n{error}")

    def _on_game_started(self, normalized_title: str):
        # The controller is the game's now; nothing to repaint under it
        self.navigation.set_suspended(True)
        self._update_frame_pacer()
        self._refresh_play_button()

    def _on_game_finished(self, normalized_title: str):
        self.navigation.set_suspended(False)
        self._update_frame_pacer()
        self._refresh_play_button()
        self._post_game_backup()
        # Back to the interface (the compositor may not let it take focus)
        self.raise_()
        self.activateWindow()

    def _on_setup(self, game: Game):
        dialog = SetupDialog(game, self)
        dialog.config_saved.connect(self._on_config_saved)
        self._exec_blurred(dialog)

    def _on_storage(self, game: Game):
        dialog = StorageDialog(game, self.storage_service, self)
        self._exec_blurred(dialog)

    def _on_storage_job_finished(self, job, ok: bool, message: str):
        """The service rescanned the drives: show where games are now."""
        self._set_installed_games(_installed_storages(self.games))

    def _on_config_saved(self, normalized_title: str, config):
        is_configured = config is not None
        self.sidebar.set_game_configured(normalized_title, is_configured)
        installed = is_installed(normalized_title)
        self.sidebar.set_game_installed(normalized_title, install_storages(normalized_title) if installed else None)
        if installed:
            self._installed_games.add(normalized_title)
        else:
            self._installed_games.discard(normalized_title)
        if self._selected_game and self._selected_game.normalized_title == normalized_title:
            self._refresh_play_button()

    # --- Saves ---

    def _resolve_conflict(self):
        if not self._selected_game or not self._conflict_info:
            return
        dialog = ConflictDialog(self._selected_game.title, self._conflict_info, self)
        dialog.conflict_resolved.connect(self._on_conflict_resolved)
        dialog.exec()

    def _on_conflict_resolved(self, chosen_id: str, discarded_id: str):
        if not self._selected_game:
            return
        title = self._selected_game.title
        self.saves_service.resolve_conflict(title, chosen_id, discarded_id)

        if chosen_id == self._conflict_info.backup_session.session_id:
            self._set_ludusavi_status(LudusaviStatus.RESTORING, title)
            self.saves_service.restore_and_update_session(title, chosen_id)
        else:
            self._set_ludusavi_status(LudusaviStatus.BACKING_UP, title)
            self.saves_service.backup_game_async(title)

        self._conflict_info = None

    def _on_backup_finished(self, title: str, result):
        if self._selected_game and self._selected_game.title == title:
            if result.success:
                self._set_ludusavi_status(LudusaviStatus.SYNCED, title)
            else:
                self._set_ludusavi_status(LudusaviStatus.FAILED, title)

    def _on_restore_finished(self, title: str, result):
        if self._selected_game and self._selected_game.title == title:
            if result.success:
                self._set_ludusavi_status(LudusaviStatus.SYNCED, title)
            else:
                self._set_ludusavi_status(LudusaviStatus.FAILED, title)

    # --- Navigation ---

    def _on_focus_changed(self, panel: FocusPanel):
        self.sidebar.set_sidebar_focused(panel == FocusPanel.SIDEBAR)

    def _cycle_filter(self, delta: int):
        combo = self.sidebar.source_filter
        idx = combo.currentIndex() + delta
        # Skip separator items
        while 0 <= idx < combo.count():
            data = combo.itemData(idx)
            if isinstance(data, str) and data.startswith(FILTER_SEPARATOR_PREFIX):
                idx += delta
            else:
                break
        if 0 <= idx < combo.count():
            combo.setCurrentIndex(idx)

    # --- Cleanup ---

    def _update_frame_pacer(self):
        playing = hasattr(self, "game_runner") and self.game_runner.running_title is not None
        if self.isFullScreen() and not self.isMinimized() and not playing:
            self.frame_pacer.start()
        else:
            self.frame_pacer.stop()

    def _sync_icon_dpr(self):
        """Match icon resolution to the live scaling of the screen we're on."""
        if self.art_service.set_icon_dpr(self.devicePixelRatioF()):
            self.sidebar.reload_visible_icons()

    def event(self, event):
        # Fires when the window moves to a screen with a different scale, or the
        # scale of the current screen changes
        if event.type() == QEvent.Type.DevicePixelRatioChange and hasattr(self, "sidebar"):
            self._sync_icon_dpr()
        return super().event(event)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_icon_dpr()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "frame_pacer"):
            self._update_frame_pacer()
            self.window_controls.update_state(self.isFullScreen())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.window_controls.place()

    def closeEvent(self, event):
        job = self.storage_service.job
        if job is not None:
            answer = QMessageBox.question(
                self, "Storage job running",
                f"{job.game.name}: {job.description} is not done.\n\n"
                "Cancel it and quit? (A cancelled copy or install is removed; "
                "a move keeps the original.)",
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.storage_service.shutdown()
        # Save last focused game
        if self._selected_game:
            try:
                LAST_FOCUSED_MARKER.write_text(self._selected_game.normalized_title)
            except OSError as e:
                log.warning(f"Failed to write last focused marker: {e}")

        self.navigation.stop()
        if self._dropbox_poller:
            self._dropbox_poller.stop()
        if hasattr(self, '_installed_worker') and self._installed_worker.isRunning():
            self._installed_worker.wait(2000)
        self.art_service.cancel_all()
        self.saves_service.cancel_all()
        super().closeEvent(event)
