"""Qt wrapper for artwork loading - fetches in background, emits QPixmap.

Includes LRU memory caching for icons (max 50 items) and single-item
caching for heroes/logos/grids (only current game is kept in memory).
"""

import logging
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QPixmap

from .background import BackgroundWorker
from .image import icon_pixel_size, load_pixmap, load_pixmap_from_data
from art.util import fetch_hero, fetch_icon, fetch_logo, fetch_grid, get_art_path

log = logging.getLogger("ui.interface.art")


class _IconCache:
    """LRU cache for icon pixmaps."""

    def __init__(self, max_items: int = 50):
        self._cache: dict[int, QPixmap] = {}
        self._max_items = max_items
        self._access_order: list[int] = []

    def get(self, game_id: int) -> QPixmap | None:
        """Get cached pixmap, updating LRU order."""
        if game_id not in self._cache:
            return None
        # Update LRU order
        if game_id in self._access_order:
            self._access_order.remove(game_id)
        self._access_order.append(game_id)
        return self._cache[game_id]

    def put(self, game_id: int, pixmap: QPixmap):
        """Add pixmap to cache, evicting oldest if at capacity."""
        # Evict oldest if at capacity
        while len(self._cache) >= self._max_items and self._access_order:
            oldest_id = self._access_order.pop(0)
            if oldest_id in self._cache:
                del self._cache[oldest_id]
                log.debug(f"IconCache: evicted game {oldest_id}")

        self._cache[game_id] = pixmap
        self._access_order.append(game_id)

    def clear(self):
        """Clear all cached items."""
        self._cache.clear()
        self._access_order.clear()

    def __contains__(self, game_id: int) -> bool:
        return game_id in self._cache


class _SingleItemCache:
    """Cache that holds only one item at a time (for heroes/logos)."""

    def __init__(self):
        self._game_id: int | None = None
        self._pixmap: QPixmap | None = None

    def get(self, game_id: int) -> QPixmap | None:
        """Get cached pixmap if it matches the game_id."""
        if self._game_id == game_id and self._pixmap:
            return self._pixmap
        return None

    def put(self, game_id: int, pixmap: QPixmap):
        """Set the cached item, evicting previous."""
        if self._game_id is not None and self._game_id != game_id:
            log.debug(f"SingleItemCache: evicting game {self._game_id}")
        self._game_id = game_id
        self._pixmap = pixmap

    def clear(self):
        """Clear the cached item."""
        self._game_id = None
        self._pixmap = None


class _FetchWorker(BackgroundWorker):
    """Background worker for fetching art (abandoned, not waited for, on quit)."""

    finished = pyqtSignal(int, str, bytes)  # game_id, art_type, data

    def __init__(self, game_id: int, title: str, normalized_title: str, art_type: str):
        super().__init__()
        self.game_id = game_id
        self.title = title
        self.normalized_title = normalized_title
        self.art_type = art_type

    _FETCH_FN = {"hero": fetch_hero, "icon": fetch_icon, "logo": fetch_logo, "grid": fetch_grid}

    def run(self):
        fetch_fn = self._FETCH_FN.get(self.art_type)
        if not fetch_fn:
            return
        data = fetch_fn(self.title, self.normalized_title)
        if data:
            self.finished.emit(self.game_id, self.art_type, data)


