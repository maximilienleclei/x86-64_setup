"""Cover art management with lazy loading."""

import hashlib
import logging
from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal, QObject
from PyQt6.QtGui import QPixmap

from .config import get_covers_dir, get_icons_dir, Config

log = logging.getLogger("launcher.cover_art")


class SingleArtFetcher(QThread):
    """Fetches art for a single game from SteamGridDB."""

    hero_ready = pyqtSignal(int, object)  # game_id, QPixmap
    icon_ready = pyqtSignal(int, object)  # game_id, QPixmap

    def __init__(self, game, api_key: str, fetch_hero: bool, fetch_icon: bool, parent=None):
        super().__init__(parent)
        self.game = game
        self.api_key = api_key
        self.fetch_hero = fetch_hero
        self.fetch_icon = fetch_icon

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


class CoverArtManager(QObject):
    """Manages cover art with lazy loading - only loads what's needed."""

    cover_loaded = pyqtSignal(int, object)  # game_id, QPixmap
    icon_loaded = pyqtSignal(int, object)  # game_id, QPixmap

    def __init__(self, parent=None):
        super().__init__(parent)
        self.config = Config()
        # Only one hero in memory at a time
        self._current_hero_game_id: int | None = None
        self._current_hero: QPixmap | None = None
        # Limited icon cache (visible icons only)
        self._icon_cache: dict[int, QPixmap] = {}
        self._max_icons = 50  # Max icons to keep in memory
        self._icon_access_order: list[int] = []  # LRU tracking
        # Active fetchers
        self._fetchers: dict[int, SingleArtFetcher] = {}

    def get_cover_path(self, game) -> Path:
        """Get path for a game's hero image."""
        hash_name = hashlib.md5(game.normalized_title.encode()).hexdigest()
        return get_covers_dir() / f"{hash_name}.jpg"

    def get_icon_path(self, game) -> Path:
        """Get path for a game's icon."""
        hash_name = hashlib.md5(game.normalized_title.encode()).hexdigest()
        return get_icons_dir() / f"{hash_name}.png"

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
        self._fetch_art(game, fetch_hero=True, fetch_icon=False)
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
        self._fetch_art(game, fetch_hero=False, fetch_icon=True)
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

    def _fetch_art(self, game, fetch_hero: bool, fetch_icon: bool):
        """Start background fetch for a game's art."""
        if game.id in self._fetchers:
            return  # Already fetching

        api_key = self.config.steamgriddb_api_key
        if not api_key:
            return

        fetcher = SingleArtFetcher(game, api_key, fetch_hero, fetch_icon)
        fetcher.hero_ready.connect(self._on_hero_fetched)
        fetcher.icon_ready.connect(self._on_icon_fetched)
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

    def stop(self):
        """Stop all background fetching."""
        for fetcher in self._fetchers.values():
            if fetcher.isRunning():
                fetcher.terminate()
                fetcher.wait()
        self._fetchers.clear()
