"""LRU cache for cover art pixmaps."""

import logging
from PyQt6.QtGui import QPixmap

log = logging.getLogger("launcher.cover_art_cache")


class ArtCache:
    """LRU cache for cover art with eviction policies."""

    def __init__(self, max_items: int = 50):
        self._cache: dict[int, QPixmap] = {}
        self._max_items = max_items
        self._access_order: list[int] = []  # LRU tracking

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
                log.debug(f"ArtCache: evicted game {oldest_id}")

        self._cache[game_id] = pixmap
        self._access_order.append(game_id)

    def clear(self):
        """Clear all cached items."""
        self._cache.clear()
        self._access_order.clear()

    def __contains__(self, game_id: int) -> bool:
        return game_id in self._cache

    def __len__(self) -> int:
        return len(self._cache)


class SingleItemCache:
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

    def evict(self):
        """Clear the cached item."""
        self._game_id = None
        self._pixmap = None

    @property
    def current_game_id(self) -> int | None:
        return self._game_id

    @property
    def current_pixmap(self) -> QPixmap | None:
        return self._pixmap
