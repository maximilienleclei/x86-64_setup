"""Storage panel + service: a row picked, Play deletes the game there or downloads / copies it there."""

import os
import threading
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

from library.registry import Game
from play import storage
from play.storage import Location


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def setup(app, tmp_path, monkeypatch):
    from play import config
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    (a / "Game").mkdir()
    (a / "Game" / "game.exe").write_bytes(b"x" * 100)
    locs = [Location("A", "nvme", a, a), Location("B", "hdd", b, b)]
    monkeypatch.setattr(storage, "locations", lambda platform=None: locs)
    monkeypatch.setattr(config, "_scanned", {"game": [("19851120 Windows", str(a / "Game"))]})
    monkeypatch.setattr(config, "_configs", {})
    monkeypatch.setattr(config, "_loaded", True)

    from ui.interface.storage import StorageService
    from ui.widget.storage_panel import StoragePanel
    service = StorageService()

    def rescan():  # Where the game is after a job: from the temp folders
        config._scanned = {"game": [("19851120 Windows", str(p)) for loc in locs for p in loc.path.iterdir()]}
    service.set_rescan(rescan)
    panel = StoragePanel(345)
    panel.set_service(service)
    panel.show()
    game = Game(id=1, title="Game", normalized_title="game", system="Windows", source="Steam (10, user)")
    panel.set_game(game)
    return panel, service, a, b


def _wait(app, service, timeout=10):
    end = time.monotonic() + timeout
    while (service.jobs or any(t.name == "StorageJob" for t in threading.enumerate())) and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


def _what(panel):
    """What Play does: "delete", "download" or "play"."""
    return "delete" if panel.deletes() else "download" if panel.downloads() else "play"


def test_a_row_says_what_play_does(app, setup):
    panel, service, a, b = setup
    assert panel.selected_row() == -1 and _what(panel) == "play"  # No default row: Play
    panel._select(0)
    assert _what(panel) == "delete" and panel.delete_text() == "Delete"  # Where it is
    panel._select(1)                                                     # Where it isn't: copied from here
    assert _what(panel) == "download"
    sources = panel.download_sources()
    assert [(s.kind, s.row) for s in sources] == [("steam", -1), ("copy", 0)]  # Steam's, or its copy here
    panel.start_download(sources[1])
    _wait(app, service)
    assert (a / "Game").exists() and (b / "Game" / "game.exe").exists()
    assert panel.selected_row() == -1 and _what(panel) == "play"  # Downloaded: Play, not its row's Delete
    panel._select(1)
    assert _what(panel) == "delete"
    assert panel.unselect() and _what(panel) == "play" and not panel.unselect()


def test_a_copy_that_fills_a_hard_drive_asks_first(app, setup, monkeypatch):
    """B is a hard drive: a copy that would leave it under storage.KEEP_FREE free asks (Confirm), then starts."""
    panel, service, a, b = setup
    monkeypatch.setattr(storage, "space", lambda loc: storage.Space(10**12, 4 * 10**10 + 100))  # 40 GB free of 1 TB
    panel._select(1)
    copy = [s.kind for s in panel.download_sources()].index("copy")
    end = time.monotonic() + 10
    while panel.download_size() is None and time.monotonic() < end:  # The copy's size: measured in a thread
        app.processEvents()
        time.sleep(0.01)
    assert panel.leaves_too_little() == 4 * 10**10  # (The game: 100 B)
    panel.press_download(copy)
    assert panel.download_confirm() == (copy, 4 * 10**10) and not service.jobs and not (b / "Game").exists()
    panel._select(0)  # Another row: asks again
    panel._select(1)
    assert panel.download_confirm() is None
    panel.press_download(copy)
    panel.reset_confirm()  # Play lost the focus: asks again
    assert panel.download_confirm() is None
    panel.press_download(copy)
    panel.press_download(copy)  # Confirmed
    _wait(app, service)
    assert (b / "Game" / "game.exe").exists() and panel.download_confirm() is None


def test_only_a_hard_drive_left_nearly_full_asks(app, setup, monkeypatch):
    panel, service, a, b = setup
    monkeypatch.setattr(storage, "space", lambda loc: storage.Space(10**12, 6 * 10**10))  # 60 GB free: over 5%
    panel._select(1)
    assert panel.leaves_too_little() is None
    monkeypatch.setattr(storage, "space", lambda loc: storage.Space(10**12, 10**10))
    panel._locations[1] = Location("B", "nvme", b, b)  # An SSD: never asks
    assert panel.leaves_too_little() is None


