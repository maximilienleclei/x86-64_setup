"""ArtService: a page's hero and logo arrive together, decoded off the UI thread."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtGui import QColor, QImage
from PyQt6.QtWidgets import QApplication

from library import Game
from ui.interface import art as art_mod
from ui.interface.image import read_image


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def art_files(tmp_path, monkeypatch):
    """art/data in a temp folder: {(art type, normalized title): file}. Nothing
    is ever downloaded: art without a file doesn't exist."""
    files = {}

    def add(art_type: str, title: str, width: int = 64, height: int = 32):
        path = tmp_path / f"{art_type}_{title}.png"
        image = QImage(width, height, QImage.Format.Format_ARGB32)
        image.fill(QColor("red"))
        image.save(str(path))
        files[(art_type, title)] = path

    monkeypatch.setattr(art_mod, "get_art_path", lambda art_type, title: files.get((art_type, title)))
    monkeypatch.setattr(art_mod, "fetch_art", lambda art_type, _, title: files.get((art_type, title)))
    return add


def _game(title: str, game_id: int = 1) -> Game:
    return Game(id=game_id, title=title, normalized_title=title)


def _wait(predicate, timeout=5.0):
    app = QApplication.instance()
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)
    return predicate()


@pytest.fixture
def service(app):
    service = art_mod.ArtService()
    service.pages, service.pieces = [], []
    service.page_art_loaded.connect(lambda *args: service.pages.append(args))
    service.art_loaded.connect(lambda *args: service.pieces.append(args))
    yield service
    service.cancel_all()


def test_page_art_arrives_in_one_signal(service, art_files):
    art_files("hero", "doom", 640, 200)
    art_files("logo", "doom")
    service.load_page_art(_game("doom"))
    assert service.pages == [] and service.busy  # Decoded in the background
    assert _wait(lambda: service.pages)
    (game_id, hero, logo), = service.pages
    assert game_id == 1 and hero.width() == 640 and logo.width() == 64
    assert _wait(lambda: not service.busy) and service.pieces == []


def test_page_art_seen_before_arrives_right_away(service, art_files):
    art_files("hero", "doom")
    service.load_page_art(_game("doom"))
    assert _wait(lambda: len(service.pages) == 1 and not service.busy)
    service.load_page_art(_game("doom"))  # In memory now
    assert len(service.pages) == 2 and service.pages[1][1] is service.pages[0][1]


def test_game_without_art_gets_an_empty_page_right_away(service, art_files):
    service.load_page_art(_game("doom"))
    assert service.pages == [(1, None, None)]
    assert _wait(lambda: not service.busy) and service.pieces == []


def test_only_the_last_page_asked_for_is_announced(service, art_files):
    art_files("hero", "doom")
    art_files("hero", "quake")
    service.load_page_art(_game("doom", 1))
    service.load_page_art(_game("quake", 2))
    assert _wait(lambda: not service.busy)
    assert [page[0] for page in service.pages] == [2]


def test_waiting_for_page_art_decodes_it_right_here(service, art_files):
    art_files("hero", "doom")
    art_files("logo", "doom")
    service.load_page_art(_game("doom"), wait=True)
    assert len(service.pages) == 1 and service.pages[0][1] is not None and not service.busy
    QApplication.instance().processEvents()
    assert len(service.pages) == 1 and service.pieces == []  # Nothing announced twice


def test_icons_arrive_one_by_one(service, art_files):
    art_files("icon", "doom")
    art_files("icon", "quake")
    games = [_game("doom", 1), _game("quake", 2), _game("no icon", 3)]
    service.load_icons(games)
    service.load_icons(games)  # Already on their way: not loaded twice
    assert service.pieces == []
    assert _wait(lambda: not service.busy)
    assert [(art_type, game_id) for art_type, game_id, _ in service.pieces] == [("icon", 1), ("icon", 2)]


def test_waiting_for_icons_decodes_them_right_here(service, art_files):
    art_files("icon", "doom")
    service.load_icons([_game("doom", 1), _game("no icon", 2)], wait=True)
    assert [(art_type, game_id) for art_type, game_id, _ in service.pieces] == [("icon", 1)]


def test_cancelled_art_is_never_announced(service, art_files):
    art_files("hero", "doom")
    art_files("icon", "doom")
    service.load_page_art(_game("doom"))
    service.load_icons([_game("doom")])
    service.cancel_all()
    time.sleep(0.2)
    QApplication.instance().processEvents()
    assert service.pages == [] and service.pieces == [] and not service.busy


def test_art_picked_by_the_user_is_announced_and_remembered(service, art_files):
    game = _game("doom")
    picked = art_mod.QPixmap(10, 10)
    service.set_art("logo", game, picked)
    (art_type, game_id, pixmap), = service.pieces
    assert (art_type, game_id, pixmap.cacheKey()) == ("logo", 1, picked.cacheKey())
    service.load_page_art(game)
    (game_id, hero, logo), = service.pages
    assert hero is None and logo.cacheKey() == picked.cacheKey()


def test_pixmap_cache_drops_the_least_recently_used():
    cache = art_mod._PixmapCache(max_bytes=3 * 10 * 10 * 4)
    pixmaps = {name: art_mod.QPixmap(10, 10) for name in "abcd"}
    for name in "abc":
        cache.put((name,), pixmaps[name])
    assert cache.get(("a",)) is pixmaps["a"]  # Used: "b" is now the oldest
    cache.put(("d",), pixmaps["d"])
    assert cache.get(("b",)) is None
    assert all(cache.get((name,)) is pixmaps[name] for name in "acd")


def test_read_image_scales_big_images_down_and_reads_bytes(app, tmp_path):
    path = tmp_path / "big.png"
    image = QImage(400, 100, QImage.Format.Format_ARGB32)
    image.fill(QColor("blue"))
    image.save(str(path))
    from PyQt6.QtCore import QSize
    assert read_image(str(path)).width() == 400
    small = read_image(str(path), max_size=QSize(200, 200))
    assert (small.width(), small.height()) == (200, 50)
    assert read_image(path.read_bytes()).width() == 400
    assert read_image(b"not an image").isNull()
