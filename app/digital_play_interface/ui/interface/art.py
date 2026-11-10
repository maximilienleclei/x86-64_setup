"""Qt wrapper for artwork loading: emits QPixmaps, never freezes the interface.

Art types (art.util.ART_TYPES): "hero", "icon", "logo".

- A game's page art (hero + logo) is read and decoded in background threads
  (some are 10000 px wide and take half a second) and arrives in ONE signal,
  page_art_loaded, so the page's art changes in one go. Art the page has seen
  recently is kept in memory (PAGE_CACHE_BYTES) and arrives straight away.
- Icons are small: decoded right away when they're on disk.
- Art that isn't on disk yet is downloaded from SteamGridDB in the background
  and arrives later, piece by piece, as art_loaded.

Threads only ever handle QImages; they become QPixmaps in the UI thread.
"""

import logging
from collections import OrderedDict

from PyQt6.QtCore import QObject, QSize, pyqtSignal
from PyQt6.QtGui import QImage, QPixmap

from art.util import fetch_art, get_art_path
from library import Game
from .background import BackgroundWorker
from .image import icon_pixel_size, read_image

log = logging.getLogger("ui.interface.art")

PAGE_ART_TYPES = ("hero", "logo")
PAGE_CACHE_BYTES = 192 * 1024 * 1024  # Heroes and logos kept in memory (a 1920x620 hero: 5 MB)
# Logos are decoded to at most this size (some are over 10000 px wide: 240 MB in
# memory, and slow to scale each time the window is resized). The whole
# interface is laid out at 1280x720 (ScaledHost): this is all of it at 300%.
LOGO_MAX_SIZE = QSize(3840, 2160)


class _PixmapCache:
    """The most recently used pixmaps, up to max_bytes of them (always at least one)."""

    def __init__(self, max_bytes: int):
        self._max_bytes = max_bytes
        self._pixmaps: OrderedDict[tuple, QPixmap] = OrderedDict()

    @staticmethod
    def _bytes(pixmap: QPixmap) -> int:
        return pixmap.width() * pixmap.height() * 4

    def get(self, key: tuple) -> QPixmap | None:
        pixmap = self._pixmaps.get(key)
        if pixmap is not None:
            self._pixmaps.move_to_end(key)
        return pixmap

    def put(self, key: tuple, pixmap: QPixmap):
        self._pixmaps[key] = pixmap
        self._pixmaps.move_to_end(key)
        while len(self._pixmaps) > 1 and sum(map(self._bytes, self._pixmaps.values())) > self._max_bytes:
            self._pixmaps.popitem(last=False)

    def clear(self):
        self._pixmaps.clear()


class _ArtJob(BackgroundWorker):
    """Reads one piece of a game's art (from art/data, else SteamGridDB) and
    decodes it. Abandoned, not waited for, on quit."""

    done = pyqtSignal(object)  # This job; job.image is null if there's no such art

    def __init__(self, game: Game, art_type: str, min_size: int, max_size: QSize | None):
        super().__init__()
        self.game = game
        self.art_type = art_type
        self.image = QImage()
        self._min_size = min_size
        self._max_size = max_size

    def run(self):
        try:
            path = fetch_art(self.art_type, self.game.title, self.game.normalized_title)
            if path:
                self.image = read_image(str(path), self._min_size, self._max_size)
        except Exception as e:  # Whatever happens, `done` is emitted: a page waits for it
            log.warning(f"Loading the {self.art_type} of '{self.game.name}' failed: {e}")
        self.done.emit(self)


class _PageRequest:
    """The page art being loaded: the pieces it has, and those it waits for."""

    def __init__(self, game: Game):
        self.game = game
        self.pixmaps: dict[str, QPixmap | None] = dict.fromkeys(PAGE_ART_TYPES)
        self.waiting: set[str] = set()


