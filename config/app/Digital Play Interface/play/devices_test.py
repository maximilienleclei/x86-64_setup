"""play.devices and play.remote: each machine's Home, and jobs on another one."""

import json
import os
import shlex
import stat
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import paths
from play import devices, remote, scan, storage

REAL_DRIVES = devices._drives  # (conftest.py replaces it for every test)
REAL_HOSTS = devices.hosts  # (Likewise)
WINDOWS = "19851120 Windows"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Today's layout in tmp_path: the library in it."""
    library = tmp_path / "consume/play/digital/content"
    (library / "19851120 Windows").mkdir(parents=True)
    monkeypatch.setattr(paths, "HOME", tmp_path)
    monkeypatch.setattr(paths, "CLOUD_ROOT", tmp_path)
    monkeypatch.setattr(paths, "CLOUD_CONTENT", library)
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", True)
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    return tmp_path


def _put(path: Path, text="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_this_machine_says_its_home_games_and_keeps_their_sizes_for_itself(home):
    windows = paths.CLOUD_CONTENT / "19851120 Windows"
    _put(windows / "Overcooked/oc.exe", "12345")
    _put(windows / ".Half-Life.partial/hl.exe", "being copied")  # Not a game yet
    device = devices.status()
    assert device.games == {"19851120 Windows/Overcooked": 5} and device.layout == devices.LAYOUT
    assert json.loads(devices.SIZES_FILE.read_text()) == {str(windows / "Overcooked"): 5}
    _put(windows / "Celeste/c.exe", "12")
    assert set(devices.status().games) == {"19851120 Windows/Overcooked", "19851120 Windows/Celeste"}
    assert devices.others() == []  # Its own isn't another's
    (windows / "Celeste/c.exe").unlink()
    (windows / "Celeste").rmdir()
    devices.status()
    assert json.loads(devices.SIZES_FILE.read_text()) == {str(windows / "Overcooked"): 5}  # A game gone: forgotten


def test_a_game_proton_drive_has_online_only_here_is_not_said(home, monkeypatch):
    """As the interface sees it: released (its own online-only mark), whatever its folder still holds."""
    from play import proton_sync
    _put(home / "consume/play/digital/content/19851120 Windows/Kept/k.exe")
    _put(home / "consume/play/digital/content/19851120 Windows/Released/.DS_Store")
    windows = "consume/play/digital/content/19851120 Windows"
    monkeypatch.setattr(proton_sync, "_state", lambda: ({f"{windows}/Kept": True, f"{windows}/Released": False}, set()))
    monkeypatch.setattr(proton_sync.proton_drive, "in_cloud", lambda path: True)
    assert list(devices.status().games) == ["19851120 Windows/Kept"]
    monkeypatch.setattr(proton_sync, "_state", lambda: (_ for _ in ()).throw(proton_sync.ProtonDriveError("no")))
    assert sorted(devices.status().games) == ["19851120 Windows/Kept", "19851120 Windows/Released"]  # No answer: all


def test_a_rom_patched_in_place_is_said_with_its_new_size(home):
    famicom = paths.CLOUD_CONTENT / "19830715 Family Computer"
    _put(famicom / "Dragon Quest.nes", "12345")
    _put(famicom / "Celeste/c.exe", "12")
    devices.status()
    _put(famicom / "Dragon Quest.nes", "1234567")
    _put(famicom / "Celeste/c.exe", "1234")  # A folder's size stays the one known (not walked again)
    assert devices.status().games == {"19830715 Family Computer/Dragon Quest.nes": 7,
                                      "19830715 Family Computer/Celeste": 2}


def test_a_machine_on_the_layout_before_says_so_and_is_never_used(home, monkeypatch):
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)
    monkeypatch.setattr(storage, "this_host", lambda: "deck")
    deck = devices.status()
    assert deck.layout == 1 and not deck.usable
    with pytest.raises(storage.JobError):
        devices.copy_to(home, _home_of(deck), lambda f, t: None, threading.Event())


def _home_of(device: devices.Device, platform: str = WINDOWS) -> devices.RemoteLocation:
    return devices._remote_locations(device, platform)[0][0]