def test_delete_needs_confirming(app, setup):
    panel, service, a, b = setup
    panel._select(0)
    panel.delete()
    assert panel.confirming() and panel.delete_text() == "Confirm" and (a / "Game").exists()
    panel.delete()
    _wait(app, service)
    assert not (a / "Game").exists()
    # Nowhere now: Download, to the selected row
    assert _what(panel) == "download" and panel.needs_install()
    assert panel.install_location() is panel._locations[0]
    panel.table.clearSelection()
    assert panel.install_location() is None   # No row picked: Download greyed out


def test_another_row_or_play_losing_the_focus_asks_again(app, setup):
    panel, service, a, b = setup
    panel._select(0)
    panel.delete()
    panel._select(1)
    panel._select(0)
    assert not panel.confirming()
    panel.delete()
    panel.reset_confirm()
    assert panel.delete_text() == "Delete"


def test_install_logs_in_first_when_needed(app, setup, monkeypatch):
    panel, service, a, b = setup
    calls = []

    def install(app_id, dest, account, p, c):
        calls.append("install")
        if "login" not in calls:
            raise storage.NotLoggedIn(f"Steam account {account} isn't logged in")
        (dest / "game.exe").parent.mkdir(parents=True)
    monkeypatch.setattr(storage, "steam_install", install)
    monkeypatch.setattr(storage, "steam_login", lambda account, p, c: calls.append("login"))
    service.install(panel.game, panel._locations[1])
    _wait(app, service)
    assert calls == ["install", "login", "install"] and (b / "Game").exists()


def test_install_still_not_logged_in(app, setup, monkeypatch):
    panel, service, a, b = setup

    def install(app_id, dest, account, p, c):
        raise storage.NotLoggedIn(f"Steam account {account} isn't logged in")
    monkeypatch.setattr(storage, "steam_install", install)
    monkeypatch.setattr(storage, "steam_login", lambda account, p, c: None)
    service.install(panel.game, panel._locations[1])
    _wait(app, service)
    assert panel._message == ("Steam account user isn't logged in: Download again to log in", False)


def test_controller(app, setup):
    panel, service, a, b = setup
    panel.set_focused(True)
    assert panel.selected_row() == 0   # Navigated in: the first row
    opened = []
    panel.open_requested.connect(opened.append)
    panel.activate()
    assert opened == ["nvme"]           # A on a row: its place opened
    assert panel.nav_down() and panel.selected_row() == 1
    assert not panel.nav_left()
    panel._select(0)
    assert not panel.nav_up()           # Top row: leave upwards


def test_a_job_shows_nothing_in_the_panel(app, setup):
    """Its progress and Cancel are the Download button's: the panel is its table alone, a job running or not."""
    from PyQt6.QtWidgets import QWidget
    from ui.interface.storage import Job
    panel, service, a, b = setup
    service._jobs.append(Job(panel.game, "Copying to B", 0.42, "Copying: 42 B / 100 B"))
    try:
        panel.refresh()
        app.processEvents()
        shown = [w for w in panel.findChildren(QWidget) if w.isVisible() and (w is panel.table or not panel.table.isAncestorOf(w))]
        assert shown == [panel.table]
        assert panel.table.height() == panel.height()
    finally:
        service._jobs.clear()


def test_deleting_a_bundle_says_how_many_games(app, setup, monkeypatch):
    """A folder holding several games ("DOOM, DOOM II") is deleted as a whole."""
    from play import config
    panel, service, a, b = setup
    path = str(a / "Game")
    monkeypatch.setattr(config, "_scanned", {t: [("19851120 Windows", path)] for t in ("game", "game 2", "game 3")})
    panel.refresh()
    panel._select(0)
    panel.delete()
    assert panel.delete_text() == "Delete ×3" and (a / "Game").exists()
    panel.delete()
    _wait(app, service)
    assert not (a / "Game").exists()


def test_unusable_rows_cannot_be_selected(app, setup, monkeypatch):
    panel, service, a, b = setup
    monkeypatch.setattr(Location, "usable", property(lambda self: self.name == "A"))
    panel.refresh()
    panel._on_cell_clicked(1, 0)
    assert panel.selected_row() == -1
    assert not panel.table.item(1, 0).flags() & Qt.ItemFlag.ItemIsSelectable
    panel.nav_down()
    assert panel.selected_row() == 0   # The first usable row
    panel.nav_down()
    assert panel.selected_row() == 0


