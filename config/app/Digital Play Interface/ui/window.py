"""Main application window: creates the widgets and services and passes events
between them. It holds no logic of its own beyond "when X happens, tell Y".

    Sidebar (game list)  --game_selected-->  _load_game_detail  --> GameDetail, ArtService, SavesService
    GameDetail buttons   --play/download/change art-->  GameRunner / StoragePanel / ArtPickerDialog
                         (SetupDialog: on Play, when no executable can be guessed)
    InstallWatcher       --updated-->  which games are installed (sidebar colours, Play enabled)
    NavigationManager    controller / keyboard -> focus in the sidebar and the detail panel

Sections below: setup, game selection, art, play, saves, navigation, window events.
"""

import logging
import subprocess
import time
import uuid
from pathlib import Path

from PyQt6.QtCore import Qt, QEvent, pyqtSignal, QTimer
from PyQt6.QtGui import QKeySequence, QPixmap, QShortcut
from PyQt6.QtWidgets import QMainWindow, QHBoxLayout, QMessageBox

from library import Game, get_all_games
from paths import CLOUD_ROOT, RETROARCH_SAVES, SAVE_BACKUPS, STATE_DIR
from play.config import (
    is_installed, install_storages, set_scanned,
    get_install_locations, set_config, proton_choice,
)
from play.emulator import (
    RETROARCH_CORES, is_emulated, is_web_game, unavailable_reason, browser_command, command as emulator_command,
    uses_setup, saves_folders as emulator_saves_folders,
)
import log_files
from play import crash_log, devices, launchers, other_system, proton, scan as install_scan
from play.online import plays_online, set_online
from save import proton_drive
from save.ludusavi import sanitize_game_title
from save.proton_drive import StatusPoller as ProtonPoller, SyncStatus
from save.backup import SyncState, machine_name

from .app import in_desktop_session
from .interface import ArtService, SavesService, GameRunner, StorageService
from .interface.game_window import GameWindow
from .interface.retroarch import RetroarchSavesService
from .interface.save import NOT_ALL_HERE
from .interface.save_watch import SaveWatcher
from .interface.auto_config import AutoConfigJob, IndexWarmup
from .interface.launcher_icons import LauncherIcons
from .interface.install_watch import InstallWatcher, installed_storages as _installed_storages
from .interface.other_system import Restart, WindowsLook
from .interface.proton import ProtonService
from .interface.size_sweep import SizeSweeper
from .interface.steam_updates import UpdateChecker
from .widget import Sidebar, GameDetail, HeroBackdrop, LudusaviStatus
from .widget.frame_pacer import FramePacer
from .widget.scaled_host import ScaledHost, scale_dialog
from .widget.blur_overlay import BlurOverlay
from .widget.window_controls import WindowControls, EdgeResizer
from .widget.dialog import ArtPickerDialog, ProtonPickerDialog, RestartDialog, SetupDialog
from .input import NavigationManager, FocusPanel

log = logging.getLogger("ui.window")

# (Not in /tmp: a game still running when the machine is shut down has to be
# remembered across the reboot, to back up its saves)
LAST_PLAYED_MARKER = STATE_DIR / "last_played"
LAST_FOCUSED_MARKER = STATE_DIR / "last_focused"


def _write_marker(marker: Path, text: str):
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(text)
    except OSError as e:
        log.warning(f"Failed to write {marker}: {e}")

UPLOAD_CHECK_MS = 3000  # How often a backup of this machine is checked for being in the cloud yet


def _launchable(game) -> bool:
    """The emulator (or browser) to play it is there; Windows games always are."""
    if is_web_game(game):
        return browser_command(game.source) is not None
    if is_emulated(game.system):
        return unavailable_reason(game.system) is None
    return True