def test_a_pull_from_this_machine_is_a_copy_here_not_through_ssh(drives, monkeypatch):
    """Both drives on the machine asked (by another one): copied there as a copy of its own, never by SSH to itself."""
    nvme, usb = drives
    _put(usb / f"consume#play#digital#content#{WINDOWS}", "")
    monkeypatch.setattr(storage, "_mounted", lambda root: True)
    monkeypatch.setattr(storage, "this_host", lambda: "desktop")
    monkeypatch.setattr(remote.devices, "status", lambda: None)
    monkeypatch.setattr(devices, "fetch", lambda *args: pytest.fail("Through SSH"))
    assert remote.main(["pull", "desktop", str(nvme / "Celeste"), "3", str(usb)]) == 0
    assert (usb / "Celeste/c.exe").read_text() == "123" and (nvme / "Celeste").exists()
    assert remote.main(["pull", "desktop", str(nvme), "3", str(usb)]) == 1  # Not a game of its own


def _fake_ssh(tmp_path: Path, monkeypatch) -> list[list[str]]:
    """ssh that runs the command here (the other machine is this one, its library the same
    folder); rsync's -e ssh too."""
    calls = []
    script = tmp_path / "bin/ssh"
    script.parent.mkdir()
    script.write_text("#!/bin/sh\n"
                      "while [ \"${1#-}\" != \"$1\" ]; do [ \"$1\" = -o ] && shift; shift; done\n"
                      "shift\n"  # The host
                      "exec sh -c \"$*\"\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{script.parent}:{os.environ['PATH']}")
    monkeypatch.setattr(devices, "SSH", [str(script)])
    monkeypatch.setattr(devices, "REMOTE_INTERFACE", Path(__file__).resolve().parents[1])
    monkeypatch.setattr(devices, "REMOTE_PYTHON", Path(sys.executable))
    real_run = storage._run

    def run(cmd, on_line, cancel, **kwargs):
        calls.append(cmd)
        return real_run(cmd, on_line, cancel, **kwargs)
    monkeypatch.setattr(storage, "_run", run)
    return calls


def _other_machine(home: Path, tmp_path: Path, monkeypatch):
    """remote.py there runs with the other machine's paths: this test's, which a script gives it (and
    says no status)."""
    other = tmp_path / "other_machine.py"
    other.write_text(
        "import sys\nfrom pathlib import Path\nimport paths\n"
        f"paths.CLOUD_ROOT = paths.HOME = Path({str(home)!r})\n"
        f"paths.CLOUD_CONTENT = Path({str(paths.CLOUD_CONTENT)!r})\npaths.HOME_IS_PROTON_DRIVE = True\n"
        "from play import devices, remote\ndevices.status = lambda: None\nsys.exit(remote.main(sys.argv[1:]))\n")
    monkeypatch.setattr(devices, "remote_command", lambda *args: " ".join(shlex.quote(a) for a in (
        "env", f"PYTHONPATH={devices.REMOTE_INTERFACE}", sys.executable, str(other), *args)))


def test_a_job_there_reports_its_progress_and_its_error(home, tmp_path, monkeypatch):
    _fake_ssh(tmp_path, monkeypatch)
    _other_machine(home, tmp_path, monkeypatch)
    with pytest.raises(storage.JobError, match="On Desktop"):
        devices.remote("desktop", ["no-such-action"], lambda f, t: None, threading.Event())


def test_remote_refuses_what_is_not_a_game_of_its_library_and_its_cloud_games(home, monkeypatch, capsys):
    monkeypatch.setattr(remote.devices, "status", lambda: None)
    for args in (["delete", str(home / ".ssh")], ["delete", str(paths.CLOUD_CONTENT)],
                 ["delete", str(paths.CLOUD_CONTENT / "19851120 Windows/x/y")], ["prepare", str(home / "app/x")]):
        assert remote.main(args) == 1, args
    _put(paths.CLOUD_CONTENT / "19851120 Windows/Half-Life/hl.exe")
    monkeypatch.setattr(remote.proton_drive, "in_cloud", lambda path: True)
    monkeypatch.setattr(remote.proton_drive, "rel", str)
    assert remote.main(["delete", str(paths.CLOUD_CONTENT / "19851120 Windows/Half-Life")]) == 1
    assert (paths.CLOUD_CONTENT / "19851120 Windows/Half-Life/hl.exe").exists()  # In Proton Drive: never deleted
    errors = [json.loads(line)["error"] for line in capsys.readouterr().out.splitlines()]
    assert "unsync it instead" in errors[-1]