def test_the_second_click_on_a_row_opens_it(app, setup):
    from PyQt6.QtCore import QPoint
    from PyQt6.QtTest import QTest
    panel, service, a, b = setup
    opened = []
    panel.open_requested.connect(opened.append)
    view = panel.table.viewport()

    def at(row):
        return QPoint(10, panel.table.rowViewportPosition(row) + 3)

    def click(row):
        QTest.qWait(QApplication.doubleClickInterval() + 20)  # (Not the second of a double click)
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=at(row))
    click(1)
    assert panel.selected_row() == 1 and opened == []
    click(1)
    assert opened == ["hdd"]
    click(0)
    assert panel.selected_row() == 0 and opened == ["hdd"]
    QTest.qWait(QApplication.doubleClickInterval() + 20)
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=at(1))  # As a double click comes: a click, then it
    QTest.mouseDClick(view, Qt.MouseButton.LeftButton, pos=at(1))
    assert panel.selected_row() == 1 and opened == ["hdd", "hdd"]


def test_the_opened_place_is_marked_whatever_the_page(app, setup):
    panel, service, a, b = setup
    panel.set_open_place("hdd")
    assert panel.table.open_row == 1
    panel.set_game(Game(id=2, title="Other", normalized_title="other", system="Windows"))
    assert panel.table.open_row == 1 and panel.selected_row() == -1
    panel.set_open_place(None)
    assert panel.table.open_row == -1


def test_the_opened_row_is_lit_more_while_selected(app, setup):
    panel, service, a, b = setup
    t = panel.table

    def shade(row):
        app.processEvents()
        return t.viewport().grab().toImage().pixelColor(t.width() - 8, t.rowViewportPosition(row) + 3).lightness()
    plain = shade(1)
    panel._select(1)
    selected = shade(1)
    panel.set_open_place("hdd")
    both = shade(1)
    panel.unselect()
    opened = shade(1)
    assert plain < selected < opened < both and shade(0) == plain


def test_a_rows_place_is_named_as_the_sidebars_ovals(app, setup, monkeypatch):
    from play import devices
    panel, service, a, b = setup
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    drive = devices.Drive("NVMe_SSD_1000GB", "nvme")
    panel._locations = [Location("Legion", "proton", a, a, True, "legion"),
                        devices.RemoteLocation("Deck", "remote", a, a, True, "deck"),
                        devices.RemoteLocation("NVMe_SSD_1000GB", "nvme", a, a, True, "desktop", None, drive)]
    assert [panel._place(r) for r in range(3)] == ["home:legion", "home:deck", "nvme"]


def test_hover_lights_the_whole_row(app, setup):
    from ui.input.input_mode import mode
    from ui.theme import DARK_THEME
    panel, service, a, b = setup
    mode.use_mouse()  # (Keys used last: no hover drawn)
    t = panel.table
    old = app.styleSheet()
    app.setStyleSheet(DARK_THEME)  # The app's theme styles table items: it hid a row colour set on the items
    panel._select(0)
    t._set_hover_row(1)
    app.processEvents()
    img = t.viewport().grab().toImage()
    row = {img.pixelColor(t.columnViewportPosition(c) + 1, t.rowViewportPosition(1) + 1).name()
           for c in range(t.columnCount())}
    assert row == {"#3e3e3e"}
    t._set_hover_row(-1)
    img = t.viewport().grab().toImage()
    assert img.pixelColor(1, t.rowViewportPosition(1) + 1).name() != "#3e3e3e"
    app.setStyleSheet(old)


def test_real_mouse_hover_and_entering(app, setup):
    from PyQt6.QtCore import QEvent, QPoint, QPointF
    from PyQt6.QtGui import QMouseEvent
    panel, service, a, b = setup
    t = panel.table
    assert panel.selected_row() == -1
    pos = QPoint(10, t.rowViewportPosition(1) + 3)
    move = QMouseEvent(QEvent.Type.MouseMove, QPointF(pos), t.viewport().mapToGlobal(QPointF(pos)),
                       Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    app.sendEvent(t.viewport(), move)
    assert t._hover_row == 1
    panel.set_focused(True)               # Navigated in: first usable row, no extra press
    assert panel.selected_row() == 0


def test_red_game_has_every_row_greyed_out(app, setup):
    panel, service, a, b = setup
    panel.game = Game(id=2, title="Rust", normalized_title="rust", system="Windows", source="Windows Steam (252490)")
    assert [panel._can_use(r) for r in range(2)] == [False, False]
    panel.game = Game(id=3, title="Game", normalized_title="game", system="Windows", source="Steam (10, user)")
    assert [panel._can_use(r) for r in range(2)] == [True, True]


def test_proton_row_greyed_out_unless_the_game_is_there(app, setup, monkeypatch):
    import paths
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)  # The layout before: Proton Drive's own row
    panel, service, a, b = setup
    locs = [Location("D", "proton", a, a), Location("B", "hdd", b, b)]
    panel._locations = locs
    panel._build_rows()
    panel._copies = {}
    assert [panel._can_use(r) for r in range(2)] == [False, True]
    panel._copies = {0: a / "Game"}
    assert [panel._can_use(r) for r in range(2)] == [True, True]


