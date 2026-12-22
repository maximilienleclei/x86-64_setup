"""What a place has: this machine's from the scan, another's as it said; the largest first."""

from pathlib import Path

import pytest

from library import Game
from play import config, devices, place_games, storage

WINDOWS, SWITCH, ARCADE = "19851120 Windows", "20170303 Nintendo Switch", "19710101 Arcade"


def _game(title, name, system="Windows"):
    return Game(id=0, title=name, normalized_title=title, system=system)


@pytest.fixture
def library():
    devices.set_games([_game("celeste", "Celeste"), _game("tunic", "Tunic"), _game("doom", "DOOM"),
                       _game("doom ii", "DOOM II"), _game("pikmin 4", "Pikmin 4", "Eden")])


def _names(entries):
    return [(e.name, e.size) for e in entries]


def test_this_machines_games_largest_first_once_measured(library, tmp_path, monkeypatch):
    folder = tmp_path / WINDOWS
    sizes = {"Celeste": 10, "Tunic": 300, "DOOM, DOOM II": 50}
    for name, size in sizes.items():
        (folder / name).mkdir(parents=True)
        (folder / name / "data").write_bytes(b"x" * size)
    rom = tmp_path / SWITCH / "Pikmin 4.nsp"
    rom.parent.mkdir()
    rom.write_bytes(b"x" * 100)
    (rom.parent / "Pikmin 4.update.nsp").write_bytes(b"x" * 7)
    both = [(WINDOWS, str(folder / "DOOM, DOOM II"))]
    monkeypatch.setattr(config, "_scanned", {
        "celeste": [(WINDOWS, str(folder / "Celeste")), (WINDOWS, f"{tmp_path}2/{WINDOWS}/Celeste")],
        "tunic": [(WINDOWS, str(folder / "Tunic"))], "doom": both, "doom ii": both, "pikmin 4": [(SWITCH, str(rom))]})
    loc = storage.Location("A", "nvme", folder, tmp_path)
    entries = place_games.games_in(loc)
    assert {e.size for e in entries} == {None} and len(entries) == 4  # (The copy elsewhere isn't there)
    entries = place_games.with_sizes(entries, place_games.measured(tmp_path, entries))
    assert _names(entries) == [("Tunic", 300), ("Pikmin 4", 107), ("DOOM, DOOM II", 50), ("Celeste", 10)]


def test_a_deleted_games_size_is_forgotten(library, tmp_path):
    game = tmp_path / "Celeste"
    game.mkdir()
    (game / "data").write_bytes(b"x" * 10)
    assert devices.sizes_here(tmp_path, [game]) == {game: 10}
    (game / "data").unlink()
    game.rmdir()
    assert devices.sizes_here(tmp_path, []) == {} and devices._known_sizes() == {}


def test_a_launchers_game_is_measured_every_time(tmp_path):
    """Its folder is made before the launcher installs the game into it."""
    entries = []
    for name, source in (("Launched", "Battle.net"), ("Other", "Steam (1, a)")):
        (tmp_path / name).mkdir()
        entries.append(place_games.PlaceGame((Game(id=0, title=name, normalized_title=name, source=source),), tmp_path / name))
    assert set(place_games.measured(tmp_path, entries).values()) == {0}
    for e in entries:
        (e.path / "data").write_bytes(b"x" * 10)
    assert place_games.measured(tmp_path, entries) == {tmp_path / "Launched": 10, tmp_path / "Other": 0}


def test_another_machines_games_with_what_goes_with_them(library, monkeypatch):
    root = "/home/max/mnt/NVMe_SSD_1000GB"
    drive = devices.Drive("NVMe_SSD_1000GB", "nvme", True, 10, 5, root,
                          {WINDOWS: f"{root}/{WINDOWS}", SWITCH: f"{root}/{SWITCH}"}, True,
                          {f"{WINDOWS}/Celeste": 5, f"{SWITCH}/Pikmin 4.nsp": 4, f"{SWITCH}/Pikmin 4.update.nsp": 3,
                           f"{WINDOWS}/Not in the list": 99})
    device = devices.Device("desktop", devices.LAYOUT, "now", 1, 1, {f"{WINDOWS}/Tunic": 8}, (drive,))
    monkeypatch.setattr(devices, "_live", {"desktop": device})
    home, nvme = [loc for loc, _ in devices._remote_locations(device, WINDOWS)]
    assert _names(place_games.games_in(home)) == [("Tunic", 8)]
    entries = place_games.games_in(nvme)
    assert _names(entries) == [("Pikmin 4", 7), ("Celeste", 5)]
    assert entries[0].path == Path(root) / SWITCH / "Pikmin 4.nsp"  # Whatever the row's platform


def test_a_romsets_disc_images_are_part_of_it():
    beside = {"cvs2.zip", "cvs2", "mvsc2.zip"}
    assert devices._part_of("cvs2", beside) == "cvs2.zip"
    assert devices._part_of("cvs2.zip", beside) is None and devices._part_of("mvsc2.zip", beside) is None
