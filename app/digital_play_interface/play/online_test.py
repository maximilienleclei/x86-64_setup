"""Online or offline, per game."""

import json

from library.registry import Game
from play import online


def test_offline_by_default_and_saved(tmp_path, monkeypatch):
    file = tmp_path / "data/online.json"
    monkeypatch.setattr(online, "ONLINE_GAMES", file)
    monkeypatch.setattr(online, "_online", None)
    assert not online.is_online("a")
    online.set_online("a", True)
    online.set_online("b", True)
    online.set_online("b", False)
    assert json.loads(file.read_text()) == ["a"]
    monkeypatch.setattr(online, "_online", None)  # As on the next start
    assert online.is_online("a") and not online.is_online("b")


def test_which_games_can_go_online(monkeypatch):
    monkeypatch.setattr(online, "is_online", lambda title: True)  # All set online
    def game(system, source=""):
        return Game(id=1, title="G", normalized_title="g", system=system, source=source)
    assert online.plays_online(game("Windows", "Steam (10, someone)"))
    assert online.plays_online(game("Windows", "Dropbox"))
    for cannot in (game("Windows", "59848eb85cf4134e4e08b90adc51865aa02acc0c"),  # A 40-hex-digit ID
                   game("Windows", "Windows Steam (10)"), game("Windows", "Battle.net"),
                   game("Super Nintendo Entertainment System"), game("Web Browser", "https://x.example")):
        assert not online.can_go_online(cannot) and not online.plays_online(cannot)