@pytest.fixture
def proton_setup(app, setup, monkeypatch):
    """Location B is the Proton Drive content folder; the game is in Proton Drive, not synced here."""
    from play import config, proton_sync
    panel, service, a, b = setup
    locs = [Location("A", "nvme", a, a), Location("Proton Drive", "proton", b, b)]
    monkeypatch.setattr(storage, "locations", lambda platform=None: locs)
    panel.reload_locations()
    (a / "Game").rename(a.parent / "elsewhere")  # Nowhere here
    config._scanned = {}
    cloud = b / "Game"
    monkeypatch.setattr(proton_sync, "_cloud_only", {"game": cloud})
    calls = []

    def download(path, p, c):
        calls.append(("download", path))
        (path / "game.exe").parent.mkdir(parents=True)
        (path / "game.exe").write_bytes(b"x")

    def unsync(path, p, c):
        calls.append(("unsync", path))
        import shutil
        shutil.rmtree(path)
    monkeypatch.setattr(proton_sync, "download", download)
    monkeypatch.setattr(proton_sync, "unsync", unsync)

    def fetch_size(path):
        raise AssertionError("The panel never asks for a size: play.size_sweep found it")
    monkeypatch.setattr(proton_sync, "fetch_size", fetch_size)
    proton_sync.SIZES.set(str(cloud), 1_500_000_000)  # As the sweep found it
    panel.set_game(panel.game)
    return panel, service, a, b, calls


def test_a_game_in_proton_downloads_there(app, proton_setup, monkeypatch):
    from play import proton_sync
    panel, service, a, b, calls = proton_setup
    assert panel.needs_install()
    assert panel.install_location().storage == "proton"   # No row to pick
    assert panel.table.item(1, 0).text() == " Proton Drive" and panel.table.item(1, 3).text() == ""
    assert panel.install_source() == "proton"
    assert panel.install_size() == 1_500_000_000 and not panel.install_size_loading()  # For the Download button
    panel.install()
    _wait(app, service)
    assert calls == [("download", b / "Game")] and panel._message == ("Downloaded from Proton Drive", True)
    monkeypatch.setattr(proton_sync, "_cloud_only", {})
    panel.refresh()
    assert not panel.needs_install()


def test_unsync_on_the_proton_row(app, proton_setup, monkeypatch):
    from play import config, proton_sync
    panel, service, a, b, calls = proton_setup
    (b / "Game").mkdir()
    config._scanned = {"game": [("19851120 Windows", str(b / "Game"))]}
    monkeypatch.setattr(proton_sync, "_cloud_only", {})
    panel.refresh()
    panel._select(1)
    assert _what(panel) == "delete"
    panel.delete()
    panel.delete()                      # Confirmed: it stays in Proton Drive
    _wait(app, service)
    assert calls == [("unsync", b / "Game")] and not (b / "Game").exists()


def test_a_game_whose_platform_is_only_in_proton(app, setup, monkeypatch):
    """No PlayStation folder anywhere here: the panel is there for a game of it in Proton Drive."""
    from play import proton_sync
    panel, service, a, b = setup
    game = Game(id=2, title="Ape Escape", normalized_title="ape escape", system="SwanStation", source="Proton Drive")
    monkeypatch.setattr(storage, "platforms", lambda: ["19851120 Windows"])
    panel.reload_locations()
    panel.set_game(game)
    assert panel.game is None
    monkeypatch.setattr(proton_sync, "_cloud_only", {"ape escape": b / "19941203 PlayStation" / "Ape Escape"})
    panel.set_game(game)
    assert panel.game is game and panel._platform == "19941203 PlayStation"


def test_download_from_proton_follows_the_selected_row(app, proton_setup, monkeypatch):
    from play import proton_sync
    panel, service, a, b, calls = proton_setup

    def download_to(path, loc, p, c):
        calls.append(("download_to", path, loc.name))
        (loc.path / path.name).mkdir()
        return loc.path / path.name
    monkeypatch.setattr(proton_sync, "download_to", download_to)
    assert panel._selectable(1)                         # The Proton Drive row: selectable now
    panel._select(0)                                    # Another drive: straight there
    assert panel.install_location().name == "A"
    panel.install()
    _wait(app, service)
    assert calls == [("download_to", b / "Game", "A")] and panel._message == ("Downloaded to A", True)


