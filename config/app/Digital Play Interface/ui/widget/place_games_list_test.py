"""The list a storage row opens: the place's games by size, deleted from it, with the mouse or the controller."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton

from library import Game
from play import config, devices, storage
from play.storage import Location

WINDOWS = "19851120 Windows"
SIZES = {"Small": 10, "Big": 300, "Middle": 50}


def _until(app, done, timeout=10):
    end = time.monotonic() + timeout
    while not done() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()
    assert done()


@pytest.fixture
def page(tmp_path, monkeypatch):
    """The page of Small, on drives A (every game) and B (for no Windows game: its row can't be picked)."""
    import paths
    from ui.interface.storage import StorageService
    from ui.widget.detail import GameDetail
    app = QApplication.instance() or QApplication([])
    a, b = tmp_path / "a", tmp_path / "b"
    b.mkdir()
    for name, size in SIZES.items():
        (a / name).mkdir(parents=True)
        (a / name / "data").write_bytes(b"x" * size)
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)  # (This machine's rows only)
    monkeypatch.setattr(storage, "platforms", lambda: [WINDOWS])
    monkeypatch.setattr(storage, "locations", lambda platform=None: [
        Location("A", "nvme", a, a), Location("B", "hdd", b, b, holds=False)])
    monkeypatch.setattr(config, "_configs", {})
    monkeypatch.setattr(config, "_loaded", True)
    monkeypatch.setattr("play.qbittorrent.forget", lambda path: None)

    def rescan():
        monkeypatch.setattr(config, "_scanned", {p.name.lower(): [(WINDOWS, str(p))] for p in a.iterdir()})
    rescan()
    games = [Game(id=i, title=n, normalized_title=n.lower(), system="Windows") for i, n in enumerate(SIZES)]
    devices.set_games(games)
    service = StorageService()
    service.set_rescan(rescan)
    d = GameDetail()
    d.add_nav_button(QPushButton("min", d), "", "")
    d.storage_panel.set_service(service)
    d.place_games.set_service(service)
    d.resize(1000, 700)
    d.show()
    d.storage_panel.reload_locations()
    d.set_game(games[0])
    d.set_game_playable(True)
    d.reset_button_focus()
    app.processEvents()
    yield app, d, service, a
    _until(app, lambda: service.job is None)
    d.close()
    d.deleteLater()
    app.processEvents()


def _rows(d):
    t = d.place_games.table
    return [tuple(t.item(r, c).text().strip() for c in range(3)) for r in range(t.rowCount())]


def _click(table, row, col):
    QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton,
                     pos=QPoint(table.columnViewportPosition(col) + 5, table.rowViewportPosition(row) + 5))


def _sized(d):
    return lambda: all(size != "..." for _, size, _ in _rows(d))


def test_a_clicked_row_lists_its_games_and_closes_clicked_again(page):
    app, d, service, a = page
    games, table = d.place_games, d.storage_panel.table
    assert not games.isVisible()
    _click(table, 0, 0)
    assert games.isVisible() and d.storage_panel.selected_row() == 0  # Play still acts on it
    _until(app, _sized(d))
    assert _rows(d) == [("Big", "300 B", "Delete"), ("Middle", "50 B", "Delete"), ("Small", "10 B", "Delete")]
    assert games.title.text() == "A: 3 games, 360 B"
    QTest.qWait(QApplication.doubleClickInterval() + 20)
    _click(table, 0, 0)
    assert not games.isVisible() and d.storage_panel.selected_row() == -1
    _click(table, 1, 0)  # No place for this game, but it can be looked into
    assert games.isVisible() and d.storage_panel.selected_row() == -1 and _rows(d) == []
    games.close_btn.click()
    assert not games.isVisible()


def test_deleting_with_the_mouse_asks_again(page):
    app, d, service, a = page
    table = d.place_games.table
    _click(d.storage_panel.table, 0, 0)
    _until(app, _sized(d))
    _click(table, 0, 2)
    assert _rows(d)[0][2] == "Confirm" and (a / "Big").exists()
    _click(table, 1, 2)  # Another one: that one asks
    assert [r[2] for r in _rows(d)] == ["Delete", "Confirm", "Delete"]
    _click(table, 1, 0)  # Elsewhere on the row: let go of
    assert [r[2] for r in _rows(d)] == ["Delete"] * 3
    _click(table, 0, 2)
    QTest.qWait(QApplication.doubleClickInterval() + 20)
    _click(table, 0, 2)
    _until(app, lambda: service.job is None and len(_rows(d)) == 2 and _sized(d)())
    assert not (a / "Big").exists() and (a / "Middle").exists() and (a / "Small").exists()
    assert d.place_games.title.text() == "A: 2 games, 60 B"


