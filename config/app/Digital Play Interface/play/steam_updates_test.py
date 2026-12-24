"""play.steam_updates: the games played online whose copy here is behind Steam."""

from pathlib import Path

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


def test_update_takes_every_copy_on_every_machine_the_library_one_once(tmp_path, monkeypatch):
    """This machine's drives and the other machines' Homes and drives; a copy steamcmd didn't install is left alone,
    and the library's copy Proton Drive has is updated here only: Proton Drive brings it to the other machines."""
    from play import devices
    import paths
    library = tmp_path / "library"
    windows = "19851120 Windows"
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", True)
    monkeypatch.setattr(paths, "CLOUD_CONTENT", library)
    home = _copy(library / windows, "Dota 2", 570, 1)
    nvme = _copy(tmp_path / "nvme" / windows, "Dota 2", 570, 1)
    bare = tmp_path / "hdd" / windows / "Dota 2"  # (Copied from elsewhere: no appmanifest)
    bare.mkdir(parents=True)
    monkeypatch.setattr(steam_updates, "get_install_locations",
                        lambda title: [(windows, str(p)) for p in (home, nvme, bare)])
    monkeypatch.setattr(steam_updates, "_in_cloud", lambda path: path.is_relative_to(library))
    monkeypatch.setattr(devices, "ONLINE", {"desktop", "deck"})
    monkeypatch.setattr(devices, "matched_names", lambda: {})
    monkeypatch.setattr(storage, "locations", lambda platform: [])

    def device(host, games, drives=()):
        return devices.Device(host, devices.LAYOUT, "", 1, 1, games, drives)
    usb = devices.Drive("USB_HDD_2000GB", "ehdd", True, 1, 1, "/mnt/usb", {windows: f"/mnt/usb/{windows}"},
                        False, {f"{windows}/Dota 2": 9})
    desktop = device("desktop", {}, (usb,))
    deck = device("deck", {f"{windows}/Dota 2": 9})
    gone = device("macbook", {f"{windows}/Dota 2": 9})  # (Not answering)
    places = [devices.RemoteLocation("Deck", "remote", Path(f"/home/max/lib/{windows}"), Path("/"), True, "deck",
                                     deck, None, windows),
              devices.RemoteLocation("Macbook", "remote", Path(f"/home/max/lib/{windows}"), Path("/"), True,
                                     "macbook", gone, None, windows),
              devices.RemoteLocation("USB_HDD_2000GB", "ehdd", Path(f"/mnt/usb/{windows}"), Path("/mnt/usb"), True,
                                     "desktop", desktop, usb, windows)]
    monkeypatch.setattr(devices, "locations", lambda platform, here: places)
    game = _game("Dota 2", 570)
    local, remote, cloud_done = steam_updates.copies(game)
    assert local == [home, nvme] and cloud_done
    assert [(loc.host, path) for loc, path in remote] == [("desktop", Path(f"/mnt/usb/{windows}/Dota 2"))]
    # Without the library's copy here, the first machine keeping it updates it
    monkeypatch.setattr(steam_updates, "get_install_locations", lambda title: [(windows, str(nvme))])
    local, remote, _ = steam_updates.copies(game)
    assert local == [nvme]
    assert [(loc.host, str(path)) for loc, path in remote] == [("deck", f"/home/max/lib/{windows}/Dota 2"),
                                                               ("desktop", f"/mnt/usb/{windows}/Dota 2")]


def test_a_machine_off_and_a_drive_unplugged_get_the_update_once_back(tmp_path, monkeypatch):
    from play import devices
    import paths
    windows = "19851120 Windows"
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", True)
    monkeypatch.setattr(steam_updates, "get_install_locations", lambda title: [])
    monkeypatch.setattr(devices, "matched_names", lambda: {})
    monkeypatch.setattr(storage, "locations", lambda platform: [])
    monkeypatch.setattr(devices, "ONLINE", {"desktop"})
    lib = Path(f"/home/max/lib/{windows}")
    usb_out = devices.Drive("USB_HDD_2000GB", "ehdd")  # (Unplugged: nothing known of it)
    desktop = devices.Device("desktop", devices.LAYOUT, "", 1, 1, {}, (usb_out,))
    deck = devices.Device("deck", devices.LAYOUT, "", 1, 1, {f"{windows}/Dota 2": 9})
    macbook = devices.Device("macbook", devices.LAYOUT, "", 1, 1, {})

    def rows(usb_drive):
        return [devices.RemoteLocation("Deck", "remote", lib, lib, True, "deck", deck, None, windows),
                devices.RemoteLocation("Macbook", "remote", lib, lib, True, "macbook", macbook, None, windows),
                devices.RemoteLocation("USB_HDD_2000GB", "ehdd", Path("/mnt/usb"), Path("/mnt/usb"), True, "desktop",
                                       desktop, usb_drive, windows)]
    monkeypatch.setattr(devices, "locations", lambda platform, here: rows(usb_out))
    game = _game("Dota 2", 570)
    missed = steam_updates.unreached(game)
    assert missed == {"home:deck", "home:macbook", "USB_HDD_2000GB"}
    steam_updates.remember(game.normalized_title, missed, cloud=False)
    assert steam_updates.due(game) == set()  # Nothing back yet

    steam_updates._pending = None  # (Kept on disk: the interface started again)
    devices.ONLINE.update({"deck", "macbook"})  # Both answer: the deck has a copy, the macbook none
    assert steam_updates.due(game) == {"home:deck"}
    assert steam_updates.pending()[game.normalized_title]["places"] == ["USB_HDD_2000GB", "home:deck"]
    steam_updates.reached(game.normalized_title, {"home:deck"}, False)  # (The job, once done there)

    usb_in = devices.Drive("USB_HDD_2000GB", "ehdd", True, 1, 1, "/mnt/usb", {windows: "/mnt/usb"}, False,
                           {f"{windows}/Dota 2": 9})
    monkeypatch.setattr(devices, "locations", lambda platform, here: rows(usb_in))  # Plugged in again
    assert steam_updates.due(game) == {"USB_HDD_2000GB"}
    steam_updates.reached(game.normalized_title, {"USB_HDD_2000GB"}, False)
    assert steam_updates.pending() == {}
    assert paths.STEAM_UPDATES_PENDING.read_text().strip() == "{}"
