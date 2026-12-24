"""Shared set-up of the dev tools (timing.py, snapshot.py): the real interface,
offscreen, with everything that has side effects or changes over time turned off.

    window, app = harness.start()

The code under test is the checkout in the current directory (not necessarily
the one this file is in), so two checkouts can be compared:

    cd /path/to/other/worktree && python /path/to/this/dev/snapshot.py out/

Turned off:
- Play (and the Setup dialog it may open), Change Art and every storage job (install / copy / move / delete):
  pressing them does nothing, so a script may press any button
- saves: nothing is backed up / restored / written (SavesService stubs)
- the startup indexing of Ludusavi's manifest (exe guesses: ~10 s of a core)
- art: nothing is fetched from SteamGridDB (only what's cached shows)
- Proton Drive status polling and every other question to the Proton Drive daemon and its web
  API (its selective sync: no game is cloud-only), and no steamcmd (Steam games' sizes), the install scan cache, the last played/focused markers
- animations and clocks, when `still` (snapshots have to come out the same twice):
  the sidebar marquee, the Play glow, Download's loading ring, disk space and folder sizes
"""

import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.getcwd())

TMP = Path(tempfile.mkdtemp(prefix="vgi-dev-"))


def _stub_side_effects():
    import art.util
    import ui.window as window
    from ui.interface.save import SavesService
    from ui.interface.storage import StorageService
    from play import hooks, scan, storage

    for name in ("_on_play", "_on_install", "_on_setup", "_on_change_cover", "_start_index_warmup"):
        setattr(window.MainWindow, name, lambda self, *args, **kwargs: None)
    StorageService._start = lambda self, *args, **kwargs: False

    for name in ("backup_game_async", "restore_async", "record_event", "mark_needs_backup"):
        # A renamed method would otherwise run for real: real saves restored
        assert hasattr(SavesService, name), f"dev/harness.py: SavesService has no {name} to turn off"
        setattr(SavesService, name, lambda self, *args, **kwargs: None)
    art.util.search_game = lambda title: None  # No network: art that isn't cached stays missing
    storage.fetch_proton_space = lambda: None  # No network
    from play import launchers
    launchers.start = lambda launcher: None  # No launcher's app opened
    from play import other_system
    other_system.drive_plugged_in = lambda: False  # Its Windows isn't looked at (the pictures would differ with it)
    other_system.restart = lambda target: None
    from play import devices
    devices.refresh_online = lambda: False  # No ssh
    devices.others = lambda: []  # No other machine's row (theirs would make the pictures differ)
    from save import proton_drive

    def no_proton(*args, **kwargs):
        raise proton_drive.ProtonDriveError("Not from the dev tools")
    proton_drive.protondrive = proton_drive.control = proton_drive._index = proton_drive._status_answer = no_proton
    proton_drive._status_stream = no_proton
    storage.fetch_steam_sizes = lambda app_ids, account=None, owned=None: {}  # No steamcmd (Download's size: none known)
    storage.fetch_owned_depots = lambda account: None
    storage.fetch_steam_builds = lambda app_ids, account=None: {}  # Nor its versions
    storage.STEAM_SIZES = storage.SizeCache(TMP / "steam_sizes.json")
    from play import proton_sync
    proton_sync.SIZES = storage.SizeCache(TMP / "proton_sizes.json")
    from play import qbittorrent
    qbittorrent.SIZES = storage.SizeCache(TMP / "torrent_sizes.json")
    scan.save_cache = lambda *args, **kwargs: None
    import paths
    from ui.interface.proton import ProtonService
    ProtonService.start = ProtonService.install = lambda self, *args: None  # Nothing downloaded
    paths.PLAYER_SUGGESTIONS = TMP / "player_suggestions.json"  # None
    paths.PROTON_GAMES = TMP / "proton_games.json"  # Every game on the newest build
    hooks.HOOKS_DIR = TMP / "no-hooks"  # None of the personal hooks in data/hooks/ runs
    window.LAST_PLAYED_MARKER = TMP / "last_played"
    window.LAST_FOCUSED_MARKER = TMP / "last_focused"

    class NoSweeper:
        def __init__(self, *args, **kwargs):
            from PyQt6.QtCore import QObject, pyqtSignal

            class _Signals(QObject):
                sized = pyqtSignal()
                sizes = pyqtSignal(dict)
            self._signals = _Signals()
            self.sized = self._signals.sized
            self.sizes = self._signals.sizes
        def start(self): pass
        def stop(self): pass

    class NoPoller:
        """Proton Drive synced, nothing transferring (Play waits until it's said so)."""
        def __init__(self, on_status_change, *args, **kwargs):
            self._on_status_change = on_status_change
        def start(self):
            from save.proton_drive import SyncStatus
            self._on_status_change(SyncStatus.OK)
        def stop(self): pass
    window.ProtonPoller = NoPoller
    window.SizeSweeper = NoSweeper  # No sizes asked of Proton Drive or Steam

    class NoChecker:
        """No versions asked of Steam: no game reads Update (the same pictures each run)."""
        def __init__(self, *args, **kwargs):
            from PyQt6.QtCore import QObject, pyqtSignal

            class _Signals(QObject):
                checked = pyqtSignal(object)
            self._signals = _Signals()
            self.checked = self._signals.checked
        def start(self): pass
        def stop(self): pass
        def request(self, game, max_age=None): return False
    window.UpdateChecker = NoChecker


