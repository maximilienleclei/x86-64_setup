"""play.steam_catchup: each machine brings its own copies to the build an Update asked for."""

import os
import threading
import time

import pytest

import paths
from play import scan, steam_catchup, storage
from save import proton_drive

W = scan.WINDOWS


def _copy(folder, build, app_id=570):
    (folder / "steamapps").mkdir(parents=True)
    (folder / f"steamapps/appmanifest_{app_id}.acf").write_text(f'"AppState"\n{{\n\t"buildid"\t\t"{build}"\n}}\n')
    return folder


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """This machine: its library (Proton Drive's) and a drive, each with its Windows folder."""
    library, drive = tmp_path / "library", tmp_path / "drive"
    (library / W).mkdir(parents=True)
    (drive / W).mkdir(parents=True)
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", True)
    monkeypatch.setattr(paths, "CLOUD_ROOT", tmp_path)
    monkeypatch.setattr(paths, "CLOUD_CONTENT", library)
    monkeypatch.setattr(paths, "STEAM_UPDATE_REQUESTS", tmp_path / "data")
    monkeypatch.setattr(paths, "STEAM_UPDATES_DONE", tmp_path / "state/done.json")
    monkeypatch.setattr(storage, "this_host", lambda: "deck")
    monkeypatch.setattr(storage, "locations", lambda platform: [
        storage.Location("Deck", "proton", library / W, library, host="deck"),
        storage.Location("NVMe", "nvme", drive / W, drive, host="deck"),
        storage.Location("USB", "ehdd", tmp_path / "unplugged" / W, tmp_path / "unplugged", host="deck")])
    cloud = set()
    monkeypatch.setattr(proton_drive, "in_cloud", lambda rel: rel in cloud)
    updated = []

    def steam_install(app_id, dest, account, p, c, update=False, prompt=True):
        assert update and not prompt  # (Nobody to type a password)
        if account == "nologin":
            raise storage.NotLoggedIn("no login")
        updated.append(dest)
        _copy_build(dest, app_id, 9)
    monkeypatch.setattr(storage, "steam_install", steam_install)
    return library / W, drive / W, cloud, updated


def _copy_build(folder, app_id, build):
    (folder / f"steamapps/appmanifest_{app_id}.acf").write_text(f'"AppState"\n{{\n\t"buildid"\t\t"{build}"\n}}\n')


def test_its_own_copies_behind_are_updated_once(machine):
    library, drive, cloud, updated = machine
    _copy(drive / "Dota 2", 1)
    _copy(library / "Dota 2", 9)  # Up to date
    (drive / "Dota (copied)").mkdir()  # No appmanifest: never downloaded whole again
    steam_catchup.ask(570, "Dota 2", "user", 9, {"Dota 2", "Dota (copied)"}, cloud=False)
    assert steam_catchup.catch_up() == [drive / "Dota 2"]
    assert steam_catchup.catch_up() == []
    _copy_build(drive / "Dota 2", 570, 10)  # Steam moved on, Update not asked again: left as it is
    assert steam_catchup.catch_up() == []
    steam_catchup.ask(570, "Dota 2", "user", 11, {"Dota 2"}, cloud=False)  # Asked again: done, the library's too
    assert steam_catchup.catch_up() == [library / "Dota 2", drive / "Dota 2"]


def test_the_library_copy_proton_drive_has_is_updated_by_one_machine_only(machine):
    library, drive, cloud, updated = machine
    _copy(library / "Dota 2", 1)
    cloud.add(proton_drive.rel(library / "Dota 2"))
    steam_catchup.ask(570, "Dota 2", "user", 9, {"Dota 2"}, cloud=False)  # The machine that asked did it
    assert steam_catchup.catch_up() == []
    steam_catchup.ask(570, "Dota 2", "user", 9, {"Dota 2"}, cloud=True)  # Nobody did: this one, and says so
    assert steam_catchup.catch_up() == [library / "Dota 2"]
    assert steam_catchup.requests()[0]["cloud"] is False


def test_without_a_login_kept_it_is_left_for_later(machine):
    library, drive, cloud, updated = machine
    _copy(drive / "Dota 2", 1)
    steam_catchup.ask(570, "Dota 2", "nologin", 9, {"Dota 2"}, cloud=False)
    assert steam_catchup.catch_up() == []
    steam_catchup.ask(570, "Dota 2", "user", 9, {"Dota 2"}, cloud=False)  # (Logged in since)
    assert steam_catchup.catch_up() == [drive / "Dota 2"]


def test_a_request_coming_is_seen_another_file_is_not(tmp_path):
    notify = steam_catchup._Inotify(tmp_path)
    assert not notify.changed()
    (tmp_path / "online.json").write_text("{}")
    assert not notify.changed()
    (tmp_path / ".steam_update.570.json.tmp").write_text("{}")
    os.replace(tmp_path / ".steam_update.570.json.tmp", tmp_path / "steam_update.570.json")  # (As Proton Drive does)
    assert notify.changed()


def test_the_game_running_is_waited_for(tmp_path, monkeypatch):
    assert steam_catchup.game_running() is None  # (No game started)
    paths.RUNNING_GAME.write_text(f"{os.getpid()}\n")
    fd = steam_catchup.game_running()
    assert fd is not None
    os.close(fd)
    paths.RUNNING_GAME.write_text("999999999\n")  # Ended (its pid gone)
    assert steam_catchup.game_running() is None


def test_steamcmds_of_two_processes_go_one_at_a_time(tmp_path, monkeypatch):
    import fcntl
    monkeypatch.setattr(paths, "STEAMCMD_HOME", tmp_path)
    with storage.STEAMCMD_LOCK:
        with open(tmp_path / ".digital-play-interface.lock", "a") as other:  # (Another process's open: its own lock)
            with pytest.raises(BlockingIOError):
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    with open(tmp_path / ".digital-play-interface.lock", "a") as other:
        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)  # Released


def test_an_update_under_way_waits_for_a_game_started_meanwhile(machine):
    library, drive, cloud, updated = machine
    _copy(drive / "Dota 2", 1)
    _copy(library / "Dota 2", 1)
    steam_catchup.ask(570, "Dota 2", "user", 9, {"Dota 2"}, cloud=False)
    control = storage.Control()
    control.pause()  # (A game started while the first copy was being updated)
    result = []
    thread = threading.Thread(target=lambda: result.append(steam_catchup.catch_up(control)), daemon=True)
    thread.start()
    time.sleep(0.2)
    assert not updated  # Waits
    control.resume()
    thread.join(5)
    assert result == [[library / "Dota 2", drive / "Dota 2"]]


def test_a_cancelled_catch_up_stops_at_once(machine):
    library, drive, cloud, updated = machine
    _copy(drive / "Dota 2", 1)
    steam_catchup.ask(570, "Dota 2", "user", 9, {"Dota 2"}, cloud=False)
    control = storage.Control()
    control.set()
    with pytest.raises(storage.Cancelled):
        steam_catchup.catch_up(control)
    assert not updated


def test_the_running_games_file_is_seen_when_written(tmp_path):
    pid_file = tmp_path / "digital-play-interface-game.pid"
    notify = steam_catchup._Inotify(tmp_path, lambda name: name == pid_file.name)
    (tmp_path / "other.pid").write_text("1\n")
    assert not notify.changed()
    pid_file.write_text(f"{os.getpid()}\n")
    assert notify.changed()