def test_proton_row_selected_syncs_it_here(app, proton_setup):
    panel, service, a, b, calls = proton_setup
    panel._select(1)
    panel.install()
    _wait(app, service)
    assert calls == [("download", b / "Game")]


def test_a_steam_game_s_size_for_the_download_button(app, setup, monkeypatch):
    from play import config, size_sweep
    panel, service, a, b = setup

    def fetch(app_ids):
        raise AssertionError("The panel never asks for a size: play.size_sweep finds it")
    monkeypatch.setattr(storage, "fetch_steam_sizes", fetch)
    (a / "Game").rename(a.parent / "elsewhere")
    config._scanned = {}
    panel.refresh()
    assert panel.install_source() == "steam"
    assert panel.install_size() is None and not panel.install_size_loading()  # Not known, no sweep running
    size_sweep.SWEEPING.set()
    try:
        assert panel.install_size_loading()  # The sweep may still find it
    finally:
        size_sweep.SWEEPING.clear()
    storage.STEAM_SIZES.set("10", 700_000_000)  # As the sweep found it
    assert panel.install_size() == 700_000_000 and not panel.install_size_loading()


@pytest.fixture
def other_machine(app, setup, monkeypatch):
    """The desktop's Home as a row too (today's layout), online, without the game."""
    import paths
    from play import devices
    panel, service, a, b = setup
    desktop = devices.Device("desktop", devices.LAYOUT, "2026-12-07T10:00:00", 2000 * 10**9, 500 * 10**9, {})
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", True)
    monkeypatch.setattr(devices, "others", lambda: [desktop])
    monkeypatch.setattr(devices, "ONLINE", {"desktop"})
    monkeypatch.setattr(storage, "this_host", lambda: "deck")  # This machine's rows first (by name)
    monkeypatch.setattr("play.scan.STORAGES", {})  # No drive of its own (play.devices.locations() lists every one)
    calls = []
    for name in ("copy_to_device", "copy_from_device", "remote_remove", "remote_download", "remote_install"):
        monkeypatch.setattr(service, name, lambda *args, n=name, **kw: calls.append((n, *args, *kw.values())))
    panel.reload_locations()
    return panel, service, desktop, calls, monkeypatch


def test_another_machines_home_is_a_row_to_copy_the_game_to(app, other_machine):
    panel, service, desktop, calls, _ = other_machine
    assert [loc.name for loc in panel._locations] == ["A", "B", "Desktop"]
    assert panel.table.item(2, 2).text() == storage.format_size(500 * 10**9)  # Its space, as it said
    monkeypatch = other_machine[4]
    monkeypatch.setattr(service, "copy_in", lambda *args, **kw: calls.append(("copy_in", *args)))
    panel._select(2)
    assert _what(panel) == "download"
    sources = panel.download_sources()
    assert [(s.kind, s.row) for s in sources] == [("steam", -1), ("copy", 0)]  # Its steamcmd, or this machine's copy
    panel.start_download(sources[1])
    assert calls == [("copy_in", panel.game, panel._locations[0], panel._locations[0].path / "Game",
                      panel._locations[2])]


def test_a_game_on_another_machine_only_is_downloaded_here_or_copied_from_there(app, other_machine):
    from play import devices
    panel, service, desktop, calls, monkeypatch = other_machine
    has_it = devices.Device("desktop", devices.LAYOUT, "", 10**12, 10**12, {"19851120 Windows/Game": 1234})
    monkeypatch.setattr(devices, "others", lambda: [has_it])
    panel.reload_locations()
    panel._copies.pop(0, None)
    a_copy = panel._locations[0].path / "Game"
    import shutil
    shutil.rmtree(a_copy)
    from play import config
    config._scanned = {}
    panel.refresh()
    assert list(panel._copies) == [2] and panel.needs_install()  # Not here: Play still reads Download
    panel._select(2)  # The machine that has it: not where Download puts it (it's there)
    assert panel.install_location() is None
    assert panel.table.item(2, 3).text() == storage.format_size(1234)
    panel._select(1)  # Here: Steam, or copied from the desktop
    assert [(s.kind, s.row) for s in panel.download_sources()] == [("steam", -1), ("copy", 2)]
    from save import proton_drive
    panel._select(2)  # On the desktop: unsynced while Proton Drive can't say (never deleted everywhere)...
    assert _what(panel) == "delete"
    panel.delete()
    panel.delete()
    assert calls[-1][0] == "remote_remove" and calls[-1][-1] is True
    monkeypatch.setattr(proton_drive, "in_cloud", lambda path: False)  # ...deleted once it says it hasn't it
    panel.delete()
    panel.delete()
    assert calls[-1][0] == "remote_remove" and calls[-1][-1] is False


