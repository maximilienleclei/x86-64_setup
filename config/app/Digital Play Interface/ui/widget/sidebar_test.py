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


def test_a_places_games_with_the_platform_and_order_as_they_are(app):
    from library.registry import Game
    from ui.widget import sidebar as sidebar_module
    games = [Game(id=i, title=t, normalized_title=t.lower(), system="Dolphin", platform=p, release_date=d)
             for i, (t, p, d) in enumerate([
                 ("Pikmin", "Nintendo GameCube", "2001"), ("Wii Play", "Nintendo Wii", "2006"),
                 ("F-Zero GX", "Nintendo GameCube", "2003"), ("Luigi", "Nintendo GameCube", "2002")])]
    sidebar = sidebar_module.Sidebar()
    changes = []
    sidebar.place_changed.connect(changes.append)

    def shown():
        return [sidebar.game_list.item(r).text() for r in range(sidebar.game_list.count())]
    try:
        sidebar.set_games(games)
        sidebar.filter_bar.choose("order", sidebar_module.FILTER_DATE)
        sidebar.set_installed_games({"pikmin": ["hdd"]})
        sidebar.set_remote_places({"f-zero gx": {"nvme"}, "wii play": {"nvme"}, "pikmin": {"nvme"}})
        sidebar.toggle_place("nvme")
        assert shown() == ["Pikmin", "F-Zero GX", "Wii Play"]  # By date still
        sidebar.platform_bar.choose("platform", "Nintendo GameCube")
        assert shown() == ["Pikmin", "F-Zero GX"] and sidebar.place == "nvme"
        sidebar.set_remote_places({"f-zero gx": {"nvme"}, "luigi": {"nvme"}})  # Deleted there, another added
        assert shown() == ["Luigi", "F-Zero GX"]
        sidebar.toggle_place("hdd")  # Another place instead
        assert shown() == ["Pikmin"]
        sidebar.toggle_place("hdd")  # Again: every place's, the platform kept
        assert shown() == ["Pikmin", "Luigi", "F-Zero GX"]
        sidebar.toggle_place("hdd")
        assert sidebar.clear_filters() and len(shown()) == 4
        sidebar.toggle_place("hdd")
        sidebar.reveal_game(games[1])  # Hidden by it: shown
        assert sidebar.place is None and len(shown()) == 4
        assert changes == ["nvme", "hdd", None, "hdd", None, "hdd", None]
    finally:
        sidebar.deleteLater()
        app.processEvents()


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
        sidebar.filter_bar.choose("order", sidebar_module.FILTER_DATE)  # Again: newest first
        assert [sidebar.game_list.item(r).text() for r in range(sidebar.game_list.count())] == ["Wii Play", "F-Zero GX"]
        sidebar.platform_bar.choose("platform", "Nintendo Wii")  # Chosen again: every platform
        assert sidebar.game_list.count() == 4
    finally:
        sidebar.deleteLater()
        app.processEvents()


def test_the_filter_combines_its_order_and_platform(app, monkeypatch):
    from library.registry import Game, Ranking
    from play import scan
    from ui.widget import sidebar as sidebar_module
    from ui.widget.filter_bar import FILTER_ALPHABETICAL, FILTER_SIZE, FILTER_UPDATING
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
        f.choose("order", FILTER_UPDATING)
        assert shown() == []  # No storage job
        sidebar.set_storage_jobs(["okami", "celeste"])  # Okami's running, Celeste's waiting
        assert shown() == ["Okami", "Celeste"]
        sidebar.set_storage_jobs(["celeste"])  # Okami's done
        assert shown() == ["Celeste"]
        f.choose("order", FILTER_SIZE)
        assert shown() == ["Celeste", "Hades", "Okami", "Shadow of the Colossus"]  # No size known yet: A-Z
        sidebar.set_game_sizes({"okami": 5, "hades": 9, "shadow of the colossus": 7})
        assert shown() == ["Hades", "Shadow of the Colossus", "Okami", "Celeste"]  # Biggest first, unknown last
        f.choose("order", FILTER_SIZE)  # Again: the other way round, unknown last still
        assert f.reversed and shown() == ["Okami", "Shadow of the Colossus", "Hades", "Celeste"]
        f.choose("order", FILTER_SIZE)  # Again: back
        assert not f.reversed and shown() == ["Hades", "Shadow of the Colossus", "Okami", "Celeste"]
        f.choose("order", FILTER_SIZE)
        f.choose("order", FILTER_ALPHABETICAL)  # Another order: its own way first
        assert not f.reversed and shown() == ["Celeste", "Hades", "Okami", "Shadow of the Colossus"]
        f.choose("order", FILTER_ALPHABETICAL)
        assert shown() == ["Shadow of the Colossus", "Okami", "Hades", "Celeste"]
        f.choose("order", FILTER_UPDATING)
        f.choose("order", FILTER_UPDATING)  # Not one that turns round
        assert not f.reversed
        f.choose("order", FILTER_SIZE)
        sidebar.platform_bar.choose("platform", "PlayStation 2")
        assert shown() == ["Shadow of the Colossus", "Okami"]
        sidebar.reveal_game(games[3])  # Not shown: the filter lets everything through again
        assert (f.order, sidebar.platform_bar.platform) == (None, None)
        assert len(shown()) == 4
    finally:
        sidebar.deleteLater()
        app.processEvents()


