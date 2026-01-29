"""Cover art management with lazy loading."""

import hashlib
import logging
from pathlib import Path

from PyQt6.QtCore import QThread, QRunnable, QThreadPool, pyqtSignal, QObject
from PyQt6.QtGui import QPixmap

from .config import get_covers_dir, get_icons_dir, get_logos_dir, Config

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


class SingleArtFetcher(QThread):
    """Fetches art for a single game from SteamGridDB."""

    hero_ready = pyqtSignal(int, object)  # game_id, QPixmap
    icon_ready = pyqtSignal(int, object)  # game_id, QPixmap
    logo_ready = pyqtSignal(int, object)  # game_id, QPixmap

    def __init__(self, game, api_key: str, fetch_hero: bool, fetch_icon: bool, fetch_logo: bool = False, parent=None):
        super().__init__(parent)
        self.game = game
        self.api_key = api_key
        self.fetch_hero = fetch_hero
        self.fetch_icon = fetch_icon
        self.fetch_logo = fetch_logo

    def run(self):
        import requests

        if not self.api_key:
            return

        headers = {"Authorization": f"Bearer {self.api_key}"}
        hash_name = hashlib.md5(self.game.normalized_title.encode()).hexdigest()

        try:
            # Search for game
            search_url = f"https://www.steamgriddb.com/api/v2/search/autocomplete/{self.game.title}"
            response = requests.get(search_url, headers=headers, timeout=10)

            if response.status_code != 200:
                return

            data = response.json()
            if not data.get("success") or not data.get("data"):
                return

            sgdb_game_id = data["data"][0]["id"]

            # Fetch hero
            if self.fetch_hero:
                hero_path = get_covers_dir() / f"{hash_name}.jpg"
                if not hero_path.exists():
                    hero_url = self._fetch_art_url(sgdb_game_id, "heroes", headers, requests)
                    if hero_url:
                        resp = requests.get(hero_url, timeout=15)
                        if resp.status_code == 200:
                            hero_path.write_bytes(resp.content)
                            pixmap = QPixmap()
                            pixmap.loadFromData(resp.content)
                            if not pixmap.isNull():
                                self.hero_ready.emit(self.game.id, pixmap)
                                log.debug(f"SingleArtFetcher: fetched hero for '{self.game.title}'")

            # Fetch icon
            if self.fetch_icon:
                icon_path = get_icons_dir() / f"{hash_name}.png"
                if not icon_path.exists():
                    icon_url = self._fetch_art_url(sgdb_game_id, "icons", headers, requests)
                    if icon_url:
                        resp = requests.get(icon_url, timeout=15)
                        if resp.status_code == 200:
                            icon_path.write_bytes(resp.content)
                            pixmap = QPixmap()
                            pixmap.loadFromData(resp.content)
                            if not pixmap.isNull():
                                self.icon_ready.emit(self.game.id, pixmap)
                                log.debug(f"SingleArtFetcher: fetched icon for '{self.game.title}'")

            # Fetch logo
            if self.fetch_logo:
                logo_path = get_logos_dir() / f"{hash_name}.png"
                if not logo_path.exists():
                    logo_url = self._fetch_art_url(sgdb_game_id, "logos", headers, requests)
                    if logo_url:
                        resp = requests.get(logo_url, timeout=15)
                        if resp.status_code == 200:
                            logo_path.write_bytes(resp.content)
                            pixmap = QPixmap()
                            pixmap.loadFromData(resp.content)
                            if not pixmap.isNull():
                                self.logo_ready.emit(self.game.id, pixmap)
                                log.debug(f"SingleArtFetcher: fetched logo for '{self.game.title}'")

        except Exception as e:
            log.debug(f"SingleArtFetcher: error for '{self.game.title}': {e}")

    def _fetch_art_url(self, sgdb_game_id: int, art_type: str, headers: dict, requests) -> str | None:
        try:
            url = f"https://www.steamgriddb.com/api/v2/{art_type}/game/{sgdb_game_id}"
            params = {"types": "static"}
            response = requests.get(url, headers=headers, params=params, timeout=10)

            if response.status_code != 200:
                return None

            data = response.json()
            if not data.get("success") or not data.get("data"):
                return None

            return data["data"][0]["url"]
        except Exception:
            return None