def test_downloading_onto_another_machine(app, other_machine):
    panel, service, desktop, calls, _ = other_machine
    import shutil
    shutil.rmtree(panel._locations[0].path / "Game")
    from play import config
    config._scanned = {}
    panel.refresh()
    panel._select(2)
    assert panel.install_location() is panel._locations[2]
    panel.install()  # A Steam game: its steamcmd there
    assert calls == [("remote_install", panel.game, panel._locations[2])]


def test_an_offline_machine_or_one_on_the_layout_before_is_greyed_out(app, other_machine):
    from play import devices
    panel, service, desktop, calls, monkeypatch = other_machine
    monkeypatch.setattr(devices, "ONLINE", set())
    panel.refresh()
    assert not panel._selectable(2)
    monkeypatch.setattr(devices, "ONLINE", {"desktop"})
    monkeypatch.setattr(devices, "others", lambda: [devices.Device("desktop", 1, "", 1, 1, {})])
    panel.reload_locations()
    assert not panel._selectable(2)


def test_a_line_between_the_machines_homes_and_the_drives(app, other_machine):
    from play import devices
    panel, service, desktop, calls, monkeypatch = other_machine
    assert panel.table.separator_row == -1  # No drive: no line
    from play import scan
    monkeypatch.setattr(scan, "STORAGES", {"nvme": [scan.MNT / "NVMe_SSD_1000GB"]})
    panel.reload_locations()
    assert [loc.name for loc in panel._locations] == ["A", "B", "Desktop", "NVMe_SSD_1000GB"]  # Not heard from
    assert panel.table.separator_row == 3 and not panel._selectable(3)
    nvme = devices.Drive("NVMe_SSD_1000GB", "nvme", True, 10**12, 10**11, "/home/max/mnt/NVMe_SSD_1000GB",
                         {"19851120 Windows": "/home/max/mnt/NVMe_SSD_1000GB/19851120 Windows"}, True)
    with_drive = devices.Device("desktop", devices.LAYOUT, "", 1, 1, {}, (nvme,))
    monkeypatch.setattr(devices, "others", lambda: [with_drive])
    panel.reload_locations()
    assert [loc.name for loc in panel._locations] == ["A", "B", "Desktop", "NVMe_SSD_1000GB"]
    assert panel.table.separator_row == 3


def test_a_torrent_game_is_downloaded_by_qbittorrent_here_or_on_another_machine(app, other_machine):
    import shutil
    from play import config
    panel, service, desktop, calls, monkeypatch = other_machine
    monkeypatch.setattr(service, "torrent_install", lambda *args: calls.append(("torrent_install", *args)))
    monkeypatch.setattr(service, "remote_torrent", lambda *args: calls.append(("remote_torrent", *args)))
    shutil.rmtree(panel._locations[0].path / "Game")
    config._scanned = {}
    panel.set_game(Game(id=9, title="Game", normalized_title="game", system="Windows", source="ab" * 20))
    assert panel.needs_install() and panel.install_source() == "torrent" and not panel.install_size_loading()
    panel._select(1)
    panel.install()
    panel._select(2)  # Another machine: its qBittorrent
    panel.install()
    assert [c[0] for c in calls] == ["torrent_install", "remote_torrent"] and calls[1][2] is panel._locations[2]


def test_no_row_picked_downloads_a_steam_or_torrent_game_to_this_machines_home(app, setup, monkeypatch):
    """As a game in Proton Drive syncs back to it: Download isn't greyed out until a row is picked."""
    import paths
    import shutil
    from play import config
    panel, service, a, b = setup
    home = Location("Legion", "proton", b, b, host="legion")
    monkeypatch.setattr(storage, "locations", lambda platform=None: [Location("A", "nvme", a, a), home])
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", True)
    calls = []
    monkeypatch.setattr(service, "torrent_install", lambda *args: calls.append(("torrent_install", *args)))
    shutil.rmtree(a / "Game")
    config._scanned = {}
    panel.reload_locations()
    panel.set_game(Game(id=9, title="Game", normalized_title="game", system="Windows", source="ab" * 20))
    assert panel.selected_row() == -1 and panel.install_location() is panel._locations[1]
    assert [s.kind for s in panel.download_sources()] == ["torrent"]
    panel.install()
    assert calls == [("torrent_install", panel.game, panel._locations[1])]
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)  # The layout before: no Home row, greyed out
    assert panel.install_location() is None