def test_remote_refuses_everything_on_the_layout_before(home, monkeypatch, capsys):
    monkeypatch.setattr(paths, "HOME_IS_PROTON_DRIVE", False)
    monkeypatch.setattr(remote.devices, "status", lambda: None)
    assert remote.main(["status"]) == 1
    assert "layout before" in capsys.readouterr().out


def test_a_copy_to_another_machine_and_back(home, tmp_path, monkeypatch):
    """copy_to and copy_from through rsync and remote.py, the other machine being this one."""
    _fake_ssh(tmp_path, monkeypatch)
    monkeypatch.setenv("HOME", str(home))
    source = tmp_path / "drive/19851120 Windows/Overcooked"
    _put(source / "oc.exe", "game")
    _put(source / "data/level.dat", "level")
    device = devices.Device("desktop", devices.LAYOUT, "", 10**12, 10**12, {})
    monkeypatch.setattr(devices, "REMOTE_HOME", home)
    _other_machine(home, tmp_path, monkeypatch)
    dest = devices.copy_to(source, _home_of(device), lambda f, t: None, threading.Event())
    assert dest == paths.CLOUD_CONTENT / "19851120 Windows/Overcooked"
    assert (dest / "data/level.dat").read_text() == "level"
    assert not list((paths.CLOUD_CONTENT / "19851120 Windows").glob(".*"))  # No hidden copy left

    back = tmp_path / "back/19851120 Windows"
    loc = storage.Location("SSD", "nvme", back, back.parent)
    device = devices.Device("desktop", devices.LAYOUT, "", 10**12, 10**12, {"19851120 Windows/Overcooked": 9})
    copied = devices.copy_from(_home_of(device), "Overcooked", loc, lambda f, t: None, threading.Event())
    assert (copied / "oc.exe").read_text() == "game" and not list(back.glob(".*"))


@pytest.fixture
def drives(home, tmp_path, monkeypatch):
    """This machine's drives: an NVMe holding Windows games (a marker names its platform), plugged
    in, and the USB HDD's mount point, unplugged."""
    mnt = tmp_path / "mnt"
    nvme, usb = mnt / "NVMe_SSD_1000GB", mnt / "USB_HDD_2000GB"
    usb.mkdir(parents=True)
    _put(nvme / f"consume#play#digital#content#{WINDOWS}", "")
    _put(nvme / "Celeste/c.exe", "123")
    monkeypatch.setattr(scan, "MNT", mnt)
    monkeypatch.setattr(scan, "ROOTS", [paths.CLOUD_CONTENT, nvme, usb])
    monkeypatch.setattr(scan, "STORAGES", {"proton": [paths.CLOUD_CONTENT], "nvme": [nvme], "ehdd": [usb]})
    monkeypatch.setattr(storage, "_mounted", lambda root: root != usb)
    monkeypatch.setattr(devices, "_drives", REAL_DRIVES)
    return nvme, usb


def test_this_machine_says_its_drives_and_their_games(drives):
    nvme, usb = drives
    published = devices.status().drives
    assert [(d.name, d.storage, d.mounted) for d in published] == [
        ("NVMe_SSD_1000GB", "nvme", True), ("USB_HDD_2000GB", "ehdd", False)]
    assert published[0].games == {f"{WINDOWS}/Celeste": 3} and published[0].total > 0
    assert published[0].folder(WINDOWS) == nvme and published[0].folder("19941203 PlayStation") is None


def _drive(name, storage_label, mounted=True, games=None):
    root = f"/home/max/mnt/{name}"
    return devices.Drive(name, storage_label, mounted, 10**12 if mounted else 0, 10**11 if mounted else 0, root,
                         {WINDOWS: f"{root}/{WINDOWS}"} if mounted else {}, mounted, games or {})


