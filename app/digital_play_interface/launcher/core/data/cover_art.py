"""Cover art management with lazy loading."""

import hashlib
import logging
from pathlib import Path

from PyQt6.QtCore import QRunnable, QThreadPool, pyqtSignal, QObject
from PyQt6.QtGui import QPixmap

from .launcher_config import get_covers_dir, get_icons_dir, get_logos_dir, Config
from .cover_art_cache import ArtCache, SingleItemCache
from .cover_art_fetcher import SingleArtFetcher, ArtSyncThread

log = logging.getLogger("launcher.cover_art")


class DiskLoadSignals(QObject):
    """Signals for DiskLoader runnable."""
    loaded = pyqtSignal(int, str, object)  # game_id, art_type, QPixmap


class DiskLoader(QRunnable):
    """Loads an image from disk in a background thread."""

    def __init__(self, game_id: int, path: Path, art_type: str):
        super().__init__()
        self.game_id = game_id
        self.path = path
        self.art_type = art_type
        self.signals = DiskLoadSignals()

    def run(self):
        if self.path.exists():
            pixmap = QPixmap(str(self.path))
            if not pixmap.isNull():
                self.signals.loaded.emit(self.game_id, self.art_type, pixmap)


class CoverArtManager(QObject):
    """Manages cover art with lazy loading - only loads what's needed."""

    cover_loaded = pyqtSignal(int, object)  # game_id, QPixmap
    icon_loaded = pyqtSignal(int, object)  # game_id, QPixmap
    logo_loaded = pyqtSignal(int, object)  # game_id, QPixmap
    sync_progress = pyqtSignal(int, int, str)  # current, total, game_title
    sync_finished = pyqtSignal(int, int, int)  # heroes, icons, logos downloaded

    def __init__(self, parent=None):
        super().__init__(parent)
        self.config = Config()
        # Hero cache (one at a time)
        self._hero_cache = SingleItemCache()
        # Logo cache (one at a time)
        self._logo_cache = SingleItemCache()
        # Icon cache (LRU with max 50)
        self._icon_cache = ArtCache(max_items=50)
        # Active fetchers
        self._fetchers: dict[int, SingleArtFetcher] = {}
        # Art sync thread
        self._sync_thread: ArtSyncThread | None = None

    def get_cover_path(self, game) -> Path:
        """Get path for a game's hero image."""
        hash_name = hashlib.md5(game.normalized_title.encode()).hexdigest()
        return get_covers_dir() / f"{hash_name}.jpg"

    def get_icon_path(self, game) -> Path:
        """Get path for a game's icon."""
        hash_name = hashlib.md5(game.normalized_title.encode()).hexdigest()
        return get_icons_dir() / f"{hash_name}.png"

    def get_logo_path(self, game) -> Path:
        """Get path for a game's logo."""
        hash_name = hashlib.md5(game.normalized_title.encode()).hexdigest()
        return get_logos_dir() / f"{hash_name}.png"

    def load_hero(self, game) -> QPixmap | None:
        """Load hero for a game, evicting previous hero from memory."""
        # Return cached if same game
        cached = self._hero_cache.get(game.id)
        if cached:
            return cached

        # Evict previous hero
        if self._hero_cache.current_game_id is not None:
            self._hero_cache.evict()

        # Try to load from disk
        cover_path = self.get_cover_path(game)
        if cover_path.exists():
            pixmap = QPixmap(str(cover_path))
            if not pixmap.isNull():
                self._hero_cache.put(game.id, pixmap)
                log.debug(f"CoverArtManager: loaded hero from disk for '{game.title}'")
                return pixmap

        # Not on disk, start fetching
        self._fetch_art(game, fetch_hero=True, fetch_icon=False, fetch_logo=False)
        return None

    def load_icon(self, game) -> QPixmap | None:
        """Load icon for a game, using LRU cache."""
        # Check cache
        cached = self._icon_cache.get(game.id)
        if cached:
            return cached

        # Try to load from disk
        icon_path = self.get_icon_path(game)
        if icon_path.exists():
            pixmap = QPixmap(str(icon_path))
            if not pixmap.isNull():
                self._icon_cache.put(game.id, pixmap)
                return pixmap

        # Not on disk, start fetching
        self._fetch_art(game, fetch_hero=False, fetch_icon=True, fetch_logo=False)
        return None

    def load_logo(self, game) -> QPixmap | None:
        """Load logo for a game, evicting previous logo from memory."""
        # Return cached if same game
        cached = self._logo_cache.get(game.id)
        if cached:
            return cached

        # Evict previous logo
        if self._logo_cache.current_game_id is not None:
            self._logo_cache.evict()

        # Try to load from disk
        logo_path = self.get_logo_path(game)
        if logo_path.exists():
            pixmap = QPixmap(str(logo_path))
            if not pixmap.isNull():
                self._logo_cache.put(game.id, pixmap)
                log.debug(f"CoverArtManager: loaded logo from disk for '{game.title}'")
                return pixmap

        # Not on disk, start fetching
        self._fetch_art(game, fetch_hero=False, fetch_icon=False, fetch_logo=True)
        return None

    def _fetch_art(self, game, fetch_hero: bool, fetch_icon: bool, fetch_logo: bool):
        """Start background fetch for a game's art."""
        if game.id in self._fetchers:
            return  # Already fetching

        api_key = self.config.steamgriddb_api_key
        if not api_key:
            return

        fetcher = SingleArtFetcher(game, api_key, fetch_hero, fetch_icon, fetch_logo)
        fetcher.hero_ready.connect(self._on_hero_fetched)
        fetcher.icon_ready.connect(self._on_icon_fetched)
        fetcher.logo_ready.connect(self._on_logo_fetched)
        fetcher.finished.connect(lambda: self._on_fetch_done(game.id))
        self._fetchers[game.id] = fetcher
        fetcher.start()

    def _on_hero_fetched(self, game_id: int, pixmap: QPixmap):
        """Handle fetched hero."""
        self._hero_cache.put(game_id, pixmap)
        self.cover_loaded.emit(game_id, pixmap)

    def _on_icon_fetched(self, game_id: int, pixmap: QPixmap):
        """Handle fetched icon."""
        self._icon_cache.put(game_id, pixmap)
        self.icon_loaded.emit(game_id, pixmap)

    def _on_logo_fetched(self, game_id: int, pixmap: QPixmap):
        """Handle fetched logo."""
        self._logo_cache.put(game_id, pixmap)
        self.logo_loaded.emit(game_id, pixmap)

    def _on_fetch_done(self, game_id: int):
        """Clean up finished fetcher."""
        if game_id in self._fetchers:
            del self._fetchers[game_id]

    def set_cover(self, game, pixmap: QPixmap):
        """Set hero for a game (from picker)."""
        self._hero_cache.put(game.id, pixmap)
        self.cover_loaded.emit(game.id, pixmap)

    def set_icon(self, game, pixmap: QPixmap):
        """Set icon for a game (from picker)."""
        self._icon_cache.put(game.id, pixmap)
        self.icon_loaded.emit(game.id, pixmap)

    def set_logo(self, game, pixmap: QPixmap):
        """Set logo for a game (from picker)."""
        self._logo_cache.put(game.id, pixmap)
        self.logo_loaded.emit(game.id, pixmap)

    def start_sync(self, games: list):
        """Start background sync to download all missing art."""
        if self._sync_thread and self._sync_thread.isRunning():
            log.debug("CoverArtManager: Sync already in progress")
            return

        api_key = self.config.steamgriddb_api_key
        if not api_key:
            log.warning("CoverArtManager: No API key, cannot start sync")
            return

        self._sync_thread = ArtSyncThread(games, api_key)
        self._sync_thread.progress.connect(self.sync_progress.emit)
        self._sync_thread.finished_sync.connect(self._on_sync_finished)
        self._sync_thread.finished.connect(self._on_sync_thread_finished)
        self._sync_thread.start()
        log.info("CoverArtManager: Started art sync")

    def _on_sync_finished(self, heroes: int, icons: int, logos: int):
        """Handle sync completion signal."""
        self.sync_finished.emit(heroes, icons, logos)

    def _on_sync_thread_finished(self):
        """Clean up thread after QThread fully finishes."""
        self._sync_thread = None

    def stop(self):
        """Stop all background fetching and sync."""
        # Stop sync thread
        if self._sync_thread and self._sync_thread.isRunning():
            self._sync_thread.request_stop()
            self._sync_thread.wait()
            self._sync_thread = None

        # Stop individual fetchers
        for fetcher in self._fetchers.values():
            if fetcher.isRunning():
                fetcher.terminate()
                fetcher.wait()
        self._fetchers.clear()
