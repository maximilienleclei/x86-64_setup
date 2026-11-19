"""Keeps the installed games up to date as game folders change on any drive.

Watches (inotify, via QFileSystemWatcher) every play.scan root and the platform
folders inside it: a game folder/ROM added, removed or renamed there - by the
interface or by hand - rescans just that root, shortly after (DEBOUNCE_MS, so a
burst of changes is one rescan). Drives being mounted / unmounted (plugged in /
out) are seen through /proc/self/mountinfo and rescan the ~/mnt roots.
Nothing is polled: idle drives aren't woken up.

Scans run in a daemon thread; each root's listing is kept, so a rescan only
lists the roots that changed. `updated` carries installed games -> storages.
A scan of the Dropbox content folder also asks Dropbox which games aren't synced
to this machine (play.dropbox_sync: cloud-only games, which Play downloads);
excluding or including one removes or makes it, which rescans the folder. What's in
a platform folder excluded as a whole comes from the Dropbox web API, listed in
another thread (network), after which the Dropbox content folder is rescanned.
"""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PyQt6.QtCore import QObject, QFileSystemWatcher, QSocketNotifier, QTimer, pyqtSignal

from paths import DROPBOX_CONTENT
from play import dropbox_sync, scan
from play.config import install_storages, is_installed, set_scanned
from play.emulator import is_web_game

log = logging.getLogger("ui.interface.install_watch")

DEBOUNCE_MS = 500
MOUNTINFO = "/proc/self/mountinfo"


def installed_storages(games, titles=None) -> dict[str, list[str]]:
    """Installed games -> the storages (play.scan.STORAGES) they're on. Web Browser
    games are always there (no storage). titles: only check these (else all)."""
    installed = {
        g.normalized_title: install_storages(g.normalized_title)
        for g in games
        if (titles is None or g.normalized_title in titles) and is_installed(g.normalized_title)
    }
    installed.update({g.normalized_title: [] for g in games if is_web_game(g)})
    return installed


def watch_paths(root: Path) -> list[Path]:
    """The folders of a root whose entries are games: the root, and its platform
    folders if it holds some."""
    if not root.is_dir():
        return []
    paths = [root]
    if scan._platform_of(root.name) is None:
        paths += [Path(e.path) for e in scan._list(root) if e.is_dir() and scan._platform_of(e.name)]
    return paths