def test_every_machines_homes_first_then_each_drive_once_whichever_machine_it_is_in(home, tmp_path, monkeypatch):
    mnt = tmp_path / "mnt"
    (mnt / "USB_HDD_2000GB").mkdir(parents=True)  # Its mount point here, unplugged
    monkeypatch.setattr(scan, "MNT", mnt)
    monkeypatch.setattr(scan, "STORAGES", {"nvme": [mnt / "NVMe_SSD_1000GB"], "hdd": [mnt / "SATA_HDD_8000GB"],
                                           "ehdd": [mnt / "USB_HDD_2000GB"]})
    monkeypatch.setattr(devices, "hosts", lambda: ("deck", "desktop", "legion", "macbook"))
    here = [storage.Location("Legion", "proton", paths.CLOUD_CONTENT / WINDOWS, paths.CLOUD_CONTENT, True, "legion"),
            storage.Location("USB_HDD_2000GB", "ehdd", mnt / "USB_HDD_2000GB", mnt / "USB_HDD_2000GB", True, "legion")]
    desktop = devices.Device("desktop", devices.LAYOUT, "", 1, 1, {}, (
        _drive("NVMe_SSD_1000GB", "nvme", games={f"{WINDOWS}/Celeste": 5}), _drive("SATA_HDD_8000GB", "hdd"),
        _drive("USB_HDD_2000GB", "ehdd")))
    macbook = devices.Device("macbook", devices.LAYOUT, "", 1, 1, {}, (_drive("USB_HDD_2000GB", "ehdd", False),))
    deck = devices.Device("deck", devices.LAYOUT, "", 1, 1, {}, ())
    monkeypatch.setattr(devices, "others", lambda: [deck, desktop, macbook])
    places = devices.locations(WINDOWS, here)
    assert [p.name for p in places] == ["Deck", "Desktop", "Legion", "Macbook",
                                        "NVMe_SSD_1000GB", "SATA_HDD_8000GB", "USB_HDD_2000GB"]
    assert [p.host for p in places] == ["deck", "desktop", "legion", "macbook", "desktop", "desktop", "desktop"]
    assert [devices.drive_name(p) for p in places[:4]] == [None] * 4
    nvme = places[4]
    assert nvme.path == Path(f"/home/max/mnt/NVMe_SSD_1000GB/{WINDOWS}") and nvme.size("Celeste") == 5
    assert nvme.space() == storage.Space(10**12, 10**11) and not nvme.available  # Offline
    monkeypatch.setattr(devices, "ONLINE", {"desktop"})
    assert nvme.available

    # Plugged in nowhere: here (this machine has a mount point for it), once
    desktop = devices.Device("desktop", devices.LAYOUT, "", 1, 1, {}, (_drive("USB_HDD_2000GB", "ehdd", False),))
    monkeypatch.setattr(devices, "others", lambda: [desktop, macbook])
    places = devices.locations(WINDOWS, here)
    assert places[-1] is here[1]

    # Not heard from (the deck, the desktop's drives): each still in its place, greyed out
    assert [p.name for p in places] == ["Deck", "Desktop", "Legion", "Macbook",
                                        "NVMe_SSD_1000GB", "SATA_HDD_8000GB", "USB_HDD_2000GB"]
    deck, nvme = places[0], places[4]
    assert deck.host == "deck" and not deck.usable and deck.space() is None and deck.size("Celeste") is None
    assert devices.drive_name(nvme) == "NVMe_SSD_1000GB" and nvme.storage == "nvme" and not nvme.usable
    assert nvme.space() is None and nvme.size("Celeste") is None


def test_the_rows_are_the_same_before_any_machine_answers(home, tmp_path, monkeypatch):
    mnt = tmp_path / "mnt"
    monkeypatch.setattr(scan, "MNT", mnt)
    monkeypatch.setattr(scan, "STORAGES", {"nvme": [mnt / "NVMe_SSD_1000GB"], "ehdd": [mnt / "USB_HDD_2000GB"]})
    monkeypatch.setattr(devices, "hosts", lambda: ("deck", "desktop", "legion"))
    here = [storage.Location("Legion", "proton", paths.CLOUD_CONTENT / WINDOWS, paths.CLOUD_CONTENT, True, "legion")]
    before = [p.name for p in devices.locations(WINDOWS, here)]
    desktop = devices.Device("desktop", devices.LAYOUT, "", 1, 1, {}, (_drive("NVMe_SSD_1000GB", "nvme"),))
    monkeypatch.setattr(devices, "others", lambda: [desktop])
    assert [p.name for p in devices.locations(WINDOWS, here)] == before == [
        "Deck", "Desktop", "Legion", "NVMe_SSD_1000GB", "USB_HDD_2000GB"]


