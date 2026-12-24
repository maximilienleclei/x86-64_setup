"""StorageService: one job per game; jobs that share no slot (a drive, a machine's internet) run at once,
the others wait their turn, in order."""

import os
import threading
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtWidgets import QApplication

from library.registry import Game
from play import scan, storage
from play.storage import Location
from ui.interface.storage import StorageService, internet_slot, path_slot, place_slot


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def service(app, monkeypatch):
    monkeypatch.setattr(storage, "this_host", lambda: "desktop")
    s = StorageService()
    yield s
    for job in s.jobs:
        job.cancel.set()
    _wait_until(lambda: not s.jobs)


def _game(name: str) -> Game:
    return Game(id=hash(name) % 1000, title=name, normalized_title=name.lower(), system="Windows", source="")


def _wait_until(condition, timeout=5):
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    QApplication.processEvents()
    return condition()


class _Gate:
    """A job's run that says it started, then waits to be let go (or cancelled)."""

    def __init__(self):
        self.started, self.release = threading.Event(), threading.Event()

    def __call__(self, on_progress, cancel):
        self.started.set()
        while not self.release.wait(0.01):
            if cancel.is_set():
                raise storage.Cancelled()


def _start(service, name, slots):
    gate = _Gate()
    assert service._start(_game(name), f"Job {name}", gate, done="Done", slots=slots)
    return gate


def test_jobs_on_different_slots_run_at_once(service):
    a = _start(service, "A", ["SATA_SSD_240GB", "Desktop's internet"])
    b = _start(service, "B", ["NVMe_SSD_1000GB", "Legion's internet"])
    assert a.started.wait(2) and b.started.wait(2)
    a.release.set()
    b.release.set()
    assert _wait_until(lambda: not service.jobs)


def test_a_job_waits_for_its_slot_then_starts(service):
    finished = []
    service.finished.connect(lambda job, ok, message: finished.append((job.game.name, ok)))
    a = _start(service, "A", ["Desktop's internet", "SATA_SSD_240GB"])
    b = _start(service, "B", ["Desktop's internet", "NVMe_SSD_1000GB"])  # The same machine's internet
    assert a.started.wait(2)
    time.sleep(0.05)
    assert not b.started.is_set()
    assert service.job_for("b").text == "Waiting for Desktop's internet"
    a.release.set()
    assert b.started.wait(2)
    b.release.set()
    assert _wait_until(lambda: len(finished) == 2)
    assert finished == [("A", True), ("B", True)]


def test_a_waiting_job_keeps_its_slots_from_later_ones(service):
    """C needs only the drive B waits for: it waits behind B instead of passing it."""
    a = _start(service, "A", ["Desktop's internet"])
    b = _start(service, "B", ["Desktop's internet", "SATA_SSD_240GB"])
    c = _start(service, "C", ["SATA_SSD_240GB"])
    d = _start(service, "D", ["NVMe_SSD_1000GB"])  # Nothing in common: runs
    assert a.started.wait(2) and d.started.wait(2)
    time.sleep(0.05)
    assert not b.started.is_set() and not c.started.is_set()
    a.release.set()
    assert b.started.wait(2)
    assert not c.started.is_set()
    b.release.set()
    assert c.started.wait(2)
    c.release.set()
    d.release.set()


def test_one_job_per_game(service):
    gate = _start(service, "A", ["SATA_SSD_240GB"])
    assert not service._start(_game("A"), "Again", _Gate(), done="Done", slots=["NVMe_SSD_1000GB"])
    gate.release.set()


def test_cancelling_a_waiting_job_drops_it(service):
    finished = []
    service.finished.connect(lambda job, ok, message: finished.append((job.game.name, ok, message)))
    a = _start(service, "A", ["SATA_SSD_240GB"])
    b = _start(service, "B", ["SATA_SSD_240GB"])
    service.cancel(_game("B"))
    assert _wait_until(lambda: finished == [("B", False, "Cancelled")])
    assert [j.game.name for j in service.jobs] == ["A"]
    a.release.set()
    assert _wait_until(lambda: not service.jobs)
    assert not b.started.is_set()


def test_cancelling_a_running_job_starts_the_next(service):
    a = _start(service, "A", ["SATA_SSD_240GB"])
    b = _start(service, "B", ["SATA_SSD_240GB"])
    assert a.started.wait(2)
    service.cancel(_game("A"))
    assert b.started.wait(2)
    b.release.set()


def test_slots_of_places_and_paths(monkeypatch):
    monkeypatch.setattr(storage, "this_host", lambda: "desktop")
    drive = scan.MNT / "SATA_SSD_240GB"
    assert place_slot(Location("SATA_SSD_240GB", "hdd", drive / "W", drive, host="desktop")) == "SATA_SSD_240GB"
    home = scan.HOME / "games"
    assert place_slot(Location("Desktop", "home", home, home, host="desktop")) == "Desktop's Home"
    assert path_slot(drive / "W" / "Game") == "SATA_SSD_240GB"
    assert path_slot(home / "Game") == "Desktop's Home"
    assert internet_slot() == "Desktop's internet" and internet_slot("legion") == "Legion's internet"


