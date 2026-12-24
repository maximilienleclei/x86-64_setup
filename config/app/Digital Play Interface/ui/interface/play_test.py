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
