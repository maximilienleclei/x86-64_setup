"""Online or offline, per game."""

import json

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
