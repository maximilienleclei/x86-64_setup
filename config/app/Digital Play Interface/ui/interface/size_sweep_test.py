import os
import time

import pytest
from PyQt6.QtWidgets import QApplication

import paths
from play import size_sweep
from ui.interface import size_sweep as service


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def sweeper(app, tmp_path, monkeypatch):
    """A sweeper watching a temporary games.tsv; each sweep is recorded with the games it read."""
    games_file = tmp_path / "games.tsv"
    games_file.write_text("one\n")
    monkeypatch.setattr(paths, "GAMES_FILE", games_file)
    (tmp_path / "data").mkdir()
    monkeypatch.setattr(paths, "SOURCES_FILE", tmp_path / "data/sources.tsv")
    monkeypatch.setattr(service, "DEBOUNCE_MS", 10)
    monkeypatch.setattr(service, "get_all_games", lambda: games_file.read_text().split())
    sweeps = []

    def sweep(games, on_size, stop):
        sweeps.append(games)
        on_size()
        return True
    monkeypatch.setattr(size_sweep, "sweep", sweep)
    s = service.SizeSweeper()
    yield s, sweeps, games_file
    s.stop()


def _until(app, done, timeout=5):
    end = time.monotonic() + timeout
    while not done() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert done()


def test_a_sweep_when_the_interface_opens(app, sweeper):
    s, sweeps, _ = sweeper
    sized = []
    s.sized.connect(lambda: sized.append(1))
    s.start()
    _until(app, lambda: sweeps == [["one"]] and sized)


def test_a_game_added_to_games_tsv_is_swept_straight_away(app, sweeper):
    s, sweeps, games_file = sweeper
    s.start()
    _until(app, lambda: len(sweeps) == 1)
    games_file.write_text("one\ntwo\n")
    _until(app, lambda: sweeps[-1] == ["one", "two"])


def test_games_tsv_replaced_by_a_rename_is_still_watched(app, sweeper, tmp_path):
    s, sweeps, games_file = sweeper
    s.start()
    _until(app, lambda: len(sweeps) == 1)
    for n, names in enumerate((["one", "two"], ["one", "two", "three"])):
        new = tmp_path / f"games.tsv.new{n}"
        new.write_text("\n".join(names) + "\n")
        os.replace(new, games_file)  # As an editor saves
        _until(app, lambda: sweeps[-1] == names)


def test_a_source_added_is_swept_but_not_another_file_beside_it(app, sweeper, tmp_path):
    s, sweeps, _ = sweeper
    s.start()
    _until(app, lambda: len(sweeps) == 1)
    (tmp_path / "data/steam_sizes.json").write_text("{}")  # What a sweep itself writes there
    end = time.monotonic() + 0.3
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)
    assert len(sweeps) == 1
    (tmp_path / "data/sources.tsv").write_text("one\n")
    _until(app, lambda: len(sweeps) == 2)


def test_proton_drive_not_ready_is_asked_again_later(app, sweeper, monkeypatch):
    s, sweeps, _ = sweeper
    monkeypatch.setattr(service, "RETRY_MS", 10)
    answers = [False, True]

    def sweep(games, on_size, stop):
        sweeps.append(games)
        return answers.pop(0) if answers else True
    monkeypatch.setattr(size_sweep, "sweep", sweep)
    s._retry_timer.setInterval(10)
    s.start()
    _until(app, lambda: len(sweeps) == 2)