def test_controller(page):
    app, d, service, a = page
    games, panel = d.place_games, d.storage_panel
    d._set_focus_button(panel)
    assert games.isVisible()  # Its first row picked: listed
    _until(app, _sized(d))
    assert d.focus_next_button() and d._focused_btn is games and games.table.currentRow() == 0
    d.focus_down()
    d.activate_focused()
    assert _rows(d)[1][2] == "Confirm"
    assert d.handle_back() and d._focused_btn is games and _rows(d)[1][2] == "Delete"  # B: Confirm let go of
    d.activate_focused()
    d.focus_up()  # Another row: asks again there
    assert [r[2] for r in _rows(d)] == ["Delete"] * 3
    assert d.focus_prev_button() and d._focused_btn is panel and panel.selected_row() == 0  # Back to its row
    d.focus_next_button()
    d.activate_focused()
    d.activate_focused()
    _until(app, lambda: service.job is None and len(_rows(d)) == 2)
    assert not (a / "Big").exists() and d._focused_btn is games and games.table.currentRow() == 0
    assert d.focus_next_button() and d._focused_btn is d._window_buttons[0] and not games.isVisible()


def test_not_the_game_being_played_nor_during_a_job(page):
    from ui.interface.storage import Job
    app, d, service, a = page
    _click(d.storage_panel.table, 0, 0)
    _until(app, _sized(d))
    d.place_games.set_running("big")
    _click(d.place_games.table, 0, 2)
    assert _rows(d)[0][2] == "Delete" and d.place_games.table.disabled == {0}
    service.job = Job(d.current_game, "Copying")
    d.place_games._show_state()
    assert d.place_games.table.disabled == {0, 1, 2}
    service.job = None


def test_a_failed_delete_says_why(page, monkeypatch):
    app, d, service, a = page

    def fails(path, progress):
        raise storage.JobError("Delete failed: read-only")
    monkeypatch.setattr(storage, "delete_game", fails)
    d.storage_panel._select(0)
    _until(app, _sized(d))
    d.place_games._press(0)
    d.place_games._press(0)
    _until(app, lambda: service.job is None)
    assert d.place_games.title.text() == "A: Delete failed: read-only" and len(_rows(d)) == 3


def test_another_game_or_its_page_closes_it(page):
    app, d, service, a = page
    d.storage_panel._select(0)
    assert d.place_games.isVisible()
    d.set_game(devices._games[1])
    assert not d.place_games.isVisible()


def test_what_proton_drive_has_is_only_taken_off_the_machine(monkeypatch):
    import paths
    from play.devices import RemoteLocation
    from ui.interface.storage import StorageService
    service, calls = StorageService(), []
    monkeypatch.setattr(service, "unsync", lambda game, path: calls.append(("unsync", path)))
    monkeypatch.setattr(service, "delete", lambda game, path: calls.append(("delete", path)))
    monkeypatch.setattr(service, "remote_remove", lambda game, loc, path, unsync: calls.append((unsync, path)))
    cloud = {f"{WINDOWS}/Celeste"}
    monkeypatch.setattr("save.proton_drive.rel", lambda p: str(p.relative_to(paths.CLOUD_CONTENT)))
    monkeypatch.setattr("save.proton_drive.in_cloud", lambda rel: rel in cloud)
    folder = paths.CLOUD_CONTENT / WINDOWS
    there = devices.REMOTE_HOME / "x" / WINDOWS
    game = Game(id=1, title="Celeste", normalized_title="celeste", system="Windows")
    home = Location("Legion", "proton", folder, paths.CLOUD_CONTENT)
    remote_home = RemoteLocation("Deck", "remote", there, there, True, "deck")
    remote_drive = RemoteLocation("NVMe", "nvme", there, there, True, "desktop")
    for loc, path in ((home, folder / "Celeste"), (home, folder / "Tunic"), (remote_home, there / "Celeste"),
                      (remote_home, there / "Tunic"), (remote_drive, there / "Celeste")):
        service.remove(game, loc, path)
    assert [c[0] for c in calls] == ["unsync", "delete", True, False, False]
