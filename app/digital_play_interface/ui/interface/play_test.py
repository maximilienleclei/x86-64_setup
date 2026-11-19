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
def runner(app, monkeypatch):
    # No controller watching in tests
    monkeypatch.setattr(play_mod.KillComboMonitor, "start", lambda self: True)
    monkeypatch.setattr(play_mod.KillComboMonitor, "stop", lambda self: None)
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


def test_kill_combo_stops_the_whole_game(runner, tmp_path):
    child_pid = tmp_path / "child.pid"
    # The game's own child (like bwrap -> emulator) must go too
    runner.start("metroid", f"sleep 30 & echo $! > {child_pid}; wait")
    assert _wait(lambda: child_pid.exists() and child_pid.read_text().strip())
    pid = int(child_pid.read_text())
    runner.stop()
    assert _wait(lambda: runner.running_title is None)
    assert _wait(lambda: not os.path.exists(f"/proc/{pid}") or open(f"/proc/{pid}/stat").read().split()[2] == "Z")


def test_unconfigured_game_errors(runner):
    assert runner.start("no such game") == "Game not configured"
    assert runner.running_title is None