class ArtService(QObject):
    """See the module docstring."""

    # Game id, hero, logo (QPixmap, or None: the game has none, or not yet)
    page_art_loaded = pyqtSignal(int, object, object)
    # Art type, game id, pixmap: one piece (an icon; art just downloaded or picked by the user)
    art_loaded = pyqtSignal(str, int, QPixmap)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._jobs: list[_ArtJob] = []
        self._page: _PageRequest | None = None
        self._page_cache = _PixmapCache(PAGE_CACHE_BYTES)
        self._icon_dpr = 1.0  # Device pixel ratio of the screen showing the sidebar

    # --- loading ---

    def load_page_art(self, game: Game):
        """Hero and logo of a game's page -> page_art_loaded, once: right now if
        they're in memory (or the game has none), else when they're decoded."""
        request = _PageRequest(game)
        self._page = request
        for art_type in PAGE_ART_TYPES:
            cached = self._page_cache.get((art_type, game.id))
            if cached is not None:
                request.pixmaps[art_type] = cached
            elif get_art_path(art_type, game.normalized_title):
                request.waiting.add(art_type)
                self._start_job(game, art_type)
            else:
                self._start_job(game, art_type)  # Downloaded: arrives later (art_loaded), if ever
        self._finish_page(request)

    def wait_for_page_art(self):
        """Block until the page art being loaded has arrived (page_art_loaded
        emitted). Only for startup, so the window opens with its art; anywhere
        else this would freeze the interface."""
        page = self._page
        if page is None:
            return
        for job in list(self._jobs):
            if job.game.id == page.game.id and job.art_type in page.waiting:
                job.join()
                self._on_job_done(job)  # Now, not when the event loop delivers its `done`

    def load_icon(self, game: Game):
        """A game's sidebar icon -> art_loaded."""
        path = get_art_path("icon", game.normalized_title)
        if path:
            pixmap = QPixmap.fromImage(read_image(str(path), self._min_size("icon")))
            if not pixmap.isNull():
                self.art_loaded.emit("icon", game.id, pixmap)
                return
        self._start_job(game, "icon")

    def set_art(self, art_type: str, game: Game, pixmap: QPixmap):
        """New art for a game (picked by the user) -> art_loaded."""
        if art_type in PAGE_ART_TYPES:
            self._page_cache.put((art_type, game.id), pixmap)
        self.art_loaded.emit(art_type, game.id, pixmap)

    @property
    def busy(self) -> bool:
        """Art is being read, decoded or downloaded."""
        return bool(self._jobs)

    def cancel_all(self):
        """Drop everything being loaded (see BackgroundWorker.abandon)."""
        for job in self._jobs:
            job.abandon()
        self._jobs.clear()
        self._page = None

    # --- icon resolution ---

    def set_icon_dpr(self, dpr: float) -> bool:
        """Set the live device pixel ratio for icons. Returns True if it changed
        (icons then have to be loaded again, at the new resolution)."""
        if dpr == self._icon_dpr:
            return False
        log.info(f"Icon DPR {self._icon_dpr} -> {dpr} ({icon_pixel_size(dpr)}px icons)")
        self._icon_dpr = dpr
        return True

    def _min_size(self, art_type: str) -> int:
        """Icons are loaded at the sidebar's current resolution; other art at full size."""
        return icon_pixel_size(self._icon_dpr) if art_type == "icon" else 0

    # --- jobs ---

    def _start_job(self, game: Game, art_type: str):
        if any(job.game.id == game.id and job.art_type == art_type for job in self._jobs):
            return  # Already on its way
        max_size = LOGO_MAX_SIZE if art_type == "logo" else None
        job = _ArtJob(game, art_type, self._min_size(art_type), max_size)
        job.done.connect(self._on_job_done)
        self._jobs.append(job)
        job.start()

    def _on_job_done(self, job: _ArtJob):
        if job not in self._jobs:
            return  # Cancelled, or handled already (wait_for_page_art)
        self._jobs.remove(job)
        pixmap = QPixmap.fromImage(job.image)
        found = not pixmap.isNull()
        if found and job.art_type in PAGE_ART_TYPES:
            self._page_cache.put((job.art_type, job.game.id), pixmap)

        page = self._page
        if page is not None and page.game.id == job.game.id and job.art_type in page.pixmaps:
            # A piece of the page being loaded: announced with the rest of it
            page.waiting.discard(job.art_type)
            if found:
                page.pixmaps[job.art_type] = pixmap
            self._finish_page(page)
        elif found:
            self.art_loaded.emit(job.art_type, job.game.id, pixmap)

    def _finish_page(self, request: _PageRequest):
        if request is self._page and not request.waiting:
            self._page = None
            self.page_art_loaded.emit(
                request.game.id, request.pixmaps["hero"], request.pixmaps["logo"])
