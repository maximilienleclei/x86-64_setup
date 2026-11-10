"""Storage dialog + service: copy/move/delete a game between (temporary) locations."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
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
    monkeypatch.setattr(storage, "locations", lambda: locs)
    copies = {"game": [("19851120 Windows", str(a / "Game"))]}
    monkeypatch.setattr(config, "_scanned", copies)
    monkeypatch.setattr(config, "_configs", {})
    monkeypatch.setattr(config, "_loaded", True)

    from ui.interface.storage import StorageService
    service = StorageService()
    # The rescan after a job: from the temp folders
    def rescan():
        found = [(str(p)) for loc in locs for p in loc.path.iterdir()]
        config._scanned = {"game": [("19851120 Windows", p) for p in found]}
    monkeypatch.setattr(service, "_rescan", rescan)
    game = Game(id=1, title="Game", normalized_title="game", system="Windows", source="Steam (10)")
    return service, game, a, b


def _wait(app, service, timeout=10):
    end = time.monotonic() + timeout
    while (service.job is not None or service._thread.is_alive()) and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    app.processEvents()


def _buttons(dialog, name):
    row = next(r for r in dialog.rows if r.loc.name == name)
    return {b.text(): b for b in row.buttons}


def test_move_with_the_dialog(app, setup):
    from ui.widget.dialog.storage import StorageDialog
    service, game, a, b = setup
    d = StorageDialog(game, service)
    assert d._account_row.isHidden()  # Installed: no Install, no account
    assert set(_buttons(d, "A")) == {"Copy To...", "Move To...", "Delete"}
    assert _buttons(d, "B") == {}

    _buttons(d, "A")["Move To..."].click()
    assert set(_buttons(d, "A")) == {"Cancel"}
    _buttons(d, "B")["Move Here"].click()
    _wait(app, service)
    assert (b / "Game" / "game.exe").exists() and not (a / "Game").exists()
    assert set(_buttons(d, "B")) == {"Copy To...", "Move To...", "Delete"}


def test_delete_needs_confirming(app, setup):
    from ui.widget.dialog.storage import StorageDialog
    service, game, a, b = setup
    d = StorageDialog(game, service)
    delete = _buttons(d, "A")["Delete"]
    d._set_focus(delete)
    delete.click()
    assert delete.text() == "Confirm Delete" and (a / "Game").exists()
    delete.click()
    _wait(app, service)
    assert not (a / "Game").exists()
    # Nowhere now: Install on every row
    assert all(set(_buttons(d, n)) == {"Install"} for n in ("A", "B"))
    assert not d._account_row.isHidden()


def test_controller_picks_destination(app, setup):
    from ui.input.gamepad import GamepadAction as A
    from ui.widget.dialog.storage import StorageDialog
    service, game, a, b = setup
    d = StorageDialog(game, service)
    assert d._focus.text() == "Copy To..."
    d.handle_nav_action(A.SELECT)           # Copy To...
    assert d._focus.text() == "Cancel"      # Source row (first row with a button)
    d.handle_nav_action(A.DOWN)
    assert d._focus.text() == "Copy Here"
    d.handle_nav_action(A.BACK)             # Back out of picking
    assert d._pick is None
    assert d._focus.text() == "Copy To..."  # Back where it was
    d.handle_nav_action(A.SELECT)           # Copy To... again
    d.handle_nav_action(A.DOWN)
    d.handle_nav_action(A.SELECT)           # Copy Here
    _wait(app, service)
    assert (a / "Game").exists() and (b / "Game" / "game.exe").exists()