class ArtService(QObject):
    """Loads artwork in background threads, emits QPixmap via signals.

    Uses LRU caching for icons (keeps up to 50 in memory) and single-item
    caching for heroes/logos (only the currently selected game).
    """

    hero_loaded = pyqtSignal(int, QPixmap)  # game_id, pixmap
    icon_loaded = pyqtSignal(int, QPixmap)
    logo_loaded = pyqtSignal(int, QPixmap)
    grid_loaded = pyqtSignal(int, QPixmap)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._workers: list[_FetchWorker] = []

        # Memory caches
        self._icon_cache = _IconCache(max_items=50)
        self._icon_dpr = 1.0  # Device pixel ratio of the screen showing the sidebar
        self._hero_cache = _SingleItemCache()
        self._logo_cache = _SingleItemCache()
        self._grid_cache = _SingleItemCache()

        # Dispatch tables for art types
        self._caches = {
            "hero": self._hero_cache,
            "icon": self._icon_cache,
            "logo": self._logo_cache,
            "grid": self._grid_cache,
        }
        self._signals = {
            "hero": self.hero_loaded,
            "icon": self.icon_loaded,
            "logo": self.logo_loaded,
            "grid": self.grid_loaded,
        }

    def _load_art(self, art_type: str, game_id: int, title: str, normalized_title: str):
        """Generic art loader — checks memory cache, disk cache, then fetches."""
        cache = self._caches[art_type]
        signal = self._signals[art_type]

        cached = cache.get(game_id)
        if cached:
            signal.emit(game_id, cached)
            return

        path = get_art_path(art_type, normalized_title)
        if path:
            pixmap = load_pixmap(str(path), self._min_size(art_type))
            if not pixmap.isNull():
                cache.put(game_id, pixmap)
                signal.emit(game_id, pixmap)
                return

        self._start_worker(game_id, title, normalized_title, art_type)

    def load_hero(self, game_id: int, title: str, normalized_title: str):
        self._load_art("hero", game_id, title, normalized_title)

    def load_icon(self, game_id: int, title: str, normalized_title: str):
        self._load_art("icon", game_id, title, normalized_title)

    def load_logo(self, game_id: int, title: str, normalized_title: str):
        self._load_art("logo", game_id, title, normalized_title)

    def load_grid(self, game_id: int, title: str, normalized_title: str):
        self._load_art("grid", game_id, title, normalized_title)

    def _start_worker(self, game_id: int, title: str, normalized_title: str, art_type: str):
        worker = _FetchWorker(game_id, title, normalized_title, art_type)
        worker.finished.connect(self._on_worker_finished)
        worker.finished.connect(lambda: self._cleanup_worker(worker))
        self._workers.append(worker)
        worker.start()

    def _on_worker_finished(self, game_id: int, art_type: str, data: bytes):
        pixmap = load_pixmap_from_data(data, self._min_size(art_type))
        if pixmap.isNull():
            log.warning(f"Failed to decode {art_type} pixmap for game {game_id}")
            return
        self._caches[art_type].put(game_id, pixmap)
        self._signals[art_type].emit(game_id, pixmap)

    def _cleanup_worker(self, worker: _FetchWorker):
        if worker in self._workers:
            self._workers.remove(worker)

    def cancel_all(self):
        """Cancel all pending loads: their results are dropped (see BackgroundWorker)."""
        for worker in self._workers:
            worker.abandon()
        self._workers.clear()

    def _min_size(self, art_type: str) -> int:
        """Icons are loaded at the sidebar's current resolution; other art at full size."""
        return icon_pixel_size(self._icon_dpr) if art_type == "icon" else 0

    def set_icon_dpr(self, dpr: float) -> bool:
        """Set the live device pixel ratio for icons. Returns True if it changed
        (cached icons are dropped so they reload at the new resolution)."""
        if dpr == self._icon_dpr:
            return False
        log.info(f"Icon DPR {self._icon_dpr} -> {dpr} ({icon_pixel_size(dpr)}px icons)")
        self._icon_dpr = dpr
        self._icon_cache.clear()
        return True

    def clear_caches(self):
        """Clear all memory caches."""
        self._icon_cache.clear()
        self._hero_cache.clear()
        self._logo_cache.clear()
        self._grid_cache.clear()

    def update_art(self, art_type: str, game_id: int, pixmap: QPixmap):
        """Update art cache with a new pixmap (e.g., after user picks new art)."""
        self._caches[art_type].put(game_id, pixmap)

    def update_icon(self, game_id: int, pixmap: QPixmap):
        self.update_art("icon", game_id, pixmap)

    def update_hero(self, game_id: int, pixmap: QPixmap):
        self.update_art("hero", game_id, pixmap)

    def update_logo(self, game_id: int, pixmap: QPixmap):
        self.update_art("logo", game_id, pixmap)

    def update_grid(self, game_id: int, pixmap: QPixmap):
        self.update_art("grid", game_id, pixmap)