def test_downloads_sources_are_the_service_then_the_places_that_have_it_fastest_first(app, other_machine):
    """The game nowhere here, Steam's and on the desktop's Home: Download's buttons are Steam's, then the
    desktop's dot (its colour); one pressed copies from there (nothing more for a Steam game)."""
    import shutil
    from play import config, devices
    panel, service, desktop, calls, monkeypatch = other_machine
    has_it = devices.Device("desktop", devices.LAYOUT, "", 10**12, 10**12, {"19851120 Windows/Game": 1234})
    monkeypatch.setattr(devices, "others", lambda: [has_it])
    monkeypatch.setattr(service, "copy_in", lambda *args, **kw: calls.append(("copy_in", *args, kw)))
    shutil.rmtree(panel._locations[0].path / "Game")
    config._scanned = {}
    panel.reload_locations()
    panel._select(1)
    sources = panel.download_sources()
    from ui.theme import host_color
    assert [(s.kind, s.row) for s in sources] == [("steam", -1), ("copy", 2)]
    assert sources[1].color == host_color("desktop") and sources[1].size == 1234 and panel.download_size() == 1234
    panel.start_download(sources[1])
    game, src_loc, src, dest, flags = calls[-1][1:]
    assert src_loc is panel._locations[2] and src.name == "Game" and dest is panel._locations[1]
    assert flags == {"keep_in_proton": False, "adopt": None}


def test_a_proton_drive_game_goes_into_a_home_only_from_another_home(app, other_machine):
    from pathlib import Path
    panel, service, desktop, calls, monkeypatch = other_machine
    monkeypatch.setattr(panel, "_cloud_path", lambda: Path("/cloud/19851120 Windows/Game"))
    monkeypatch.setattr(panel, "_here", lambda: False)  # (Its copy on A as if on a place that isn't this machine)
    monkeypatch.setattr(panel, "_is_home", lambda loc: loc.name in ("B", "Desktop"))
    panel._copies = {0: panel._locations[0].path / "Game", 2: Path("/home/max/consume/x/Game")}
    kinds = [(s.kind, s.row) for s in panel._sources_for(1)]  # Into B, a Home: not from A (a drive), from the desktop's
    assert ("copy", 0) not in kinds and ("copy", 2) in kinds and kinds[0] == ("proton", -1)
    monkeypatch.setattr(panel, "_is_home", lambda loc: loc.name == "Desktop")
    assert ("copy", 0) in [(s.kind, s.row) for s in panel._sources_for(1)]  # Onto a drive: from anywhere


def test_a_proton_drive_game_this_machine_has_too_goes_into_another_home_only_from_a_home_then_kept(app, other_machine):
    """On this machine's Home (from Proton Drive) and on a drive: into the desktop's Home, from this Home only
    (the drive's copy may differ from Proton Drive's, which would download over it), and kept there."""
    from pathlib import Path
    panel, service, desktop, calls, monkeypatch = other_machine
    home, drive = panel._locations[1], panel._locations[0]
    monkeypatch.setattr(panel, "_is_home", lambda loc: loc.name in ("B", "Desktop"))
    monkeypatch.setattr(panel, "_proton_copy", lambda: home.path / "Game")
    monkeypatch.setattr(service, "copy_in", lambda *args, **kw: calls.append(("copy_in", *args, kw)))
    panel._copies = {0: drive.path / "Game", 1: home.path / "Game"}
    assert panel._cloud_path() is None  # Here: not a cloud-only game
    sources = panel._sources_for(2)
    assert ("copy", 0) not in [(s.kind, s.row) for s in sources] and ("copy", 1) in [(s.kind, s.row) for s in sources]
    panel._select(2)
    panel.start_download(next(s for s in sources if s.kind == "copy"))
    game, src_loc, src, dest, flags = calls[-1][1:]
    assert src_loc is home and src == Path(home.path / "Game") and dest is panel._locations[2]
    assert flags == {"keep_in_proton": True, "adopt": None}


def test_a_link_is_measured_from_this_machine_and_guessed_between_two_others(monkeypatch):
    from play import devices, storage
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    monkeypatch.setattr(devices, "LINK_MBPS", {"desktop": 200.0})
    assert devices.link_speed("legion", "legion") is None  # The same machine: a disk's speed only
    assert devices.link_speed("desktop", "legion") == 200.0
    assert devices.link_speed("deck", "macbook") == devices.DEFAULT_LINK_MBPS


def test_proton_drive_says_what_still_waits_to_upload(monkeypatch):
    from save import proton_drive
    answer = '{"total": 1, "busyWith": null, "items": [{"path": "consume/c/Game/save.dat", "status": null}]}'
    monkeypatch.setattr(proton_drive, "protondrive", lambda *args, **kw: answer)
    assert proton_drive.pending("consume/c/Game") and not proton_drive.pending("consume/c/Other")
    monkeypatch.setattr(proton_drive, "protondrive", lambda *args, **kw: '{"total": 300, "items": []}')
    assert proton_drive.pending("consume/c/Other")  # More than it lists: can't tell, taken as yes


