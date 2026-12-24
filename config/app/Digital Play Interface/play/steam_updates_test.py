"""play.steam_updates: the games played online whose copy here is behind Steam."""

from library.registry import Game
from play import steam_updates, storage


def _game(name, app_id):
    return Game(id=app_id, title=name, normalized_title=name.lower(), system="Windows", source=f"Steam ({app_id}, user)")


def _copy(tmp_path, name, app_id, build):
    folder = tmp_path / name
    (folder / "steamapps").mkdir(parents=True)
    (folder / f"steamapps/appmanifest_{app_id}.acf").write_text(f'"AppState"\n{{\n\t"buildid"\t\t"{build}"\n}}\n')
    return folder


def test_only_games_played_online_and_behind_count(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "STEAM_BUILDS", storage.SizeCache(tmp_path / "builds.json"))
    copies = {"dota 2": _copy(tmp_path, "Dota 2", 570, 1), "rocket league": _copy(tmp_path, "Rocket League", 252950, 7),
              "stardew valley": _copy(tmp_path, "Stardew Valley", 413150, 1)}
    monkeypatch.setattr(steam_updates, "get_install_locations",
                        lambda title: [("19851120 Windows", str(copies[title]))] if title in copies else [])
    monkeypatch.setattr(steam_updates, "plays_online", lambda game: game.name != "Stardew Valley")
    asked = []

    def fetch(app_ids, account):
        asked.append(sorted(app_ids))
        for app_id in app_ids:
            storage.STEAM_BUILDS.set(str(app_id), 7)
        return {}
    monkeypatch.setattr(storage, "fetch_steam_builds", fetch)
    games = [_game("Dota 2", 570), _game("Rocket League", 252950), _game("Stardew Valley", 413150),
             _game("Hades", 1145360)]  # (Hades: nowhere here)
    assert steam_updates.behind(games) == {"dota 2"}  # Rocket League up to date; Stardew Valley offline
    assert asked == [[570, 252950]]  # Only the games played online that are here
    assert steam_updates.behind(games) == {"dota 2"}
    assert asked == [[570, 252950]]  # Not asked again at each look: its answer is minutes old at most
    assert steam_updates.behind(games, max_age=-1) == {"dota 2"}
    assert asked == [[570, 252950], [570, 252950]]  # Older than max_age: asked again