def test_a_game_only_on_another_machine_is_yellow_over_the_cable_else_orange_and_one_to_download_on_none_in_the_cloud_order(
        app, monkeypatch):
    from pathlib import Path
    from library.registry import Game
    from play import proton_sync, scan
    from ui.widget import sidebar as sidebar_module
    from ui.widget.filter_bar import FILTER_CLOUD
    from ui.widget.game_row import ELSEWHERE_CABLE, ELSEWHERE_ROLE, ELSEWHERE_SSH
    monkeypatch.setattr(scan, "_platform_dates", {"Windows": "19851120"})
    titles = [("Okami", "2006-04-20", ""), ("Hades", "2020-09-17", ""), ("Celeste", "2018-01-25", ""),
              ("Braid", "2008-08-06", ""), ("Fez", "2012-04-13", "Steam (224760, someone)"),
              ("Limbo", "2010-07-21", "a" * 40), ("Inside", "2016-06-29", "")]
    games = [Game(id=i, title=t, name=t, normalized_title=t.lower(), system="Windows", release_date=d, source=s)
             for i, (t, d, s) in enumerate(titles, 1)]
    # In Proton Drive, not kept here: Okami and Hades (Celeste: here; Braid: on a drive elsewhere; Fez: Steam;
    # Limbo: a torrent; Inside: from nowhere)
    monkeypatch.setattr(proton_sync, "_cloud_only", {t: Path("/cloud") / t for t in ("okami", "hades")})
    sidebar = sidebar_module.Sidebar()
    try:
        sidebar.set_games(games)

        def shown():
            return [sidebar.game_list.item(r).text() for r in range(sidebar.game_list.count())]

        def elsewhere():
            return {sidebar.game_list.item(r).text() for r in range(sidebar.game_list.count())
                    if sidebar.game_list.item(r).data(ELSEWHERE_ROLE)}
        sidebar.set_installed_games({"celeste": ["main"]})
        sidebar.set_remote_places({"hades": {"home:legion"}, "celeste": {"home:deck"}, "braid": {"ssd480"}})
        assert elsewhere() == {"Hades", "Braid"}  # Celeste is here: white

        def how():
            return {sidebar.game_list.item(r).text(): sidebar.game_list.item(r).data(ELSEWHERE_ROLE)
                    for r in range(sidebar.game_list.count()) if sidebar.game_list.item(r).data(ELSEWHERE_ROLE)}
        assert how() == {"Hades": ELSEWHERE_SSH, "Braid": ELSEWHERE_SSH}  # No cable: over the tailnet
        places = {"hades": {"home:legion"}, "celeste": {"home:deck"}, "braid": {"ssd480"}}
        sidebar.set_remote_places(places, {"home:legion", "ssd480"})  # The legion's Home and drive over the cable
        assert how() == {"Hades": ELSEWHERE_CABLE, "Braid": ELSEWHERE_CABLE}
        sidebar.set_remote_places(places)  # Unplugged
        assert how() == {"Hades": ELSEWHERE_SSH, "Braid": ELSEWHERE_SSH}
        sidebar.toggle_place("ssd480")  # A place's games shown: the Cloud order lets go of it
        sidebar.filter_bar.choose("order", FILTER_CLOUD)
        assert sidebar.place is None
        assert shown() == ["Okami", "Limbo", "Fez"]  # Hades is on legion, Braid on a drive, Celeste here
        sidebar.set_remote_places({"celeste": {"home:deck"}, "braid": {"ssd480"}, "fez": {"nvme"}})  # Hades gone
        assert shown() == ["Okami", "Limbo", "Hades"]  # Oldest first
        sidebar.set_game_installed("limbo", ["main"])  # Downloaded here: it leaves the list
        assert shown() == ["Okami", "Hades"]
    finally:
        sidebar.deleteLater()
        app.processEvents()