class ArtSyncThread(QThread):
    """Background thread to sync all missing art for all games."""

    progress = pyqtSignal(int, int, str)  # current, total, game_title
    finished_sync = pyqtSignal(int, int, int)  # heroes_downloaded, icons_downloaded, logos_downloaded

    def __init__(self, games: list, api_key: str, parent=None):
        super().__init__(parent)
        self.games = games
        self.api_key = api_key
        self._stop_requested = False

    def request_stop(self):
        self._stop_requested = True

    def run(self):
        import requests
        import time

        if not self.api_key:
            log.warning("ArtSyncThread: No API key configured, skipping sync")
            return

        headers = {"Authorization": f"Bearer {self.api_key}"}
        heroes_downloaded = 0
        icons_downloaded = 0
        logos_downloaded = 0

        # Find games missing art
        games_to_sync = []
        for game in self.games:
            hash_name = hashlib.md5(game.normalized_title.encode()).hexdigest()
            hero_path = get_covers_dir() / f"{hash_name}.jpg"
            icon_path = get_icons_dir() / f"{hash_name}.png"
            logo_path = get_logos_dir() / f"{hash_name}.png"

            missing_hero = not hero_path.exists()
            missing_icon = not icon_path.exists()
            missing_logo = not logo_path.exists()

            if missing_hero or missing_icon or missing_logo:
                games_to_sync.append((game, hash_name, missing_hero, missing_icon, missing_logo))

        total = len(games_to_sync)
        if total == 0:
            log.info("ArtSyncThread: All art is already downloaded")
            self.finished_sync.emit(0, 0, 0)
            return

        log.info(f"ArtSyncThread: Starting sync for {total} games with missing art")

        for i, (game, hash_name, missing_hero, missing_icon, missing_logo) in enumerate(games_to_sync):
            if self._stop_requested:
                log.info("ArtSyncThread: Stop requested, aborting sync")
                break

            self.progress.emit(i + 1, total, game.title)

            try:
                # Search for game on SteamGridDB
                search_url = f"https://www.steamgriddb.com/api/v2/search/autocomplete/{game.title}"
                response = requests.get(search_url, headers=headers, timeout=10)

                if response.status_code != 200:
                    continue

                data = response.json()
                if not data.get("success") or not data.get("data"):
                    continue

                sgdb_game_id = data["data"][0]["id"]

                # Fetch missing hero
                if missing_hero:
                    hero_path = get_covers_dir() / f"{hash_name}.jpg"
                    hero_url = self._fetch_art_url(sgdb_game_id, "heroes", headers, requests)
                    if hero_url:
                        resp = requests.get(hero_url, timeout=15)
                        if resp.status_code == 200:
                            hero_path.write_bytes(resp.content)
                            heroes_downloaded += 1
                            log.debug(f"ArtSyncThread: downloaded hero for '{game.title}'")

                # Fetch missing icon
                if missing_icon:
                    icon_path = get_icons_dir() / f"{hash_name}.png"
                    icon_url = self._fetch_art_url(sgdb_game_id, "icons", headers, requests)
                    if icon_url:
                        resp = requests.get(icon_url, timeout=15)
                        if resp.status_code == 200:
                            icon_path.write_bytes(resp.content)
                            icons_downloaded += 1
                            log.debug(f"ArtSyncThread: downloaded icon for '{game.title}'")

                # Fetch missing logo
                if missing_logo:
                    logo_path = get_logos_dir() / f"{hash_name}.png"
                    logo_url = self._fetch_art_url(sgdb_game_id, "logos", headers, requests)
                    if logo_url:
                        resp = requests.get(logo_url, timeout=15)
                        if resp.status_code == 200:
                            logo_path.write_bytes(resp.content)
                            logos_downloaded += 1
                            log.debug(f"ArtSyncThread: downloaded logo for '{game.title}'")

                # Small delay to be nice to the API
                time.sleep(0.1)

            except Exception as e:
                log.debug(f"ArtSyncThread: error for '{game.title}': {e}")
                continue

        log.info(f"ArtSyncThread: Sync complete - heroes: {heroes_downloaded}, icons: {icons_downloaded}, logos: {logos_downloaded}")
        self.finished_sync.emit(heroes_downloaded, icons_downloaded, logos_downloaded)

    def _fetch_art_url(self, sgdb_game_id: int, art_type: str, headers: dict, requests) -> str | None:
        try:
            url = f"https://www.steamgriddb.com/api/v2/{art_type}/game/{sgdb_game_id}"
            params = {"types": "static"}
            response = requests.get(url, headers=headers, params=params, timeout=10)

            if response.status_code != 200:
                return None

            data = response.json()
            if not data.get("success") or not data.get("data"):
                return None

            return data["data"][0]["url"]
        except Exception:
            return None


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
        # Only one hero in memory at a time
        self._current_hero_game_id: int | None = None
        self._current_hero: QPixmap | None = None
        # Only one logo in memory at a time (same as hero)
        self._current_logo_game_id: int | None = None
        self._current_logo: QPixmap | None = None
        # Limited icon cache (visible icons only)
        self._icon_cache: dict[int, QPixmap] = {}
        self._max_icons = 50  # Max icons to keep in memory
        self._icon_access_order: list[int] = []  # LRU tracking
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
        # Evict previous hero
        if self._current_hero_game_id is not None and self._current_hero_game_id != game.id:
            log.debug(f"CoverArtManager: evicting hero for game {self._current_hero_game_id}")
            self._current_hero = None
            self._current_hero_game_id = None

        # Return cached if same game
        if self._current_hero_game_id == game.id and self._current_hero:
            return self._current_hero

        # Try to load from disk
        cover_path = self.get_cover_path(game)
        if cover_path.exists():
            pixmap = QPixmap(str(cover_path))
            if not pixmap.isNull():
                self._current_hero = pixmap
                self._current_hero_game_id = game.id
                log.debug(f"CoverArtManager: loaded hero from disk for '{game.title}'")
                return pixmap

        # Not on disk, start fetching
        self._fetch_art(game, fetch_hero=True, fetch_icon=False, fetch_logo=False)
        return None

    def load_icon(self, game) -> QPixmap | None:
        """Load icon for a game, using LRU cache."""
        game_id = game.id

        # Check cache
        if game_id in self._icon_cache:
            # Update LRU order
            if game_id in self._icon_access_order:
                self._icon_access_order.remove(game_id)
            self._icon_access_order.append(game_id)
            return self._icon_cache[game_id]

        # Try to load from disk
        icon_path = self.get_icon_path(game)
        if icon_path.exists():
            pixmap = QPixmap(str(icon_path))
            if not pixmap.isNull():
                self._cache_icon(game_id, pixmap)
                return pixmap

        # Not on disk, start fetching
        self._fetch_art(game, fetch_hero=False, fetch_icon=True, fetch_logo=False)
        return None

    def load_logo(self, game) -> QPixmap | None:
        """Load logo for a game, evicting previous logo from memory."""
        # Evict previous logo
        if self._current_logo_game_id is not None and self._current_logo_game_id != game.id:
            log.debug(f"CoverArtManager: evicting logo for game {self._current_logo_game_id}")
            self._current_logo = None
            self._current_logo_game_id = None

        # Return cached if same game
        if self._current_logo_game_id == game.id and self._current_logo:
            return self._current_logo

        # Try to load from disk
        logo_path = self.get_logo_path(game)
        if logo_path.exists():
            pixmap = QPixmap(str(logo_path))
            if not pixmap.isNull():
                self._current_logo = pixmap
                self._current_logo_game_id = game.id
                log.debug(f"CoverArtManager: loaded logo from disk for '{game.title}'")
                return pixmap

        # Not on disk, start fetching
        self._fetch_art(game, fetch_hero=False, fetch_icon=False, fetch_logo=True)
        return None

    def _cache_icon(self, game_id: int, pixmap: QPixmap):
        """Add icon to cache, evicting old ones if needed."""
        # Evict oldest if at capacity
        while len(self._icon_cache) >= self._max_icons and self._icon_access_order:
            oldest_id = self._icon_access_order.pop(0)
            if oldest_id in self._icon_cache:
                del self._icon_cache[oldest_id]
                log.debug(f"CoverArtManager: evicted icon for game {oldest_id}")

        self._icon_cache[game_id] = pixmap
        self._icon_access_order.append(game_id)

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
        self._current_hero = pixmap
        self._current_hero_game_id = game_id
        self.cover_loaded.emit(game_id, pixmap)

    def _on_icon_fetched(self, game_id: int, pixmap: QPixmap):
        """Handle fetched icon."""
        self._cache_icon(game_id, pixmap)
        self.icon_loaded.emit(game_id, pixmap)

    def _on_logo_fetched(self, game_id: int, pixmap: QPixmap):
        """Handle fetched logo."""
        self._current_logo = pixmap
        self._current_logo_game_id = game_id
        self.logo_loaded.emit(game_id, pixmap)

    def _on_fetch_done(self, game_id: int):
        """Clean up finished fetcher."""
        if game_id in self._fetchers:
            del self._fetchers[game_id]

    def set_cover(self, game, pixmap: QPixmap):
        """Set hero for a game (from picker)."""
        self._current_hero = pixmap
        self._current_hero_game_id = game.id
        self.cover_loaded.emit(game.id, pixmap)

    def set_icon(self, game, pixmap: QPixmap):
        """Set icon for a game (from picker)."""
        self._cache_icon(game.id, pixmap)
        self.icon_loaded.emit(game.id, pixmap)

    def set_logo(self, game, pixmap: QPixmap):
        """Set logo for a game (from picker)."""
        self._current_logo = pixmap
        self._current_logo_game_id = game.id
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
        # Clean up thread reference after QThread fully finishes (not just when run() emits signal)
        self._sync_thread.finished.connect(self._on_sync_thread_finished)
        self._sync_thread.start()
        log.info("CoverArtManager: Started art sync")

    def _on_sync_finished(self, heroes: int, icons: int, logos: int):
        """Handle sync completion signal (emitted during run())."""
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
