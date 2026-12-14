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
        # By release (their folders' dates), one without a folder last
        assert sidebar.platform_bar._platforms == ["Nintendo GameCube", "Nintendo Wii", "Family Computer"]
        sidebar.platform_bar.choose("platform", "Nintendo Wii")
        sidebar.filter_bar.choose("order", sidebar_module.FILTER_DATE)  # Its games by release
        shown = [sidebar.game_list.item(r).text() for r in range(sidebar.game_list.count())]
        assert shown == ["F-Zero GX", "Wii Play"]
        sidebar.platform_bar.choose("platform", "Nintendo Wii")  # Chosen again: every platform
        assert sidebar.game_list.count() == 4
    finally:
        sidebar.deleteLater()
        app.processEvents()


def test_the_filter_combines_its_order_platform_and_source(app, monkeypatch):
    from library.registry import Game, Ranking
    from play import scan
    from ui.widget import sidebar as sidebar_module
    from ui.widget.filter_bar import FILTER_TOP_5
    monkeypatch.setattr(scan, "_platform_dates", {"PlayStation 2": "20000304", "Windows": "19851120"})

    def game(i, title, system, ranks):
        return Game(id=i, title=title, name=title, normalized_title=title.lower(), system=system,
                    rankings=[Ranking(source, rank) for source, rank in ranks.items()])
    games = [game(1, "Okami", "PCSX2", {"hltb_avg_rating": 3, "steamdb_avg_rating": 40}),
             game(2, "Shadow of the Colossus", "PCSX2", {"hltb_avg_rating": 8}),
             game(3, "Hades", "Windows", {"hltb_avg_rating": 1, "steamdb_avg_rating": 2}),
             game(4, "Celeste", "Windows", {"steamdb_avg_rating": 9})]
    sidebar = sidebar_module.Sidebar()
    try:
        sidebar.set_games(games)
        f = sidebar.filter_bar

        def shown():
            return [sidebar.game_list.item(r).text() for r in range(sidebar.game_list.count())]
        assert shown() == ["Hades", "Okami", "Celeste", "Shadow of the Colossus"]  # On most sources first
        f.choose("order", FILTER_TOP_5)
        assert shown() == ["Hades", "Okami"]  # Best rank 1-5, on any source
        sidebar.platform_bar.choose("platform", "PlayStation 2")
        assert shown() == ["Okami"]
        sidebar.source_bar.choose("source", "steamdb_avg_rating")
        assert shown() == []  # Okami is 40th there
        sidebar.platform_bar.choose("platform", "PlayStation 2")  # Every platform again
        assert shown() == ["Hades"]
        f.choose("order", None)
        assert shown() == ["Hades", "Celeste", "Okami"]  # That source's ranking
        sidebar.reveal_game(games[1])  # Not shown: the filter lets everything through again
        assert (f.order, sidebar.platform_bar.platform, sidebar.source_bar.source) == (None, None, None)
        assert len(shown()) == 4
    finally:
        sidebar.deleteLater()
        app.processEvents()