def test_remote_works_on_its_drives_games_too(drives, monkeypatch, capsys):
    nvme, usb = drives
    monkeypatch.setattr(remote.devices, "status", lambda: None)
    assert remote.main(["delete", str(nvme / "Celeste")]) == 0
    assert not (nvme / "Celeste").exists()
    assert remote.main(["prepare", str(nvme / ".Hades.partial")]) == 0  # (The drive root is its Windows folder)
    assert remote.main(["prepare", str(usb / ".Hades.partial")]) == 1  # Unplugged
    assert remote.main(["unsync", str(nvme / "Hades")]) == 1  # Proton Drive's games are in the library only
    assert remote.main(["delete", str(nvme)]) == 1


def test_remote_updates_a_steam_copy_only_when_behind_and_installed_by_steamcmd(home, monkeypatch, capsys):
    monkeypatch.setattr(remote.devices, "status", lambda: None)
    windows = paths.CLOUD_CONTENT / WINDOWS
    _put(windows / "Dota 2/steamapps/appmanifest_570.acf", '"AppState"\n{\n\t"buildid"\t\t"5"\n}\n')
    (windows / "Celeste").mkdir()
    updated = []
    monkeypatch.setattr(storage, "steam_install", lambda app_id, dest, account, p, c, update=False:
                        updated.append((app_id, dest.name, account, update)))
    assert remote.main(["steam-update", "570", "user", str(windows / "Dota 2"), "5"]) == 0
    assert updated == []  # Up to date
    assert remote.main(["steam-update", "570", "user", str(windows / "Dota 2"), "6"]) == 0
    assert updated == [(570, "Dota 2", "user", True)]
    assert remote.main(["steam-update", "570", "user", str(windows / "Celeste"), "6"]) == 0
    assert len(updated) == 1  # No appmanifest: never downloaded whole again
    assert remote.main(["steam-update", "570", "user", str(home), "6"]) == 1  # Not a game


def _game(key, name, system):
    from library.registry import Game
    return Game(id=0, title=name, normalized_title=key, name=name, system=system, release_date="1996-01-01")


def test_where_games_are_on_the_other_machines_for_the_sidebars_ovals(home, monkeypatch):
    desktop = devices.Device("desktop", devices.LAYOUT, "1", 1, 1, {f"{WINDOWS}/Teardown": 1}, (
        _drive("NVMe_SSD_1000GB", "nvme", games={f"{WINDOWS}/Elden Ring": 5}),
        _drive("USB_HDD_2000GB", "ehdd", False, games={f"{WINDOWS}/Hades": 5})))
    deck = devices.Device("deck", devices.LAYOUT, "1", 1, 1, {f"{WINDOWS}/Teardown": 1,
                                                              "19941203 PlayStation/Tomb Raider": 1}, ())
    monkeypatch.setattr(devices, "others", lambda: [deck, desktop])
    devices.set_games([_game("teardown", "Teardown", "Windows"), _game("elden ring", "ELDEN RING", "Windows"),
                       _game("hades", "Hades", "Windows"), _game("tomb raider 1996", "Tomb Raider", "SwanStation"),
                       _game("tomb raider", "Tomb Raider", "Windows")])
    # Not the Windows Tomb Raider: the same name, another platform; Hades: on an unplugged drive
    assert devices.places() == {"teardown": {"home:deck", "home:desktop"}, "elden ring": {"nvme"},
                                "tomb raider 1996": {"home:deck"}}


def test_the_other_machines_roms_and_romsets_are_matched_to_their_games(home, monkeypatch):
    from library.registry import Game
    games = [Game(id=0, title=n, normalized_title=k, name=n, system=s, release_date="1986-01-01")
             for k, n, s in (("metroid", "Metroid", "Mesen"), ("donkey kong", "Donkey Kong", "MAME"),
                             ("teardown", "Teardown", "Windows"))]
    desktop = devices.Device("desktop", devices.LAYOUT, "1", 1, 1, {
        "19830715 Family Computer/Metroid.fds": 1, "19711101 Arcade/dkong.zip": 1,
        "19711101 Arcade/neogeo.zip": 1}, (_drive("NVMe_SSD_1000GB", "nvme", games={f"{WINDOWS}/Teardown": 5}),))
    monkeypatch.setattr(devices, "others", lambda: [desktop])
    devices.set_games(games)
    assert devices.matched_names() == {"metroid": {"Metroid.fds"}, "donkey kong": {"dkong.zip"},
                                       "teardown": {"Teardown"}}
    assert devices.places()["metroid"] == {"home:desktop"}


