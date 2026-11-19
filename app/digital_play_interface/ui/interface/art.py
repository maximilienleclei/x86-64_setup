"""Qt wrapper for artwork loading: emits QPixmaps, never freezes the interface.

Art types (art.util.ART_TYPES): "hero", "icon", "logo".

- A game's page art (hero + logo) is read and decoded in background threads
  (some are 10000 px wide and take half a second) and arrives in ONE signal,
  page_art_loaded, so the page's art changes in one go. Art the page has seen
  recently is kept in memory (PAGE_CACHE_BYTES) and arrives straight away.
- Icons are decoded in the background too, a screenful per thread (some are
  1024 px PNGs: 20 ms each).
- Art that isn't on disk yet is downloaded from SteamGridDB in the background
  and arrives later, piece by piece, as art_loaded.

Threads only ever handle QImages; they become QPixmaps in the UI thread.
"""

import logging
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor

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


def _read_art(game: Game, art_type: str, icon_size: int) -> QImage:
    """A game's art from art/data (else SteamGridDB), decoded. Null: there's none.
    Slow (a download, or up to half a second of decoding)."""
    try:
        path = fetch_art(art_type, game.title, game.normalized_title)
        if path:
            return read_image(str(path), icon_size if art_type == "icon" else 0,
                              LOGO_MAX_SIZE if art_type == "logo" else None)
    except Exception as e:
        log.warning(f"Loading the {art_type} of '{game.name}' failed: {e}")
    return QImage()


class _ArtJob(BackgroundWorker):
    """Reads pieces of art one after the other in a background thread.
    Abandoned, not waited for, on quit."""

    loaded = pyqtSignal(object, str, QImage)  # Game, art type, image (null: no such art)

    def __init__(self, wanted: list[tuple[Game, str]], icon_size: int):
        super().__init__()
        self._wanted = wanted
        self._icon_size = icon_size

    def run(self):
        for game, art_type in self._wanted:
            self.loaded.emit(game, art_type, _read_art(game, art_type, self._icon_size))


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
        self._jobs: list[_ArtJob] = []          # Running (kept alive, abandoned on quit)
        self._loading: set[tuple[int, str]] = set()  # (game id, art type) being loaded
        self._page: _PageRequest | None = None
        self._page_cache = _PixmapCache(PAGE_CACHE_BYTES)
        self._icon_dpr = 1.0  # Device pixel ratio of the screen showing the sidebar

    # --- loading ---

    def load_page_art(self, game: Game, wait: bool = False):
        """Hero and logo of a game's page -> page_art_loaded, once: right now if
        they're in memory (or the game has none), else when they're decoded.

        wait: decode them right here instead (the interface is frozen meanwhile).
        Only for startup, so the window opens with its art.
        """
        request = _PageRequest(game)
        self._page = request
        download = []
        for art_type in PAGE_ART_TYPES:
            cached = self._page_cache.get((art_type, game.id))
            if cached is not None:
                request.pixmaps[art_type] = cached
            elif get_art_path(art_type, game.normalized_title):
                request.waiting.add(art_type)
            else:
                download.append(art_type)  # Arrives later (art_loaded), if ever
        if wait:
            self._load([(game, art_type) for art_type in sorted(request.waiting)], wait=True)
        else:  # Hero and logo each in their own thread: decoded at the same time
            for art_type in sorted(request.waiting):
                self._load([(game, art_type)])
        self._load([(game, art_type) for art_type in download])
        self._finish_page(request)

    def load_icons(self, games: list[Game], wait: bool = False):
        """Sidebar icons of games -> art_loaded, one by one as they're decoded.
        wait: as in load_page_art (the icons that are on disk)."""
        if wait:
            on_disk = [g for g in games if get_art_path("icon", g.normalized_title)]
            self._load([(game, "icon") for game in on_disk], wait=True)
            games = [g for g in games if g not in on_disk]
        self._load([(game, "icon") for game in games])

    def set_art(self, art_type: str, game: Game, pixmap: QPixmap):
        """New art for a game (picked by the user) -> art_loaded."""
        if art_type in PAGE_ART_TYPES:
            self._page_cache.put((art_type, game.id), pixmap)
        self.art_loaded.emit(art_type, game.id, pixmap)

    @property
    def busy(self) -> bool:
        """Art is being read, decoded or downloaded."""
        return bool(self._loading)

    def cancel_all(self):
        """Drop everything being loaded (see BackgroundWorker.abandon)."""
        for job in self._jobs:
            job.abandon()
        self._jobs.clear()
        self._loading.clear()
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

    # --- jobs ---

    def _load(self, wanted: list[tuple[Game, str]], wait: bool = False):
        """Read pieces of art [(game, art type)] -> _on_loaded for each: in one
        background thread, or (wait) right here."""
        wanted = [(game, art_type) for game, art_type in wanted
                  if (game.id, art_type) not in self._loading]  # (Else already on its way)
        if not wanted:
            return
        self._loading.update((game.id, art_type) for game, art_type in wanted)
        icon_size = icon_pixel_size(self._icon_dpr)
        if wait:  # All at the same time (decoding runs on several cores)
            with ThreadPoolExecutor(max_workers=min(8, len(wanted))) as pool:
                images = list(pool.map(lambda piece: _read_art(*piece, icon_size), wanted))
            for (game, art_type), image in zip(wanted, images):
                self._on_loaded(game, art_type, image)
            return
        job = _ArtJob(wanted, icon_size)
        job.loaded.connect(self._on_loaded)
        self._jobs = [j for j in self._jobs if j.isRunning()] + [job]
        job.start()

    def _on_loaded(self, game: Game, art_type: str, image: QImage):
        if (game.id, art_type) not in self._loading:
            return  # Cancelled
        self._loading.discard((game.id, art_type))
        pixmap = QPixmap.fromImage(image)
        found = not pixmap.isNull()
        if found and art_type in PAGE_ART_TYPES:
            self._page_cache.put((art_type, game.id), pixmap)

        page = self._page
        if page is not None and page.game.id == game.id and art_type in page.pixmaps:
            # A piece of the page being loaded: announced with the rest of it
            page.waiting.discard(art_type)
            if found:
                page.pixmaps[art_type] = pixmap
            self._finish_page(page)
        elif found:
            self.art_loaded.emit(art_type, game.id, pixmap)

    def _finish_page(self, request: _PageRequest):
        if request is self._page and not request.waiting:
            self._page = None
            self.page_art_loaded.emit(
                request.game.id, request.pixmaps["hero"], request.pixmaps["logo"])
