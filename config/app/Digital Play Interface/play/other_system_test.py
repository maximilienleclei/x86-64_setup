"""Games of another system: which it has, when Play restarts, what the restart says."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import importlib.util
from types import SimpleNamespace

import pytest
from PyQt6.QtWidgets import QApplication

from library.registry import Game
from play import other_system
from ui.input.gamepad import GamepadAction as A


def _game(name, source, title=None):
    return Game(id=1, title=name, normalized_title=title or name.lower(), system="Windows", source=source)


RUST = _game("Rust", "Windows Steam (252490)")
FORTNITE = _game("Fortnite", "Epic Games Launcher")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_what_windows_has():
    found = {"steam 252490", "steam 1938090", "riot LoR", "riot VALORANT"}
    has = other_system.installed_in_windows
    assert has(RUST, found)
    assert not has(_game("SMITE", "Windows Steam (386360)"), found)
    assert has(_game("Call of Duty: Warzone", "Steam (1962663, account_a)"), found)  # In Call of Duty's install
    assert has(_game("Legends of Runeterra", "Riot Client"), found) and has(_game("VALORANT", "Riot Client"), found)
    assert not has(_game("League of Legends", "Riot Client"), found)
    assert not has(FORTNITE, found)


def _window(monkeypatch, host="legion", kernel="7.3.10-1-cachyos", windows=frozenset()):
    monkeypatch.setattr("socket.gethostname", lambda: host)
    monkeypatch.setattr("os.uname", lambda: SimpleNamespace(release=kernel))
    window = SimpleNamespace(
        _linux_incompatible={"rust"}, _windows_games=windows, _installed_games={"fortnite", "rust"}, games=[RUST, FORTNITE],
        colours=[], game_detail=SimpleNamespace(set_incompatible_games=lambda titles: None))
    window.sidebar = SimpleNamespace(set_incompatible_games=lambda never, white: window.colours.append((never, white)))
    return window


def test_when_play_restarts(monkeypatch):
    from ui.window import MainWindow
    into, playable = MainWindow._restarts_into, MainWindow._playable
    window = _window(monkeypatch)
    assert into(window, RUST) == "windows" and not playable(window, RUST)
    assert into(window, FORTNITE) == "eac" and playable(window, FORTNITE)
    window = _window(monkeypatch, windows=None)  # The USB SSD unplugged
    assert into(window, RUST) is None and not playable(window, RUST)
    window = _window(monkeypatch, kernel="7.3.9-1-cachyos-eac")
    assert into(window, FORTNITE) is None and playable(window, FORTNITE)  # There: it plays
    window = _window(monkeypatch, host="deck", windows=None)
    assert into(window, FORTNITE) is None and not playable(window, FORTNITE)


def test_grey_or_white(monkeypatch):
    from ui.window import MainWindow
    for windows, host, shown in (({"steam 252490"}, "legion", (set(), {"rust"})),  # White
                                 (set(), "legion", (set(), set())),                # Grey: not installed there
                                 (None, "legion", (set(), set())),                 # Grey: the USB SSD unplugged
                                 (None, "deck", ({"rust", "fortnite"}, set()))):   # Grey, even Fortnite on the USB SSD
        window = _window(monkeypatch, host, windows=windows)
        MainWindow._show_incompatible(window)
        assert window.colours == [shown]


def test_play_shows_the_other_systems_icon(app):
    from ui.widget.detail import GameDetail
    d = GameDetail()
    d.set_game(RUST)
    icons = []
    for restart in (None, "windows", "eac", None):
        d.set_game_playable(True, restart=restart)
        in_windows = restart == "windows"  # "Play (Reboot into <its logo>)", painted over the button
        assert d.play_btn.isEnabled() and d.play_btn.text() == ("" if in_windows else "Play")
        assert d.restart_label.isHidden() != in_windows and d.play_btn.icon().isNull() == in_windows
        icons.append(d.play_btn.icon().pixmap(64).toImage())
    assert icons[0] == icons[3] != icons[2]
    d.deleteLater()


def test_the_question(app):
    from ui.widget.dialog import RestartDialog
    for actions, accepted in (((A.SELECT,), 1), ((A.RIGHT, A.SELECT), 0), ((A.RIGHT, A.LEFT, A.SELECT), 1), ((A.BACK,), 0)):
        dialog = RestartDialog("Windows")
        dialog.show()
        for action in actions:
            dialog.handle_nav_action(action)
        assert not dialog.isVisible() and dialog.result() == accepted


def test_the_restart_says_what_happened(tmp_path):
    spec = importlib.util.find_spec("play.other_system")  # A copy of its own: conftest.py turns the real one off
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module._BOOT = tmp_path
    script = tmp_path / "x86-64-setup-restart-into"
    script.write_text('echo restarting; exec >/dev/null 2>&1; sleep 1\n')
    assert module.restart("windows") is None
    script.write_text('echo "No $1" >&2; echo here; exit 1\n')
    assert module.restart("windows") == "No windows\nhere"


def test_a_game_never_played_here_is_drawn_as_one_that_is_not_here(app):
    from ui.widget.sidebar import Sidebar
    pictures = []
    for installed, never in ((False, False), (True, False), (True, True)):
        sidebar = Sidebar()
        sidebar.set_games([FORTNITE])
        sidebar.set_installed_games({"fortnite": []} if installed else {})
        sidebar.set_incompatible_games({"fortnite"} if never else set())
        sidebar.resize(400, 300)
        pictures.append(sidebar.game_list.grab().toImage())
        sidebar.deleteLater()
    assert pictures[0] == pictures[2] != pictures[1]