def test_every_other_machine_is_asked_and_one_not_answering_has_no_rows(home, monkeypatch):
    answers = {"desktop": devices.Device("desktop", devices.LAYOUT, "1", 1, 1), "deck": None}
    asked = []

    def ask(host):
        asked.append(host)
        return answers[host]
    monkeypatch.setattr(devices, "hosts", lambda: ("deck", "desktop", "legion"))
    monkeypatch.setattr(devices, "ask", ask)
    monkeypatch.setattr(devices, "measure_link", lambda host: None)
    monkeypatch.setattr(devices, "over_cable", lambda host: False)
    assert devices.refresh_online()  # (Seen for the first time)
    assert sorted(asked) == ["deck", "desktop"]  # Never itself
    assert [d.host for d in devices.others()] == ["desktop"] and devices.ONLINE == {"desktop"}
    answers["desktop"] = devices.Device("desktop", devices.LAYOUT, "2", 1, 1)
    assert not devices.refresh_online()  # The same but for when it was said
    answers["desktop"] = devices.Device("desktop", devices.LAYOUT, "3", 1, 1, {f"{WINDOWS}/Hades": 5})
    assert devices.refresh_online()  # What it has changed
    answers["desktop"] = None
    assert devices.refresh_online() and devices.others() == [] and devices.ONLINE == set()  # Gone


def test_a_machine_ssh_reaches_over_a_cable_is_direct_and_its_places_with_it(home, monkeypatch):
    # What ssh -G and ip route get say: the desktop over the cable, the deck over the tailnet, the macbook
    # through a gateway, legion this machine's own address
    addresses = {"desktop": "10.42.0.1", "deck": "100.64.0.3", "macbook": "192.168.2.20", "legion": "100.64.0.2"}
    routes = {"10.42.0.1": "10.42.0.1 dev enp6s0 src 10.42.0.2 uid 1000",
              "100.64.0.3": "100.64.0.3 dev tailscale0 table 52 src 100.64.0.2 uid 1000",
              "192.168.2.20": "192.168.2.20 via 192.168.2.1 dev wlan0 src 192.168.2.10 uid 1000",
              "100.64.0.2": "local 100.64.0.2 dev lo table local src 100.64.0.2 uid 1000"}

    def run(cmd, **kwargs):
        out = f"user max\nhostname {addresses[cmd[-1]]}\nport 22\n" if "-G" in cmd else routes[cmd[-1]] + "\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")
    monkeypatch.setattr(devices.subprocess, "run", run)
    assert [h for h in sorted(addresses) if devices.over_cable(h)] == ["desktop"]

    drive = devices.Drive("NVMe_SSD_1000GB", "nvme", True)
    answers = {"desktop": devices.Device("desktop", devices.LAYOUT, "1", 1, 1, {}, (drive,)),
               "deck": devices.Device("deck", devices.LAYOUT, "1", 1, 1)}
    monkeypatch.setattr(devices, "hosts", lambda: ("deck", "desktop", "legion"))
    monkeypatch.setattr(devices, "ask", lambda host: answers.get(host))
    monkeypatch.setattr(devices, "measure_link", lambda host: None)
    devices.refresh_online()
    assert devices.DIRECT == {"desktop"}
    assert devices.direct_places() == {"home:desktop", "nvme"}  # Not the deck's Home
    routes["10.42.0.1"] = routes["100.64.0.3"]  # The cable unplugged: the tailnet
    assert devices.refresh_online() and devices.DIRECT == set() and devices.direct_places() == set()


def test_a_status_is_only_ever_its_own_machines():
    line = json.dumps({"status": devices._as_dict(devices.Device("deck", devices.LAYOUT, "1", 1, 1))})
    assert devices._status_of("deck", line).host == "deck"
    assert devices._status_of("desktop", line) is None
    assert devices._status_of("deck", "not json") is None


def test_the_machines_are_x86_64_setups():
    assert {"desktop", "legion"} <= set(REAL_HOSTS())


def test_an_unplugged_drives_sizes_are_kept_for_when_it_comes_back(drives, monkeypatch):
    nvme, usb = drives
    devices.status()
    known = json.loads(devices.SIZES_FILE.read_text())
    assert known == {str(nvme / "Celeste"): 3}
    monkeypatch.setattr(storage, "_mounted", lambda root: False)
    devices.status()
    assert json.loads(devices.SIZES_FILE.read_text()) == known