def test_a_steam_install_and_a_copy_on_other_drives_run_at_once(service, monkeypatch, tmp_path):
    installing, copying, release = threading.Event(), threading.Event(), threading.Event()

    def steam_install(app_id, dest, account, p, c):
        installing.set()
        release.wait(2)

    def copy(src, loc, p, c):
        copying.set()
        release.wait(2)
    monkeypatch.setattr(storage, "steam_install", steam_install)
    monkeypatch.setattr(storage, "copy", copy)
    nvme, sata = scan.MNT / "NVMe_SSD_1000GB", scan.MNT / "SATA_SSD_240GB"
    hdd = scan.MNT / "USB_HDD_2000GB"
    steam = Game(id=1, title="S", normalized_title="s", system="Windows", source="Steam (10, user)")
    assert service.install(steam, Location("NVMe_SSD_1000GB", "nvme", nvme / "W", nvme, host="desktop"))
    assert service.copy(_game("C"), sata / "W" / "C", Location("USB_HDD_2000GB", "hdd", hdd / "W", hdd, host="desktop"))
    assert installing.wait(2) and copying.wait(2)
    release.set()
    assert _wait_until(lambda: not service.jobs)


def test_a_steam_update_takes_every_copy_one_failing_not_stopping_the_others(service, monkeypatch, tmp_path):
    from play import devices, steam_updates
    nvme, sata = scan.MNT / "NVMe_SSD_1000GB/W/S", scan.MNT / "SATA_SSD_240GB/W/S"
    deck = devices.RemoteLocation("Deck", "remote", Path("/home/max/lib/W"), Path("/"), True, "deck", None, None, "W")
    monkeypatch.setattr(steam_updates, "places", lambda game, only=None: ([nvme, sata], [(deck, deck.path / "S")]))
    monkeypatch.setattr(steam_updates, "copies", lambda game, only=None, cloud=True: ([nvme, sata], [(deck, deck.path / "S")], False))
    monkeypatch.setattr(steam_updates, "unreached", lambda game: set())
    monkeypatch.setattr(storage, "STEAM_BUILDS", storage.SizeCache(tmp_path / "builds.json"))
    storage.STEAM_BUILDS.set("10", 7)
    monkeypatch.setattr(storage, "installed_build", lambda folder, app_id: 7 if folder == sata else 6)
    done = []

    def steam_install(app_id, dest, account, p, c, update=False):
        done.append(("here", dest, update))
        raise storage.JobError("No space")
    monkeypatch.setattr(storage, "steam_install", steam_install)
    monkeypatch.setattr(devices, "remote", lambda host, args, p, c: done.append((host, args)))
    finished = []
    service.finished.connect(lambda job, ok, message: finished.append((ok, message)))
    steam = Game(id=1, title="S", normalized_title="s", system="Windows", source="Steam (10, user)")
    assert service.steam_update(steam)
    assert _wait_until(lambda: finished)
    assert done == [("here", nvme, True),  # (sata: up to date already)
                    ("deck", ["steam-update", "10", "user", "/home/max/lib/W/S", "7"])]
    assert finished[0][0] is False and "NVMe_SSD_1000GB" in finished[0][1] and "No space" in finished[0][1]


def test_a_steam_update_remembers_the_places_it_missed_then_does_them_only(service, monkeypatch, tmp_path):
    from play import devices, steam_updates
    deck = devices.RemoteLocation("Deck", "remote", Path("/home/max/lib/W"), Path("/"), True, "deck", None, None, "W")
    monkeypatch.setattr(storage, "STEAM_BUILDS", storage.SizeCache(tmp_path / "builds.json"))
    asked = []

    def copies(game, only=None, cloud=True):
        asked.append((only, cloud))
        return ([], [(deck, deck.path / "S")], False) if only else ([], [], False)
    monkeypatch.setattr(steam_updates, "places", lambda game, only=None: ([], [(deck, deck.path / "S")] if only else []))
    monkeypatch.setattr(steam_updates, "copies", copies)
    monkeypatch.setattr(steam_updates, "unreached", lambda game: {"home:deck"})
    remote = []
    monkeypatch.setattr(devices, "remote", lambda host, args, p, c: remote.append(host))
    finished = []
    service.finished.connect(lambda job, ok, message: finished.append(ok))
    steam = Game(id=1, title="S", normalized_title="s", system="Windows", source="Steam (10, user)")
    assert service.steam_update(steam)
    assert _wait_until(lambda: finished)
    assert steam_updates.pending() == {"s": {"places": ["home:deck"], "cloud": True}}  # (No library copy updated)
    assert service.steam_update(steam, {"home:deck"})  # The deck answers again
    assert _wait_until(lambda: len(finished) == 2)
    assert asked == [(None, True), ({"home:deck"}, True)] and remote == ["deck"] and finished == [True, True]
    assert steam_updates.pending() == {}
