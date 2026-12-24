from pathlib import Path

import pytest

from library.registry import Game
from play import proton_sync, scan, size_sweep, storage
from save import proton_drive

A, B = Path("/cloud/content/19851120 Windows/A"), Path("/cloud/content/19851120 Windows/B")


def _game(title, source="", system="Windows"):
    return Game(id=0, title=title, normalized_title=title.lower(), system=system, source=source)


@pytest.fixture
def sweep(monkeypatch):
    """Two games in Proton Drive (A, B) and two Steam games (10, 20); what is asked, in order."""
    asked = []
    monkeypatch.setattr(proton_drive, "is_ready", lambda: True)
    monkeypatch.setattr(size_sweep, "proton_paths", lambda games: [A, B])

    def fetch_size(path):
        asked.append(path)
        proton_sync.SIZES.set(str(path), 100)
        return 100

    def fetch_steam_sizes(app_ids, account=None, owned=None):
        asked.append(list(app_ids) if account is None else (account, list(app_ids)))
        for i in app_ids:
            storage.STEAM_SIZES.set(str(i), i)
        return {i: i for i in app_ids}
    monkeypatch.setattr(proton_sync, "fetch_size", fetch_size)
    monkeypatch.setattr(storage, "fetch_steam_sizes", fetch_steam_sizes)
    monkeypatch.setattr(storage, "fetch_owned_depots", lambda account: {1, 2})
    games = [_game("Ten", "Steam (10, user)"), _game("Twenty", "Steam (20, user)")]
    return asked, games


def test_every_size_is_found_once_proton_drive_s_first(sweep):
    asked, games = sweep
    found = []
    assert size_sweep.sweep(games, on_size=lambda: found.append(1))
    assert asked == [A, B, ("user", [10, 20])] and len(found) == 3
    assert proton_sync.cloud_size(A) == 100 and storage.STEAM_SIZES.get("20") == 20
    asked.clear()
    assert size_sweep.sweep(games)
    assert asked == []  # Known for good: never asked again
    assert not size_sweep.SWEEPING.is_set()


def test_a_game_added_is_the_only_one_asked(sweep):
    asked, games = sweep
    size_sweep.sweep(games)
    asked.clear()
    assert size_sweep.sweep([*games, _game("Thirty", "Steam (30, user)")])
    assert asked == [("user", [30])]


def test_one_not_found_is_asked_again_at_the_next_sweep(sweep, monkeypatch):
    asked, games = sweep
    monkeypatch.setattr(proton_sync, "fetch_size", lambda path: asked.append(path))  # Couldn't: None
    size_sweep.sweep(games)
    assert asked == [A, B, ("user", [10, 20])] and proton_sync.cloud_size(A) is None
    asked.clear()
    size_sweep.sweep(games)
    assert asked == [A, B]


def test_proton_drive_not_ready_waits_for_another_sweep(sweep, monkeypatch):
    asked, games = sweep
    monkeypatch.setattr(proton_drive, "is_ready", lambda: False)
    assert not size_sweep.sweep(games)
    assert asked == [("user", [10, 20])]  # Steam's sizes all the same


def test_steam_is_asked_in_batches(sweep, monkeypatch):
    asked, _ = sweep
    monkeypatch.setattr(size_sweep, "STEAM_BATCH", 2)
    size_sweep.sweep([_game(str(i), f"Steam ({i}, user)") for i in (1, 2, 3)])
    assert asked[2:] == [("user", [1, 2]), ("user", [3])]


def test_a_sweep_stops_when_asked(sweep):
    asked, games = sweep
    size_sweep.sweep(games, on_size=lambda: None, stop=lambda: bool(asked))
    assert asked == [A]


def test_steam_ids_are_the_games_download_installs():
    games = [_game("Ten", "Steam (10, user)"), _game("Again", "Steam (10, user)"),
             _game("No account", "Steam (11)"), _game("Linux", "Steam (12, user)", system="Linux"),
             _game("Battle.net", "Battle.net")]
    assert size_sweep.steam_ids(games) == [10]


def test_proton_paths_are_the_content_s_games_of_games_tsv(monkeypatch):
    class Matcher:
        def __init__(self, games):
            pass

        def match_all(self, scanned):
            return {"a": [("19851120 Windows", str(A))], "b": [("19851120 Windows", str(B)), ("x", str(A))]}
    monkeypatch.setattr(scan, "Matcher", Matcher)
    monkeypatch.setattr(proton_sync, "scan_content", lambda: [])
    assert size_sweep.proton_paths([]) == [A, B]


def test_steam_games_are_asked_as_their_account_with_its_depots_then_anonymously(sweep, monkeypatch):
    asked, _ = sweep
    owned_by = {"alice": {101}, "bob": None}  # bob: no login kept here

    def fetch_steam_sizes(app_ids, account=None, owned=None):
        asked.append(list(app_ids) if account is None else (account, list(app_ids), owned))
        found = {i: i for i in app_ids if account != "bob"}  # (Without a login: no answer)
        for i, size in found.items():
            storage.STEAM_SIZES.set(str(i), size)
        return found
    monkeypatch.setattr(storage, "fetch_steam_sizes", fetch_steam_sizes)
    monkeypatch.setattr(storage, "fetch_owned_depots", owned_by.get)
    games = [_game("Ten", "Steam (10, alice)"), _game("Twenty", "Steam (20, bob)")]
    size_sweep.sweep(games)
    assert asked[2:] == [("alice", [10], {101}), ("bob", [20], None), [20]]
    assert storage.STEAM_SIZES.get("20") == 20


def test_a_game_s_size_is_proton_drive_s_else_steam_s_else_its_torrents(monkeypatch, tmp_path):
    from play import qbittorrent
    monkeypatch.setattr(size_sweep, "proton_locations", lambda games: {"a": [A]})
    for cache in (proton_sync.SIZES, storage.STEAM_SIZES, qbittorrent.SIZES):
        monkeypatch.setattr(cache, "file", tmp_path / f"{id(cache)}.json")
        monkeypatch.setattr(cache, "_sizes", {})
    proton_sync.SIZES.set(str(A), 100)
    storage.STEAM_SIZES.set("10", 10)
    storage.STEAM_SIZES.set("20", 20)
    qbittorrent.SIZES.set("ab" * 20, 3)
    monkeypatch.setattr(qbittorrent, "group", lambda h: [h])
    games = [_game("A", "Steam (20, user)"), _game("Ten", "Steam (10, user)"), _game("T", "ab" * 20, system="PCSX2"),
             _game("Unknown", "Steam (30, user)")]
    assert size_sweep.game_sizes(games) == {"a": 100, "ten": 10, "t": 3}