class MainWindow(QMainWindow):
    """Main application window."""

    _sync_status_changed = pyqtSignal(SyncStatus)
    _sync_busy_changed = pyqtSignal(object)  # frozenset: what Proton Drive is transferring now

    def __init__(self, fullscreen: bool = False):
        super().__init__()
        log.info("Initializing main window")

        # Services
        self.art_service = ArtService(self)
        self.saves_service = SavesService(self)
        self.retroarch_saves = RetroarchSavesService(self)
        self.save_watcher = SaveWatcher(self)  # The running game's saves: backed up as they're written
        self.navigation = NavigationManager(self)
        # Games run as child processes; the interface stays open meanwhile
        self.game_runner = GameRunner(self)
        # A game whose window stays smaller than the screen: started again, scaled (play/scaled.py)
        self.game_window = GameWindow(self)
        self.game_window.too_small.connect(
            lambda _class, width, height: self.game_runner.running_title and self.game_runner.restart_scaled(
                self.game_runner.running_title, width, height))
        # A game whose windows are all closed, none back: ended (what it left running would keep it playing)
        self.game_window.opened.connect(self.game_runner.window_opened)
        self.game_window.closed.connect(self.game_runner.window_closed)
        # Install / copy / move / delete Windows games, one job at a time
        self.storage_service = StorageService(self)
        # Play on a Windows game without a usable launch config: one guessed first
        self._auto_config_job: AutoConfigJob | None = None
        self._index_warmup: IndexWarmup | None = None
        self._launcher_icons: LauncherIcons | None = None
        # Games played in another system (play/other_system.py)
        self._linux_incompatible: set[str] = set()  # They don't run on Linux
        self._drive_seen = False      # The USB SSD was plugged in, last time it was looked at
        self._windows_look: WindowsLook | None = None
        self._windows_games: set[str] | None = None  # What its Windows has (None: no Windows, or not known yet)
        self._restart: Restart | None = None  # Restarting
        self._start_index_warmup()

        # State
        self.games: list[Game] = []
        self._selected_game: Game | None = None
        self._installed_games: set[str] = set()
        self._icons_loaded: set[int] = set()  # Game ids whose sidebar icon is loaded
        self._proton_poller: ProtonPoller | None = None
        self._sync_status: SyncStatus | None = None  # None: not known yet
        self._sync_busy = proton_drive.Busy()  # What Proton Drive is transferring now
        self._restore_deferred = False  # The shown game's newer backup waits for Proton Drive
        self._machine = machine_name()
        self._playing: Game | None = None  # The Windows game running, its saves tracked
        self._backup_queued: dict[str, bool] = {}  # Title -> playing: backed up once its running backup is done
        self._uploading: set[str] = set()  # Titles whose backup of this machine Proton Drive may still be sending
        self._upload_check = QTimer(self)
        self._upload_check.setInterval(UPLOAD_CHECK_MS)
        self._upload_check.timeout.connect(self._check_uploads)
        # A Proton game running: its build, its prefix's before, since when (monotonic, and Unix for the kernel's
        # messages), its name
        self._proton_run: tuple[str, str | None, float, float, str] | None = None
        self._retroarch_played: tuple[Game, float] | None = None  # A RetroArch game running: since when

        self._setup_window(fullscreen)
        self._setup_ui()
        self._connect_signals()
        self._load_games()
        self._start_services()

        log.info("Main window initialized")

    def _setup_window(self, fullscreen: bool = False):
        self.setWindowTitle("Digital Play Interface")
        # No system title bar: window buttons, moving and resizing are built in
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self._edge_resizer = EdgeResizer(self)
        self.setMinimumSize(427, 240)  # A third of the 1280x720 layout (everything scales: ScaledHost)
        # If running outside a desktop environment (e.g. gamescope), use fullscreen
        if not in_desktop_session():
            self.showFullScreen()
        else:
            self.resize(1400, 900)
            if fullscreen:  # Asked for (--fullscreen): maximized underneath, as F11 does
                self.setWindowState(Qt.WindowState.WindowMaximized | Qt.WindowState.WindowFullScreen)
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
        self.window_controls.styles_changed.connect(
            lambda btn: self.game_detail.set_nav_button_styles(btn, *self.window_controls.styles_for(btn)))
        self.window_controls.update_state(self.isFullScreen())
        self.window_controls.place()

        # Fixed framerate while fullscreen (avoids VRR brightness flicker)
        self.frame_pacer = FramePacer(central)
        self._update_frame_pacer()
        self.hero_backdrop.set_scrim_widget(self.sidebar)

        # Everything scales with the window (laid out at 1280x720, drawn stretched to it).
        # Last: children added after the content went into the scene wouldn't show
        self.scaled_host = ScaledHost(central)
        self.setCentralWidget(self.scaled_host)

    def _load_games(self):
        self.games = get_all_games()
        self.games.sort(key=lambda g: (-g.source_count, g.name.lower()))
        self.sidebar.set_games(self.games)
        devices.set_games(self.games)  # (The other machines' entries matched to them)
        self._start_launcher_icons()

        # Mark incompatible games (instant):
        self._linux_incompatible = {g.normalized_title for g in self.games if g.windows_only}
        self._show_incompatible()

        # Show last scan's installed games instantly, then rescan drives in the background
        # (HDDs may need to spin up)
        cached = install_scan.load_cache()
        set_scanned(cached)
        self._set_installed_games(_installed_storages(self.games, titles=set(cached)))
        # Then keeps watching the game folders: changes show up straight away
        self.install_watcher = InstallWatcher(self.games, self)
        self.install_watcher.updated.connect(self._set_installed_games)
        self.storage_service.set_rescan(lambda: self.install_watcher.rescan(wait=True))
        # the sidebar's ovals of the other machines: again when one of them says what it has
        self.storage_service.devices_changed.connect(self._refresh_remote_places)
        self.storage_service.watch_devices()
        self.install_watcher.start()
        # The size of every game Download could get: found once, kept for good (Download shows it)
        self.size_sweeper = SizeSweeper(self)
        self.size_sweeper.sized.connect(self._refresh_play_button)
        self.size_sweeper.sizes.connect(self.sidebar.set_game_sizes)  # (Its Size order)
        self.size_sweeper.start()
        # The games played online whose copy here is behind Steam: their Play reads Update
        self._behind: set[str] = set()
        self._update_unknown: set[str] = set()  # Just set online: Play waits for Steam's answer (not green before it)
        self.update_checker = UpdateChecker(self)
        self.update_checker.checked.connect(self._on_updates_checked)
        # An update done, a copy moved: its game looked at again (Steam's answer as it is: not asked again for it)
        self.storage_service.finished.connect(
            lambda job, *_: self.update_checker.request(job.game, max_age=float("inf")))
        # A Proton build a game is given, installed; the players' suggestions, kept up to date
        self.proton_service = ProtonService(self)
        self.proton_service.installed.connect(lambda *_: self.game_detail.refresh_proton())
        self.proton_service.memory_saved.connect(lambda *_: self.game_detail.refresh_proton())
        self.proton_service.start()

        if self.games:
            initial_game = self._last_focused_game() or self.games[0]
            self.sidebar.select_game(initial_game)
            self._selected_game = initial_game
            self._load_game_detail(initial_game, wait_for_art=True)  # The window opens with its art

        # Keyboard focus on the game list, not the search box Qt would pick first
        # (the scaled host holds the window's focus; the list, the focus inside it)
        self.scaled_host.setFocus()
        self.sidebar.game_list.setFocus()

        log.info(f"Loaded {len(self.games)} games")

    def _last_focused_game(self) -> Game | None:
        """The game shown when the interface was last closed (LAST_FOCUSED_MARKER)."""
        try:
            last_title = LAST_FOCUSED_MARKER.read_text().strip()
        except OSError:
            return None
        return next((g for g in self.games if g.normalized_title == last_title), None)

    def _connect_signals(self):
        # Sidebar
        self.sidebar.game_selected.connect(self._on_game_selected)
        self.sidebar.visible_games_changed.connect(self._on_visible_games)

        # Detail panel
        self.game_detail.play_requested.connect(self._on_play)
        self.game_detail.install_requested.connect(self._on_install)
        # Download's buttons: a source pressed (the panel's, as shown), Cancel; its fill follows the job
        self._download_sources: list = []
        self.game_detail.download_chosen.connect(self._on_download_chosen)
        self.game_detail.download_cancel.connect(self.storage_service.cancel)
        self.game_detail.delete_requested.connect(
            lambda game: game is self.game_detail.storage_panel.game and self.game_detail.storage_panel.delete())
        self.storage_service.progress.connect(self._on_storage_progress)
        self.game_detail.online_changed.connect(self._on_online_changed)
        self.game_detail.update_requested.connect(self._on_update)
        self.game_detail.proton_requested.connect(self._on_proton)
        self.game_detail.storage_panel.set_service(self.storage_service)
        # A storage row opened: its place's games in the list
        self.game_detail.storage_panel.open_requested.connect(self.sidebar.toggle_place)
        self.sidebar.place_changed.connect(self.game_detail.storage_panel.set_open_place)
        # Play reads Download for a Steam game that is nowhere: to the selected row
        self.game_detail.storage_panel.actions_changed.connect(self._refresh_play_button)
        self.game_detail.change_cover_requested.connect(self._on_change_cover)
        self.game_detail.go_to_game_requested.connect(self._go_to_game)

        # Art service
        self.art_service.page_art_loaded.connect(self._on_page_art_loaded)
        self.art_service.art_loaded.connect(self._on_art_loaded)

        # Game runner
        self.game_runner.started.connect(self._on_game_started)
        self.game_runner.finished.connect(self._on_game_finished)

        # Storage jobs
        # (Play is greyed out for the game being installed / moved / deleted. Once
        # done, the drives were rescanned: InstallWatcher.updated shows the rest)
        self.storage_service.started.connect(lambda *_: self._refresh_play_button())
        self.storage_service.finished.connect(lambda *_: self._refresh_play_button())
        # The sidebar's Updating order: the games with a job, as they start (a waiting one too), run and end
        for signal in (self.storage_service.started, self.storage_service.progress, self.storage_service.finished):
            signal.connect(lambda *_: self._show_storage_jobs())

        # Saves service
        self.retroarch_saves.loaded.connect(self.game_detail.backup_section.set_retroarch_files)
        self.saves_service.backup_finished.connect(self._on_backup_finished)
        self.saves_service.restore_finished.connect(self._on_restore_finished)
        self.save_watcher.settled.connect(self._on_saves_settled)

        # Navigation
        self.navigation.focus_changed.connect(self._on_focus_changed)
        # The controllers connected and their presses, on top of Play (only P1 navigates)
        self.navigation.players_changed.connect(self.game_detail.set_controllers)
        self.navigation.players_changed.connect(self.game_runner.set_controllers)  # The games' player order too
        self.navigation.button_pressed.connect(self.game_detail.controller_bar.press)
        self.navigation.walked.connect(self.game_detail.controller_bar.walk)
        self.navigation.aimed.connect(self.game_detail.controller_bar.aim)
        self.navigation.kicked.connect(self.game_detail.controller_bar.kick)
        self.navigation.dashed.connect(self.game_detail.controller_bar.dash)
        self.navigation.set_scroll_settle_callback(self._on_scroll_settled)

    def _start_services(self):
        """Initialize navigation, Proton Drive poller, and startup sync."""
        self.navigation.set_sidebar_list(self.sidebar.game_list)
        self.navigation.set_sidebar(self.sidebar)
        self.navigation.set_detail_panel(self.game_detail)
        self.navigation.start()

        # Start Proton Drive status polling (always start — daemon may come up later)
        self._sync_status_changed.connect(
            self._on_sync_status, Qt.ConnectionType.QueuedConnection
        )
        self._sync_busy_changed.connect(self._on_sync_busy, Qt.ConnectionType.QueuedConnection)
        self._proton_poller = ProtonPoller(self._sync_status_changed.emit, self._sync_busy_changed.emit)
        self._proton_poller.start()

        # Load initial icons (at the screen's resolution: not loaded again once shown)
        self.art_service.set_icon_dpr(self.devicePixelRatioF())
        self.art_service.load_icons(self.games[:30], wait=True)  # There when the window opens

        # A game was still running when the interface last closed: back up its
        # saves now. (Nothing else is done to saves at startup: a game's newer
        # backup is restored when its page is shown, see _load_save_status.)
        self._post_game_backup()

    def _post_game_backup(self):
        """Back up the saves of the game in LAST_PLAYED_MARKER, if any (and clear it)."""
        if not LAST_PLAYED_MARKER.exists():  # (Nothing played, or a game without tracked saves)
            return
        if not self.saves_service.is_available:
            return  # Kept: backed up once Ludusavi is there
        try:
            last_title = LAST_PLAYED_MARKER.read_text().strip()
            LAST_PLAYED_MARKER.unlink()
        except OSError as e:
            log.warning(f"Failed to read last played marker: {e}")
            return
        if last_title:
            log.info(f"Post-game backup for '{last_title}'")
            # (Marked by its title before saves were keyed by save_name)
            game = next((g for g in self.games if last_title in (g.save_name, g.title)), None)
            self._back_up(game.save_name if game else last_title, game)

    def _back_up(self, title: str, game: Game | None, playing: bool = False):
        """Back the game's saves up (playing: while it runs); after the backup running on
        them, if one is."""
        if self.saves_service.busy_job(title):
            self._backup_queued[title] = self._backup_queued.get(title, True) and playing
            return
        self.saves_service.backup_game_async(title, game.steam_app_id if game else None,
                                             game.name if game else None, playing=playing)
        self._show_saves(title)
        self._refresh_play_button()

    def _on_saves_settled(self, title: str):
        """The running game saved, a few seconds ago: backed up now."""
        game = self._playing
        if game and game.save_name == title:
            self._back_up(title, game, playing=True)

    # --- Ludusavi Status ---

    def _tracks_saves(self, game: Game) -> bool:
        """Its saves are backed up / restored here: Windows games, with Ludusavi.
        Emulated games' saves live in the emulators' own folders in Proton Drive."""
        return game.system == "Windows" and self.saves_service.is_available

    def _show_saves(self, title: str):
        """The backup table, if the shown game is title's: what is happening to its saves
        now, and its history."""
        game = self._selected_game
        if game and game.save_name == title and self._tracks_saves(game):
            self.game_detail.backup_section.set_history(self.saves_service.load_status_history(title))
            self.game_detail.set_ludusavi_status(*self._live_status(game))

    def _live_status(self, game: Game) -> tuple[LudusaviStatus | None, str]:
        """What is happening to the game's saves now, and whose saves they are."""
        title = game.save_name
        job = self.saves_service.busy_job(title)
        backup = self.saves_service.backup_of(title)
        theirs = backup.machine if backup else ""
        if job == "backup":
            return LudusaviStatus.BACKING_UP, self._machine
        if job == "restore":
            return LudusaviStatus.RESTORING, theirs
        if self._playing is not None and self._playing.save_name == title:
            return LudusaviStatus.PLAYING, self._machine
        state = self.saves_service.get_sync_state(title)
        if state == SyncState.LOCAL_NEWER:
            return LudusaviStatus.LOCAL_NEWER, self._machine
        if state == SyncState.BACKUP_NEWER:
            return LudusaviStatus.DOWNLOADING, theirs
        if state == SyncState.SYNCED and backup and self.saves_service.uploading(title, backup):
            self._watch_upload(title)
            return LudusaviStatus.UPLOADING, self._machine
        return None, ""

    def _watch_upload(self, title: str):
        self._uploading.add(title)
        if not self._upload_check.isActive():
            self._upload_check.start()

    def _check_uploads(self):
        """Backups of this machine Proton Drive holds now: Synced, in their history."""
        for title in list(self._uploading):
            if self.saves_service.busy_job(title):
                continue
            backup = self.saves_service.backup_of(title)
            if backup is None or not self.saves_service.uploading(title, backup):
                self._uploading.discard(title)
            elif self.saves_service.uploaded(title):
                self.saves_service.record_event(title, "Synced", backup=backup, timestamp=backup.time)
                self._uploading.discard(title)
                self._show_saves(title)
        if not self._uploading:
            self._upload_check.stop()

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

    def _load_game_detail(self, game: Game, wait_for_art: bool = False):
        """Load art and save status for the selected game."""
        self.game_detail.set_game(game)
        self.sidebar.show_current(game)  # Its console marked in the platforms' column
        self._refresh_play_button()
        self.update_checker.request(game)  # Behind Steam? Play reads Update once that's known

        # Hero and logo: decoded in the background (-> _on_page_art_loaded); the
        # previous game's stay up meanwhile
        self.art_service.load_page_art(game, wait=wait_for_art)

        self._load_save_status(game)

    def _load_save_status(self, game: Game):
        """Backup table: history and current state of the game's saves (instant:
        from small files, no subprocess). Another machine's newer backup is restored
        right away - once Proton Drive is done syncing, so never from files that
        are only partly there."""
        self._restore_deferred = False
        self.retroarch_saves.clear()
        if game.system in RETROARCH_CORES:
            self.game_detail.backup_section.set_retroarch_loading()
            self.retroarch_saves.load(game, get_install_locations(game.normalized_title))
            return
        if not self._tracks_saves(game):
            self.game_detail.backup_section.set_history([])
            self.game_detail.set_ludusavi_status(None)
            return

        title = game.save_name
        if not self.saves_service.busy_job(title) and \
                self.saves_service.get_sync_state(title) == SyncState.BACKUP_NEWER:
            if self._saves_syncing(game):
                self._restore_deferred = True  # -> _retry_restore
            else:
                backup = self.saves_service.backup_of(title)
                if backup:
                    self.saves_service.restore_async(title, backup, game.steam_app_id, game.name)
                    self._refresh_play_button()
        self._show_saves(title)

    def _on_sync_status(self, status: SyncStatus):
        self._sync_status = status
        self.game_detail.set_sync_status(status)
        self._retry_restore()
        self._refresh_play_button()

    def _on_sync_busy(self, busy: proton_drive.Busy):
        self._sync_busy = busy
        self.game_detail.backup_section.set_transfers(
            frozenset(str(CLOUD_ROOT / p) for p in busy.uploads),
            frozenset(str(CLOUD_ROOT / p) for p in busy.downloads))
        self._check_uploads()
        self._retry_restore()
        self._refresh_play_button()

    def _retry_restore(self):
        game = self._selected_game
        if self._restore_deferred and game and not self._saves_syncing(game):
            self._load_save_status(game)  # Its newer backup may be all here now

    def _saves_folders(self, game: Game) -> list[Path]:
        """Where the game's saves are in Proton Drive (none: not kept there)."""
        if self._tracks_saves(game):
            return [SAVE_BACKUPS / sanitize_game_title(game.save_name)]
        if game.system in RETROARCH_CORES:
            return [RETROARCH_SAVES]
        return emulator_saves_folders(game.system)

    def _saves_syncing(self, game: Game) -> bool:
        """Proton Drive is still bringing or sending the game's saves (or hasn't said
        yet): don't play it nor restore them meanwhile, or another machine's newer
        saves could be played over."""
        folders = self._saves_folders(game)
        if not folders:
            return False
        if self._sync_status is None:
            return True
        try:
            return any(proton_drive.touches(proton_drive.rel(folder), self._sync_busy) for folder in folders)
        except proton_drive.ProtonDriveError:
            return False

    # --- Art ---

    def _is_selected(self, game_id: int) -> bool:
        return self._selected_game is not None and self._selected_game.id == game_id

    def _on_page_art_loaded(self, game_id: int, hero: QPixmap | None, logo: QPixmap | None):
        if self._is_selected(game_id):
            self.game_detail.set_page_art(self._selected_game, hero, logo)

    def _on_art_loaded(self, art_type: str, game_id: int, pixmap: QPixmap):
        """One piece of art: an icon, or art just downloaded / picked by the user."""
        if art_type == "icon":
            self._icons_loaded.add(game_id)
            self.sidebar.set_game_icon(game_id, pixmap)
        elif self._is_selected(game_id):
            if art_type == "hero":
                self.game_detail.set_hero(pixmap)
            else:
                self.game_detail.set_logo(pixmap)

    def _on_visible_games(self, games: list[Game]):
        """Load the icons of the games on screen (those not loaded yet)."""
        self.art_service.load_icons([g for g in games if g.id not in self._icons_loaded])

    def _on_change_cover(self, game: Game):
        dialog = ArtPickerDialog(game, self)
        dialog.hero_selected.connect(lambda pixmap: self.art_service.set_art("hero", game, pixmap))
        dialog.icon_selected.connect(lambda pixmap: self.art_service.set_art("icon", game, pixmap))
        dialog.logo_selected.connect(lambda pixmap: self.art_service.set_art("logo", game, pixmap))
        self._exec_blurred(dialog)

    def _on_proton(self, game: Game):
        dialog = ProtonPickerDialog(game, proton_choice(game), self)
        dialog.chosen.connect(lambda version, options, saving: proton.choose(game.normalized_title, version, options, saving))
        self._exec_blurred(dialog)
        missing = proton_choice(game).missing
        if missing:  # The game plays with the newest one until it's here
            self.proton_service.install(missing)
        self.game_detail.refresh_proton()

    def _exec_blurred(self, dialog):
        """Run a (frameless) dialog over a blurred snapshot of the window."""
        overlay = BlurOverlay(self.hero_backdrop, keep_on_top=(self.frame_pacer,))
        scale_dialog(dialog, self.scaled_host.scales)  # As big as the rest of the interface
        try:
            dialog.exec()
        finally:
            overlay.remove()

    # --- Play ---

    def _set_installed_games(self, installed: dict[str, list[str]]):
        self._installed_games = set(installed)
        self.sidebar.set_installed_games(installed)
        self._refresh_remote_places()  # (A copy here gives the game's folder name)
        self._look_for_windows()  # (A drive plugged in or out comes through here)
        self._refresh_play_button()
        if self._selected_game:
            self.game_detail.refresh_storage()  # Where it is now (or in Proton Drive)

    def _refresh_remote_places(self):
        """Where each game is on the other machines (the sidebar's ovals): their entries matched to it."""
        self.sidebar.set_remote_places(devices.places(), devices.direct_places())

    # --- Another system's games (play/other_system.py) ---

    def _show_incompatible(self):
        """Grey even when installed: the games this machine never plays (none on one that restarts into another
        system); white: those installed in the plugged-in Windows."""
        never = set() if other_system.here() else self._linux_incompatible | other_system.EAC_GAMES
        in_windows = set()
        if self._windows_games is not None:
            in_windows = {g.normalized_title for g in self.games if g.normalized_title in self._linux_incompatible
                          and other_system.installed_in_windows(g, self._windows_games)}
        self.sidebar.set_incompatible_games(never, in_windows)
        # (Their D-BOX button greyed out: they don't play here)
        self.game_detail.set_incompatible_games(self._linux_incompatible | never)

    def _look_for_windows(self):
        """The USB SSD plugged in or out: whether it has Windows, and with which games."""
        plugged_in = other_system.here() and other_system.drive_plugged_in()
        if plugged_in == self._drive_seen:
            return
        self._drive_seen = plugged_in
        if self._windows_look is not None:
            self._windows_look.abandon()
            self._windows_look = None
        if plugged_in:
            self._windows_look = WindowsLook()
            self._windows_look.found.connect(self._on_windows_found)
            self._windows_look.start()
        else:
            self._on_windows_found(None)

    def _on_windows_found(self, games: set[str] | None):
        self._windows_games = games
        self._show_incompatible()
        self._refresh_play_button()

    def _restarts_into(self, game: Game) -> str | None:
        """The system Play restarts into for this game; None: it plays here, or can't be played."""
        title = game.normalized_title
        if title in self._linux_incompatible:
            return other_system.WINDOWS if self._windows_games is not None else None
        if title in other_system.EAC_GAMES and other_system.here() and not other_system.in_eac_system():
            return other_system.EAC
        return None

    def _restart_to_play(self, game: Game, target: str):
        """Asks, then restarts into the other system."""
        note = ""
        if target == other_system.WINDOWS and not other_system.installed_in_windows(game, self._windows_games or set()):
            note = f"{game.name} isn't installed there yet."
        dialog = RestartDialog(other_system.NAMES[target], note, self)
        self._exec_blurred(dialog)
        if dialog.result() != RestartDialog.DialogCode.Accepted:
            return
        self._restart = Restart(target)
        self._restart.failed.connect(self._on_restart_failed)
        self._restart.start()

    def _on_restart_failed(self, why: str):
        self._restart = None
        QMessageBox.warning(self, "Restart Error", f"The restart failed:\n\n{why}")

    def _playable(self, game: Game) -> bool:
        title = game.normalized_title
        return (title in self._installed_games and _launchable(game) and title not in self._linux_incompatible
                and (title not in other_system.EAC_GAMES or other_system.here()))

    def _show_storage_jobs(self):
        jobs = self.storage_service.jobs
        running = [j for j in jobs if j.thread is not None]
        self.sidebar.set_storage_jobs([j.game.normalized_title for j in running + [j for j in jobs if j.thread is None]])

    def _refresh_play_button(self):
        """Play: enabled for an installed, launchable game while no game runs;
        a blue Playing for the game being played."""
        game = self._selected_game
        if not game:
            return
        panel = self.game_detail.storage_panel
        job = self.storage_service.job_for(game.normalized_title)  # Its job (running or waiting), if any
        this_job = job is not None
        busy = self.storage_service.busy  # Any game's (a restart would stop it)
        running = self.game_runner.running_title
        if panel.game is game and panel.deletes() and not this_job:
            # Its storage row with the game selected: Delete (Confirm once pressed), not while it is being played
            # (it waits for its drive if another job has it)
            self.game_detail.set_game_delete(panel.delete_text(), running != game.normalized_title, panel.confirming())
            return
        restart = self._restarts_into(game)
        if restart == other_system.WINDOWS and not this_job and (panel.game is not game or panel.selected_row() < 0):
            self.game_detail.set_game_playable(running is None and not busy, restart=restart)
            return
        if panel.game is game and (panel.downloads() or this_job):
            # Download: a button per source (Proton Drive / Steam / qBittorrent, then the places that have it), to
            # the storage panel's selected row (one job per game: it waits for its drives and its machine's
            # internet if other jobs have them), the size; its job running or waiting: Cancel
            sources = panel.download_sources()
            self._download_sources = sources
            shown = sources or panel.download_preview()  # No place picked: what there would be, greyed out
            self.game_detail.set_game_playable(
                bool(sources), install=True, size=panel.download_size(),
                size_loading=panel.install_size_loading(),
                sources=[(s.kind, s.color) for s in shown], job=job.fraction if this_job else False,
                confirm=panel.download_confirm())
            return
        # Not while it's being installed / moved / deleted, nor while its saves
        # are being backed up / restored (it would start on half of them)
        saves_busy = self.saves_service.busy_job(game.save_name) is not None or self._saves_syncing(game)
        self.game_detail.set_game_playable(
            self._playable(game) and running is None and not this_job and not saves_busy
            and game.normalized_title not in self._update_unknown  # Set online: is it behind Steam? Not known yet
            and not (restart and busy),  # (A restart would stop any job)
            running=running == game.normalized_title, restart=restart,
            # Played online and behind Steam: Play reads Update (its servers would turn it away)
            update=bool(game.steam_app_id) and game.normalized_title in self._behind and plays_online(game),
        )

    def _on_updates_checked(self, title: str, behind: bool):
        (self._behind.add if behind else self._behind.discard)(title)
        self._update_unknown.discard(title)
        if self._selected_game and self._selected_game.normalized_title == title:
            self._refresh_play_button()

    def _on_online_changed(self, game: Game, online: bool):
        set_online(game.normalized_title, online)
        # Set online: is it behind Steam? Play greyed out until the answer (_on_updates_checked)
        if online and self.update_checker.request(game):
            self._update_unknown.add(game.normalized_title)
        else:
            self._update_unknown.discard(game.normalized_title)
        self._refresh_play_button()

    def _on_update(self, game: Game):
        """Play reading Update: every copy of the game, here and on the other machines, brought to Steam's current
        version (a queued job: StorageService.steam_update)."""
        if game.steam_app_id and self.storage_service.job_for(game.normalized_title) is None:
            self.storage_service.steam_update(game)

    def _on_download_chosen(self, game: Game, index: int):
        panel = self.game_detail.storage_panel
        if game is panel.game and 0 <= index < len(self._download_sources) and self.storage_service.job_for(game.normalized_title) is None:
            panel.press_download(index)  # (Onto a hard drive left nearly full: asks first)

    def _on_storage_progress(self, job):
        if self._selected_game and job.game.normalized_title == self._selected_game.normalized_title:
            self.game_detail.set_download_progress(job.fraction)

    def _on_install(self, game: Game):
        """Play reading Download: Proton Drive syncs it again (a game in Proton Drive, not synced
        here), or steamcmd, logging in to the game's account first if needed."""
        if game is self.game_detail.storage_panel.game:
            self.game_detail.storage_panel.install()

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
        target = self._restarts_into(game)
        if target is not None:
            self._restart_to_play(game, target)
            return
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
        elif uses_setup(game.system):
            # Windows: its config is checked (its exe may be gone), or one is made
            # from its guessed exe, off the UI thread -> _on_auto_config
            if self._auto_config_job is None:
                folders = [path for _, path in get_install_locations(game.normalized_title)]
                self._auto_config_job = AutoConfigJob(game, folders)
                self._auto_config_job.done.connect(self._on_auto_config)
                self._auto_config_job.start()
            return
        self._start_game(game, command)

    def _start_launcher_icons(self):
        """The icons of the publishers' launchers the games come with (Download's button), off the UI thread."""
        names = sorted({launcher.name for g in self.games if (launcher := launchers.of(g.source))})
        if not names or self._launcher_icons is not None:
            return
        self._launcher_icons = LauncherIcons(names)
        self._launcher_icons.loaded.connect(self._on_launcher_icon)
        self._launcher_icons.start()

    def _on_launcher_icon(self, name: str, image):
        self.game_detail.set_launcher_icon(name, image)
        self._refresh_play_button()

    def _start_index_warmup(self):
        self._index_warmup = IndexWarmup()
        self._index_warmup.start()

    def _on_auto_config(self, game: Game, config, made: bool, steam: bool = False):
        self._auto_config_job = None
        if config is None:
            # No exe found (or no Proton build): set it up by hand
            self._on_setup(game)
            return
        if made:
            set_config(game.normalized_title, config)
            self._on_config_saved(game.normalized_title, config)
        self._start_game(game, None, steam, config)

    def _start_game(self, game: Game, command: str | None, steam: bool = False, config=None):
        """Start an installed game: command (an emulator's), or config's (its launch config)."""
        if self._saves_syncing(game):
            return  # (Play is greyed out meanwhile)
        if self._tracks_saves(game):
            if self.saves_service.busy_job(game.save_name):
                return  # (Play is greyed out meanwhile)
            # Mark dirty + write marker: its saves are backed up as it's played, and once it
            # exits (or, if the interface is closed or the machine shut down meanwhile,
            # when it next starts)
            self.saves_service.mark_needs_backup(game.save_name, str(uuid.uuid4()))
            _write_marker(LAST_PLAYED_MARKER, game.save_name)

        if game.system in RETROARCH_CORES:  # Its files written from now on are this machine's
            self._retroarch_played = (game, time.time())
        before = proton.version_in(Path(config.proton_prefix)) if config is not None and config.proton_prefix else None
        error = self.game_runner.start(game.normalized_title, command, online=plays_online(game), steam=steam,
                                       config=config)
        if not error and config is not None and config.proton_version and config.proton_prefix:
            self._proton_run = (config.proton_version, before, time.monotonic(), time.time(), game.name)
        if not error and self._tracks_saves(game):
            self._playing = game
            self.save_watcher.start(game.save_name, game.steam_app_id, game.name)
            self._show_saves(game.save_name)
        if error:
            QMessageBox.warning(self, "Launch Error", f"Failed to launch '{game.name}':\n\n{error}")

    def _on_game_started(self, normalized_title: str):
        # The controller is the game's now; nothing to repaint under it
        self.navigation.set_suspended(True)
        self.storage_service.pause()  # Copies and downloads wait: the disks and the connection are the game's
        self._update_frame_pacer()
        self._refresh_play_button()

    def _on_game_finished(self, normalized_title: str):
        self.navigation.set_suspended(False)
        self.storage_service.resume()
        self._update_frame_pacer()
        self._refresh_play_button()
        self.save_watcher.stop()
        self._playing = None
        if self._proton_run is not None:  # Whether the game works with that Proton build (play/proton.py)
            version, before, since, started, name = self._proton_run
            self._proton_run = None
            proton.record_run(normalized_title, version, time.monotonic() - since, before,
                              lambda: crash_log.examine(log_files.game_log(normalized_title)))
            self.proton_service.check_memory(normalized_title, name, started, time.time())
        self.game_detail.refresh_proton()
        self._post_game_backup()
        played = self._retroarch_played
        self._retroarch_played = None
        if played and played[0].normalized_title == normalized_title:
            game, since = played
            shown = self._selected_game is not None and self._selected_game.normalized_title == normalized_title
            if shown:
                self.game_detail.backup_section.set_retroarch_loading()
            self.retroarch_saves.record(game, get_install_locations(normalized_title), since, shown)
        elif self._selected_game and self._selected_game.system in RETROARCH_CORES:
            self._load_save_status(self._selected_game)
        # Back to the interface (the compositor may not let it take focus)
        self.raise_()
        self.activateWindow()

    def _on_setup(self, game: Game):
        """The launch settings, by hand: on Play when no usable config could be made
        (no exe found, no Proton build). There's no button for it."""
        dialog = SetupDialog(game, self)
        dialog.config_saved.connect(self._on_config_saved)
        self._exec_blurred(dialog)

    def _on_config_saved(self, normalized_title: str, config):
        installed = is_installed(normalized_title)
        self.sidebar.set_game_installed(normalized_title, install_storages(normalized_title) if installed else None)
        if installed:
            self._installed_games.add(normalized_title)
        else:
            self._installed_games.discard(normalized_title)
        if self._selected_game and self._selected_game.normalized_title == normalized_title:
            self._refresh_play_button()

    # --- Saves ---

    def _on_backup_finished(self, title: str, result):
        if result.success:
            if result.games_processed > 0:
                self._watch_upload(title)  # Synced once Proton Drive holds it
        else:
            log.warning(f"Backup of '{title}' failed: {result.error_message}")
            self.saves_service.record_event(title, "Failed", self._machine)
        if title in self._backup_queued:
            playing = self._backup_queued.pop(title) and self._playing is not None \
                and self._playing.save_name == title
            game = self._playing if playing else next((g for g in self.games if g.save_name == title), None)
            self._back_up(title, game, playing)
        self._show_saves(title)
        self._refresh_play_button()

    def _on_restore_finished(self, title: str, result):
        shown = self._selected_game
        if not result.success and result.error_message == NOT_ALL_HERE:
            # Proton Drive is still bringing the backup: restored once it has
            if shown and shown.save_name == title:
                self._restore_deferred = True
        else:
            backup = self.saves_service.backup_of(title)
            if result.success:
                self.saves_service.record_event(title, "Restored", backup=backup)
            else:
                log.warning(f"Restore of '{title}' failed: {result.error_message}")
                self.saves_service.record_event(title, "Failed", backup.machine if backup else "")
        self._show_saves(title)
        self._refresh_play_button()

    # --- Navigation ---

    def _on_focus_changed(self, panel: FocusPanel):
        self.sidebar.set_sidebar_focused(panel == FocusPanel.SIDEBAR)

    # --- Cleanup ---

    def _update_frame_pacer(self):
        playing = self.game_runner.running_title is not None
        if self.isFullScreen() and not self.isMinimized() and not playing:
            self.frame_pacer.start()
        else:
            self.frame_pacer.stop()

    def _sync_icon_dpr(self):
        """Match icon resolution to the live scaling of the screen we're on."""
        if self.art_service.set_icon_dpr(self.devicePixelRatioF()):
            self._icons_loaded.clear()  # All again, at the new resolution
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
        jobs = self.storage_service.jobs
        if jobs:
            listed = "\n".join(f"{job.game.name}: {job.description}" for job in jobs)
            answer = QMessageBox.question(
                self, "Storage job running",
                f"Not done:\n{listed}\n\n"
                "Cancel and quit? (A cancelled copy or install is removed; "
                "a move keeps the original.)",
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.storage_service.shutdown()
        # Save last focused game
        if self._selected_game:
            _write_marker(LAST_FOCUSED_MARKER, self._selected_game.normalized_title)

        self.navigation.stop()
        if self._proton_poller:
            self._proton_poller.stop()
        if hasattr(self, "install_watcher"):
            self.install_watcher.stop()
        if hasattr(self, "size_sweeper"):
            self.size_sweeper.stop()
        if hasattr(self, "update_checker"):
            self.update_checker.stop()
            self.proton_service.stop()
        self.retroarch_saves.cancel_all()
        self.art_service.cancel_all()
        for job in (self._auto_config_job, self._index_warmup, self._launcher_icons, self._windows_look, self._restart):
            if job is not None:
                job.abandon()
        self.saves_service.cancel_all()
        super().closeEvent(event)