def _stub_time():
    """Everything that moves by itself, or depends on the disks' state."""
    from play import storage
    from ui.widget.play_glow import PlayButtonGlow
    from ui.widget.sidebar import Sidebar

    Sidebar._step_marquee = lambda self: None
    from ui.widget.storage_panel import StoragePanel
    StoragePanel.install_size_loading = lambda self: False  # No ring spinning on Download
    glow_start = PlayButtonGlow.start

    def start_frozen(self):
        glow_start(self)
        self._pulse.stop()
        self._sheen.stop()
    PlayButtonGlow.start = start_frozen

    storage.space = lambda loc: storage.Space(1000 * 10**9, 400 * 10**9) if loc.available else None
    storage.folder_size = lambda path: 12_345_678_900


def start(size=(1280, 720), still=False):
    """(MainWindow, QApplication), shown, the first install scan done."""
    _stub_side_effects()
    if still:
        _stub_time()
    from ui.app import create_app
    from ui.interface.install_watch import InstallWatcher
    from ui.window import MainWindow

    scanned = threading.Event()
    scan = InstallWatcher._scan

    def scan_and_tell(self, roots):
        scan(self, roots)
        scanned.set()
    InstallWatcher._scan = scan_and_tell

    app = create_app()
    window = MainWindow()
    window.resize(*size)
    window.show()
    deadline = time.perf_counter() + 30
    while not scanned.is_set() and time.perf_counter() < deadline:
        pump(app, 10)
    pump(app, 200)  # Its result shown, the first icons loaded
    return window, app


def pump(app, ms=0):
    """Run the event loop for ms (at least once)."""
    end = time.perf_counter() + ms / 1000
    app.processEvents()
    while time.perf_counter() < end:
        app.processEvents()
        time.sleep(0.002)


def settle(window, app, ms=200):
    """Wait for everything delayed to have happened: ms of event loop (longer than
    the icons' 100 ms after a list rebuild), and the art still being decoded."""
    pump(app, ms)
    deadline = time.perf_counter() + 10
    while getattr(window.art_service, "busy", False) and time.perf_counter() < deadline:
        pump(app, 10)
    pump(app)


def finish(window):
    """Close without the "job running" question, and exit right away (daemon
    threads, SDL)."""
    window.storage_service._jobs.clear()
    window.close()
    sys.stdout.flush()
    os._exit(0)