def test_a_torrent_game_already_here_is_only_copied(app, setup):
    """A second download would take its torrent away from the copy there is: copied instead."""
    panel, service, a, b = setup
    panel.set_game(Game(id=9, title="Game", normalized_title="game", system="Windows", source="ab" * 20))
    panel._select(1)
    assert [(s.kind, s.row) for s in panel.download_sources()] == [("copy", 0)]
    assert panel.install_source() is None


def test_a_proton_drive_game_here_goes_to_another_machines_home_from_its_proton_drive(app, other_machine):
    """Ib on this machine (in its library, and in Proton Drive): the desktop's Home gets it from its own Proton
    Drive (or a copy from here); this machine's drives only by a copy."""
    import paths
    from save import proton_drive
    panel, service, desktop, calls, monkeypatch = other_machine
    a = panel._locations[0].path
    monkeypatch.setattr(paths, "CLOUD_CONTENT", a.parent)  # A: this machine's library
    monkeypatch.setattr(proton_drive, "rel", lambda path: str(path))
    monkeypatch.setattr(proton_drive, "in_cloud", lambda path: True)
    monkeypatch.setattr(panel, "_is_home", lambda loc: loc.name in ("A", "Desktop"))  # A: this machine's Home
    panel.set_game(Game(id=20, title="Game", normalized_title="game", system="Windows", source="Proton Drive"))
    panel._select(2)  # The desktop's Home
    sources = panel.download_sources()
    assert [(s.kind, s.row) for s in sources] == [("proton", -1), ("copy", 0)]
    panel.start_download(sources[0])
    assert calls[-1] == ("remote_download", panel.game, panel._locations[2], a / "Game")
    panel._select(1)  # A drive here: copied from the library
    assert [(s.kind, s.row) for s in panel.download_sources()] == [("copy", 0)]
    monkeypatch.setattr(proton_drive, "in_cloud", lambda path: False)  # This machine's own (never uploaded)
    panel.refresh()
    panel._select(2)
    assert [(s.kind, s.row) for s in panel.download_sources()] == [("copy", 0)]


def test_a_game_of_a_publishers_launcher_gets_the_launcher_here_only(app, other_machine):
    """Download: the launcher into its folder on this machine's drives (play/launchers.py), never elsewhere."""
    import shutil
    from play import config
    panel, service, desktop, calls, monkeypatch = other_machine
    monkeypatch.setattr(service, "launcher_install", lambda *args: calls.append(("launcher_install", *args)))
    from play import devices, launchers
    usb_ssd = panel._locations[1]
    monkeypatch.setattr(devices, "drive_name", lambda loc: launchers.DRIVE if loc is usb_ssd else None)
    shutil.rmtree(panel._locations[0].path / "Game")
    config._scanned = {}
    panel.set_game(Game(id=9, title="Game", normalized_title="game", system="Windows", source="Ankama Launcher"))
    assert panel.needs_install() and panel.install_source() == "launcher"
    from play import size_sweep
    monkeypatch.setattr(size_sweep.SWEEPING, "is_set", lambda: True)
    assert not panel.install_size_loading()  # No size to wait for: no ring spinning
    panel._select(1)
    assert [s.kind for s in panel.download_sources()] == ["launcher"]
    panel.install()
    assert calls == [("launcher_install", panel.game, panel._locations[1])]
    assert [panel._selectable(row) for row in range(3)] == [False, True, False]  # On the USB SSD only
    panel.set_game(Game(id=10, title="Other", normalized_title="other", system="Windows", source="Proton Drive"))
    assert panel._selectable(0) and panel._selectable(1)


def test_a_game_of_windows_uses_no_row(app, setup):
    """One that doesn't run on Linux, wherever it comes from (its Steam account's or its own launcher), even with a
    copy here: every row greyed out and unselectable, never Download."""
    panel, *_ = setup
    for source in ("Steam (10, user)", "Riot Client", "Windows Steam (10)"):
        for title in ("game", "elsewhere"):
            panel.set_game(Game(id=3, title=title, normalized_title=title, system="Windows", source=source, incompatible=True))
            for row in range(2):
                panel._select(row)
                assert panel.selected_row() == -1
                assert not panel.table.item(row, 0).flags() & Qt.ItemFlag.ItemIsSelectable
            assert _what(panel) == "play"