class InstallWatcher(QObject):
    updated = pyqtSignal(dict)       # installed normalized_title -> storage labels
    _watch_changed = pyqtSignal()    # Scan thread -> main thread: re-register the watches

    def __init__(self, games, parent=None):
        super().__init__(parent)
        self._games = list(games)
        self._matcher = None
        self._by_root: dict[Path, list] = {}          # Last listing of each root
        self._watched_by_root: dict[Path, list[Path]] = {}
        self._scan_lock = threading.Lock()            # One scan at a time
        self._state_lock = threading.Lock()
        self._pending: set[Path] = set()
        self._running = False
        self._listing = False  # Excluded Dropbox platform folders being listed (web API)

        self._fs = QFileSystemWatcher(self)
        self._fs.directoryChanged.connect(self._on_directory_changed)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(DEBOUNCE_MS)
        self._debounce.timeout.connect(self._flush)
        self._changed_roots: set[Path] = set()
        self._reset_watches = False  # Mounts changed: watches on unmounted drives are gone
        self._watch_changed.connect(self._update_watches)

        self._mounts = None
        try:
            self._mounts = open(MOUNTINFO)
            self._mounts.read()
            self._mount_notifier = QSocketNotifier(self._mounts.fileno(), QSocketNotifier.Type.Exception, self)
            self._mount_notifier.activated.connect(self._on_mounts_changed)
        except OSError as e:
            log.warning(f"Can't watch mounts: {e}")

    # --- public ---

    def start(self):
        """Full scan (all roots), then keep watching."""
        self.rescan()

    def rescan(self, roots=None, wait: bool = False):
        """Rescan roots (default: all). wait: right here, blocking (from a worker
        thread); else in the background."""
        roots = set(roots) if roots is not None else set(scan.ROOTS)
        if wait:
            self._scan(roots)
            return
        with self._state_lock:
            self._pending |= roots
            if self._running:
                return
            self._running = True
        threading.Thread(target=self._loop, name="InstallWatcher", daemon=True).start()

    def stop(self):
        self._debounce.stop()
        self._fs.removePaths(self._fs.directories())
        if self._mounts:
            self._mount_notifier.setEnabled(False)
            self._mounts.close()
            self._mounts = None

    # --- events (main thread) ---

    def _root_of(self, path: str) -> Path | None:
        p = Path(path)
        for root in scan.ROOTS:
            if p == root or p.parent == root:
                return root
        return None

    def _on_directory_changed(self, path: str):
        root = self._root_of(path)
        if root is not None:
            self._changed_roots.add(root)
            self._debounce.start()

    def _on_mounts_changed(self, *_):
        if self._mounts:
            self._mounts.seek(0)
            self._mounts.read()  # Clears the notification
        self._reset_watches = True
        self._changed_roots |= {r for r in scan.ROOTS if r.is_relative_to(scan.MNT)}
        self._debounce.start()

    def _flush(self):
        roots, self._changed_roots = self._changed_roots, set()
        if roots:
            log.info(f"Game folders changed: rescanning {', '.join(str(r) for r in sorted(roots))}")
            self.rescan(roots)

    def _update_watches(self):
        wanted = {str(p) for paths in self._watched_by_root.values() for p in paths}
        if self._reset_watches:
            self._reset_watches = False
            if self._fs.directories():
                self._fs.removePaths(self._fs.directories())
        current = set(self._fs.directories())
        if current - wanted:
            self._fs.removePaths(list(current - wanted))
        if wanted - current:
            failed = self._fs.addPaths(sorted(wanted - current))
            if failed:
                log.debug(f"Not watched: {failed}")

    # --- scanning (worker thread) ---

    def _list_in_dropbox(self, folders: list):
        """Excluded platform folders' games, from the web API (one listing at a time),
        then the Dropbox content folder again."""
        with self._state_lock:
            if self._listing:
                return
            self._listing = True

        def run():
            try:
                dropbox_sync.listings(folders)
            finally:
                with self._state_lock:
                    self._listing = False
            self.rescan({DROPBOX_CONTENT})
        threading.Thread(target=run, name="DropboxListing", daemon=True).start()

    def _loop(self):
        while True:
            with self._state_lock:
                roots, self._pending = self._pending, set()
                if not roots:
                    self._running = False
                    return
            self._scan(roots)

    def _scan(self, roots: set[Path]):
        with self._scan_lock:
            def list_root(root):
                try:
                    return root, scan.scan_root(root), watch_paths(root)
                except Exception as e:  # Never let one bad drive kill the scan
                    log.warning(f"Scan of {root} failed: {e}")
                    return root, [], []
            with ThreadPoolExecutor(max_workers=max(1, len(roots))) as pool:
                for root, games, paths in pool.map(list_root, roots):
                    self._by_root[root] = games
                    self._watched_by_root[root] = paths
            try:
                if self._matcher is None:
                    self._matcher = scan.Matcher(self._games)
                found = self._matcher.match_all([g for games in self._by_root.values() for g in games])
                if DROPBOX_CONTENT in roots:
                    excluded, stale = dropbox_sync.excluded_entries()
                    if excluded is not None:  # (Dropbox not answering: the last list stays)
                        dropbox_sync.set_cloud_only(self._matcher.match_all(excluded))
                    if stale:
                        self._list_in_dropbox(stale)
                set_scanned(found)
                scan.save_cache(found)
                result = installed_storages(self._games)
            except Exception as e:
                log.warning(f"Install scan failed: {e}")
                return
        try:
            self.updated.emit(result)
            self._watch_changed.emit()
        except RuntimeError:  # Quitting: the watcher is gone
            pass
