"""UpdateChecker: a game looked at when asked, in the background; nothing on a timer."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from library.registry import Game
from ui.interface import steam_updates as module


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _game(name, app_id):
    return Game(id=app_id, title=name, normalized_title=name.lower(), system="Windows", source=f"Steam ({app_id}, user)")


def _wait(predicate, timeout=5.0):
    end = time.monotonic() + timeout
    while not predicate() and time.monotonic() < end:
        QApplication.instance().processEvents()
        time.sleep(0.02)
    return predicate()


def test_a_game_played_online_is_looked_at_with_the_age_asked(app, monkeypatch):
    looked = []
    monkeypatch.setattr(module, "plays_online", lambda game: game.name != "Stardew Valley")
    monkeypatch.setattr(module.steam_updates, "behind",
                        lambda games, max_age: looked.append((games[0].name, max_age)) or {"dota 2"})
    checker, results = module.UpdateChecker(), []
    checker.checked.connect(lambda title, behind: results.append((title, behind)))
    checker.request(_game("Stardew Valley", 413150))  # Offline: never behind, Steam not asked
    checker.request(_game("Dota 2", 570))
    assert _wait(lambda: results)
    assert results == [("dota 2", True)]
    assert looked == [("Dota 2", module.steam_updates.PAGE_MAX_AGE)]


def test_nothing_runs_on_a_timer(app):
    assert not hasattr(module, "QTimer")


def test_a_failed_look_still_answers_and_a_skipped_one_says_so(app, monkeypatch):
    monkeypatch.setattr(module, "plays_online", lambda game: game.name != "Stardew Valley")

    def fails(games, max_age):
        raise OSError("steamcmd: no network")
    monkeypatch.setattr(module.steam_updates, "behind", fails)
    checker, results = module.UpdateChecker(), []
    checker.checked.connect(lambda title, behind: results.append((title, behind)))
    assert not checker.request(_game("Stardew Valley", 413150))  # Offline: no answer comes, nothing waits for one
    assert checker.request(_game("Dota 2", 570))
    assert _wait(lambda: results)
    assert results == [("dota 2", False)]  # Play doesn't wait for good
