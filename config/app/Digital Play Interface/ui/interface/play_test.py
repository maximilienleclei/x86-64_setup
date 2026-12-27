"""GameRunner: a game is a child process; the interface keeps running."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from ui.interface import play as play_mod


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def runner(app):
    return play_mod.GameRunner()


def _wait(predicate, timeout=5.0):
    app = QApplication.instance()
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    return predicate()


def test_runs_and_reports_exit(runner):
    events = []
    runner.started.connect(lambda t: events.append(("started", t)))
    runner.finished.connect(lambda t: events.append(("finished", t)))
    assert runner.start("dragon quest", "sleep 0.3") is None
    assert runner.running_title == "dragon quest"
    assert runner.start("metroid", "true") == "Another game is already running"
    assert _wait(lambda: runner.running_title is None)
    assert events == [("started", "dragon quest"), ("finished", "dragon quest")]


def test_unconfigured_game_errors(runner):
    assert runner.start("no such game") == "Game not configured"
    assert runner.running_title is None


def test_the_runner_keeps_the_controllers_in_the_players_order(app):
    from ui.interface.play import GameRunner
    runner = GameRunner()
    runner.set_controllers([(2, "xbox", 8, "/dev/input/event9"), (1, "playstation", 7, "/dev/hidraw3"), (3, "xbox", 9, "")])
    assert runner._controllers == ["/dev/hidraw3", "/dev/input/event9"]  # P1's first; one without a device left out


def test_a_game_whose_windows_all_closed_is_ended_when_none_comes_back(runner, monkeypatch):
    monkeypatch.setattr(play_mod, "WINDOWLESS_SECONDS", 0.3)
    finished = []
    runner.finished.connect(finished.append)
    assert runner.start("tiny glade", "sleep 30") is None
    game = runner._process.pid
    runner.window_opened("a stranger's", os.getppid())  # Not under the game: never its
    runner.window_opened("menu", game)
    assert _wait(lambda: runner._windows == {"menu"})
    runner.window_closed("a stranger's")
    runner.window_closed("menu")  # Its crash reporter keeps running
    assert _wait(lambda: finished == ["tiny glade"])


def test_a_game_that_opens_another_window_meanwhile_keeps_playing(runner, monkeypatch):
    monkeypatch.setattr(play_mod, "WINDOWLESS_SECONDS", 0.3)
    assert runner.start("a launcher's game", "sleep 30") is None
    game = runner._process.pid
    runner.window_opened("launcher", game)
    assert _wait(lambda: runner._windows == {"launcher"})
    runner.window_closed("launcher")
    runner.window_opened("game", game)  # The game the launcher started
    assert _wait(lambda: runner._windows == {"game"})
    assert not _wait(lambda: runner.running_title is None, timeout=0.8)
    runner._end()
    assert _wait(lambda: runner.running_title is None)


def test_a_game_never_seen_with_a_window_is_never_ended_so(runner, monkeypatch):
    monkeypatch.setattr(play_mod, "WINDOWLESS_SECONDS", 0.1)
    assert runner.start("loading", "sleep 30") is None
    runner.window_closed("unknown")
    assert not _wait(lambda: runner.running_title is None, timeout=0.5)
    runner._end()
    assert _wait(lambda: runner.running_title is None)
