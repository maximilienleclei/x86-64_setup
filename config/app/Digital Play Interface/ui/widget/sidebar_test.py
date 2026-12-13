"""Sidebar: a game's squares (where it is, on any machine)."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_a_games_squares_are_this_machines_storages_and_the_other_machines_places(app, monkeypatch):
    from play import storage
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    from ui.widget import sidebar as sidebar_module
    monkeypatch.setattr(sidebar_module, "this_host", lambda: "legion")
    sidebar = sidebar_module.Sidebar()
    try:
        _check(sidebar)
    finally:
        sidebar.deleteLater()  # Gone now, not whenever the garbage collector gets to it (in another test)
        app.processEvents()


def _check(sidebar):
    sidebar.set_installed_games({"celeste": ["proton", "ehdd"]})  # The library here is this machine's Home
    sidebar.set_remote_places({"celeste": {"home:desktop"}, "elden ring": {"nvme"}})
    assert sidebar._places("celeste") == {"home:legion", "ehdd", "home:desktop"}
    assert sidebar._places("elden ring") == {"nvme"}
    assert sidebar._places("hades") is None


def test_the_platform_filter_follows_games_tsvs_platform_then_the_copies_then_the_system(app, monkeypatch):
    from library.registry import Game
    from play import config, scan
    from ui.widget import sidebar as sidebar_module
    monkeypatch.setattr(config, "_scanned", {"pikmin": [("20010914 Nintendo GameCube", "/x/Pikmin.rvz")]})
    monkeypatch.setattr(scan, "_platform_dates", {"Nintendo GameCube": "20010914", "Nintendo Wii": "20061119"})
    games = [Game(id=1, title="Wii Play", normalized_title="wii play", system="Dolphin", platform="Nintendo Wii",
                  release_date="2006-12-08"),
             Game(id=2, title="Pikmin", normalized_title="pikmin", system="Dolphin"),  # Its copy's
             Game(id=3, title="F-Zero GX", normalized_title="f-zero gx", system="Dolphin",  # Either
                  release_date="2003-07-25"),
             Game(id=4, title="Mother", normalized_title="mother", system="Mesen")]
    sidebar = sidebar_module.Sidebar()
    try:
        sidebar.set_games(games)
        f = sidebar.source_filter
        items = [f.itemText(i) for i in range(f.count())]
        platforms = items[items.index("── Platforms ──") + 1:items.index("── Sources ──")]
        # By release (their folders' dates), one without a folder last
        assert platforms == ["Nintendo GameCube (2)", "Nintendo Wii (2)", "Family Computer (1)"]
        wii = sidebar._filter_games(sidebar_module.FILTER_PLATFORM_PREFIX + "Nintendo Wii")
        assert sorted(g.title for g in wii) == ["F-Zero GX", "Wii Play"]
        sidebar.source_filter.setCurrentIndex(items.index("Nintendo Wii (2)"))  # Its games by release
        shown = [sidebar.game_list.item(r).text() for r in range(sidebar.game_list.count())]
        assert shown == ["F-Zero GX", "Wii Play"]
    finally:
        sidebar.deleteLater()
        app.processEvents()
