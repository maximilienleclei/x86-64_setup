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


def test_a_game_played_through_its_publishers_launcher_is_always_online(monkeypatch):
    monkeypatch.setattr(online, "is_online", lambda title: False)  # Not set online
    dofus = Game(id=1, title="Dofus", normalized_title="dofus", system="Windows", source="Ankama Launcher")
    assert online.plays_online(dofus)
    assert not online.plays_online(Game(id=2, title="G", normalized_title="g", system="Windows", source="Proton Drive"))


def test_an_app_of_its_own_is_always_online(monkeypatch):
    monkeypatch.setattr(online, "is_online", lambda title: False)
    roblox = Game(id=1, title="Roblox", normalized_title="roblox", system="Sober")
    assert online.plays_online(roblox) and not online.can_go_online(roblox)


def test_which_games_can_go_online(monkeypatch):
    monkeypatch.setattr(online, "is_online", lambda title: True)  # All set online
    def game(system, source=""):
        return Game(id=1, title="G", normalized_title="g", system=system, source=source)
    assert online.plays_online(game("Windows", "Steam (10, someone)"))
    assert online.plays_online(game("Windows", "Proton Drive"))
    for cannot in (game("Windows", "0123456789abcdef0123456789abcdef01234567"),  # A 40-hex-digit ID
                   game("Windows", "Windows Steam (10)"),
                   game("Super Nintendo Entertainment System"), game("Web Browser", "https://x.example")):
        assert not online.can_go_online(cannot) and not online.plays_online(cannot)


def test_through_steam_only_for_steamworks_games_without_their_own_account(tmp_path, monkeypatch):
    monkeypatch.setattr(online, "STEAM_ACCOUNT_NOTICES", tmp_path / "notices.json")
    (tmp_path / "files.txt").write_text("Api_A.dll\napi_b.dll\n")
    monkeypatch.setattr(online, "STEAMWORKS_FILES", tmp_path / "files.txt")
    uses = tmp_path / "Uses/bin"
    uses.mkdir(parents=True)
    (uses / "API_B.dll").write_text("")
    plain = tmp_path / "Plain"
    plain.mkdir()
    asked = []

    class Response:
        def __init__(self, notice): self.notice = notice
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return json.dumps({"7": {"data": {"ext_user_account_notice": self.notice}}}).encode()

    notice = {"text": ""}
    monkeypatch.setattr(online.urllib.request, "urlopen",
                        lambda request, timeout: asked.append(request.full_url) or Response(notice["text"]))
    assert online.through_steam(7, [str(uses)])
    assert not online.through_steam(7, [str(plain)])        # Doesn't use Steam's API
    assert not online.through_steam(None, [str(uses)])      # Not from Steam
    assert len(asked) == 1                                   # The store asked once, then kept
    (tmp_path / "notices.json").unlink()
    notice["text"] = "<b>Warframe Account</b>"
    assert not online.through_steam(7, [str(uses)])         # Its own account: no Steam
