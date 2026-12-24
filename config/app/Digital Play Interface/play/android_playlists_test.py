import json

import pytest

from library.registry import Game
from play import android_playlists as ap


def _g(key, name, system, date):
    return Game(id=0, title=name, normalized_title=key, name=name, system=system, release_date=date)


GAMES = [
    _g("pong", "Pong", "MAME", "1972-11-29"),
    _g("zelda ii the adventure of link", "Zelda II: The Adventure of Link", "Mesen", "1987-01-14"),
    _g("dragon quest", "Dragon Quest", "Mesen", "1986-05-27"),
    _g("crash bandicoot", "Crash Bandicoot", "SwanStation", "1996-09-09"),
    _g("donkey kong", "Donkey Kong", "MAME", "1981-07-09"),
    _g("mario kart ds", "Mario Kart DS", "melonDS DS", "2005-11-14"),
]


def _library(tmp_path):
    lib = tmp_path / "content"
    nes = lib / "19830715 Family Computer"
    nes.mkdir(parents=True)
    (nes / "Zelda II: The Adventure of Link.nes").write_bytes(b"")
    (nes / "Dragon Quest.nes").write_bytes(b"")
    (nes / "Homebrew.nes").write_bytes(b"")  # Not in games.tsv
    (nes / ".proton-drive-tmp-x").write_bytes(b"")
    crash = lib / "19941203 PlayStation" / "Crash Bandicoot"
    crash.mkdir(parents=True)
    (crash / "Crash Bandicoot.cue").write_text("")
    (crash / "Crash Bandicoot.bin").write_bytes(b"")
    arcade = lib / "19711101 Arcade"
    arcade.mkdir()
    (arcade / "dkong.zip").write_bytes(b"")
    (arcade / "pong.zip").write_bytes(b"")
    (arcade / "neogeo.zip").write_bytes(b"")  # A BIOS: not a game
    ds = lib / "20041121 Nintendo DS"
    ds.mkdir()
    (ds / "Mario Kart DS.nds").write_bytes(b"")
    switch = lib / "20170303 Nintendo Switch"  # Eden's: not RetroArch's
    switch.mkdir()
    (switch / "Pikmin 4.nsp").write_bytes(b"")
    (lib / "19851120 Windows").mkdir()  # Not sent
    return lib


SENT = ap.Ignores(".proton-drive-tmp-*\n!/19711101 Arcade\n!/19830715 Family Computer\n"
                  "!/19941203 PlayStation\n!/20041121 Nintendo DS\n!/20170303 Nintendo Switch\n*\n")
DEVICE_LIST = ap.Ignores("// A device's include list\n/19711101 Arcade/pong.zip\n"
                         "/20041121 Nintendo DS/Mario Kart DS*\n!/19711101 Arcade\n"
                         "!/19830715 Family Computer\n!/20041121 Nintendo DS\n*\n")


def _view(path):
    return path.replace(":", "∶")


def test_ignores_first_matching_line_decides_for_a_path_and_what_is_below_it():
    assert DEVICE_LIST.allows("19830715 Family Computer/Dragon Quest.nes")
    assert not DEVICE_LIST.allows("19711101 Arcade/pong.zip")
    assert DEVICE_LIST.allows("19711101 Arcade/dkong.zip")
    assert not DEVICE_LIST.allows("20041121 Nintendo DS/Mario Kart DS.nds")
    assert not DEVICE_LIST.allows("19941203 PlayStation/Crash Bandicoot/Crash Bandicoot.cue")
    assert not SENT.allows("19830715 Family Computer/.proton-drive-tmp-x")
    assert ap.Ignores("(?i)/abc*\n").allows("ABCD") is False
    assert ap.Ignores("/a/**/c\n").allows("a/b/x/c") is False
    assert ap.Ignores("/a/*/c\n").allows("a/b/x/c") is True


def test_labels_put_the_release_date_first():
    assert ap.label("Zelda II: The Adventure of Link", "1987-01-14") == "1987-01-14 Zelda II: The Adventure of Link"
    assert ap.label("Homebrew", "") == "Homebrew"
    assert ap.dashed("19830715") == "1983-07-15"


def test_entries_are_the_sent_games_a_core_plays(tmp_path):
    lib = _library(tmp_path)
    entries = {e.content: e for e in ap.library_entries(lib, GAMES, SENT)}
    assert set(entries) == {
        "19830715 Family Computer/Zelda II: The Adventure of Link.nes",
        "19830715 Family Computer/Dragon Quest.nes",
        "19830715 Family Computer/Homebrew.nes",
        "19941203 PlayStation/Crash Bandicoot/Crash Bandicoot.cue",
        "19711101 Arcade/dkong.zip",
        "19711101 Arcade/pong.zip",
        "20041121 Nintendo DS/Mario Kart DS.nds",
    }
    assert entries["19711101 Arcade/dkong.zip"].label == "1981-07-09 Donkey Kong"
    assert entries["19711101 Arcade/dkong.zip"].system == "MAME"
    assert entries["19830715 Family Computer/Homebrew.nes"].label == "Homebrew"
    assert entries["19830715 Family Computer/Homebrew.nes"].system == "Mesen"
    assert entries["19941203 PlayStation/Crash Bandicoot/Crash Bandicoot.cue"].entry == \
        "19941203 PlayStation/Crash Bandicoot"


def test_a_device_gets_its_own_games_by_date_with_its_paths_and_cores(tmp_path):
    entries = ap.library_entries(_library(tmp_path), GAMES, SENT)
    lists = ap.playlists(ap.Device(user=25), entries, DEVICE_LIST.allows, _view)
    assert set(lists) == {"19830715 Family Computer.lpl", "19711101 Arcade.lpl"}
    nes = json.loads(lists["19830715 Family Computer.lpl"])
    assert [i["label"] for i in nes["items"]] == [
        "1986-05-27 Dragon Quest", "1987-01-14 Zelda II: The Adventure of Link", "Homebrew"]
    zelda = nes["items"][1]
    assert zelda["path"] == ("/storage/emulated/25/consume#play#digital#content/"
                             "19830715 Family Computer/Zelda II∶ The Adventure of Link.nes")
    assert zelda["core_path"] == "/data/user/25/com.retroarch.aarch64/cores/mesen_libretro_android.so"
    assert nes["sort_mode"] == 2
    arcade = json.loads(lists["19711101 Arcade.lpl"])
    assert [i["label"] for i in arcade["items"]] == ["1981-07-09 Donkey Kong"]
    assert arcade["items"][0]["core_path"].endswith("/mamearcade_libretro_android.so")


def test_only_what_changed_is_written_and_only_ours_are_deleted(tmp_path):
    folder = tmp_path / "s9"
    folder.mkdir()
    (folder / "1983-07-15 Family Computer.lpl").write_text("named as before")
    assert ap.write_playlists(folder, {"19830715 Family Computer.lpl": b"a"}) == [
        "19830715 Family Computer.lpl", "1983-07-15 Family Computer.lpl"]
    (folder / "content_history.lpl").write_text("the device's own")
    assert ap.write_playlists(folder, {"19830715 Family Computer.lpl": b"a"}) == []
    assert ap.write_playlists(folder, {"19941203 PlayStation.lpl": b"b"}) == [
        "19941203 PlayStation.lpl", "19830715 Family Computer.lpl"]
    assert sorted(p.name for p in folder.iterdir()) == ["19941203 PlayStation.lpl", "content_history.lpl"]


def test_every_device_has_an_include_list_beside_this_repository():
    if not (ap.ANDROID_SETUP / "library").is_dir():
        pytest.skip(f"No {ap.ANDROID_SETUP} here")
    for name in ap.DEVICES:
        assert (ap.ANDROID_SETUP / "library" / f"{name}.stignore").is_file(), name


def test_a_phone_with_the_flippad_gets_blank_playlists_after_the_platforms(tmp_path):
    entries = ap.library_entries(_library(tmp_path), GAMES, SENT)
    lists = ap.playlists(ap.Device(blanks=3), entries, DEVICE_LIST.allows, _view)
    names = sorted(lists)
    assert names[:2] == ["19711101 Arcade.lpl", "19830715 Family Computer.lpl"]
    assert names[2:] == ["\u00a0.lpl", "\u00a0\u00a0.lpl", "\u00a0\u00a0\u00a0.lpl"]
    assert json.loads(lists["\u00a0.lpl"])["items"] == []
    folder = tmp_path / "s9"
    ap.write_playlists(folder, lists)
    assert sorted(ap.write_playlists(folder, {})) == sorted(lists)
    assert list(folder.iterdir()) == []  # Ours, deleted when no longer wanted


def test_a_long_playlist_ends_with_blank_games_on_a_phone_with_the_flippad(tmp_path):
    lib = _library(tmp_path)
    nes = lib / "19830715 Family Computer"
    for n in range(8):
        (nes / f"Game {n}.nes").write_bytes(b"")
    entries = ap.library_entries(lib, GAMES, SENT)
    lists = ap.playlists(ap.Device(blanks=5), entries, DEVICE_LIST.allows, _view)
    items = json.loads(lists["19830715 Family Computer.lpl"])["items"]
    assert len(items) == 11 + 5
    assert [i["label"] for i in items[-5:]] == ["\u00a0" * n for n in range(1, 6)]
    assert len(json.loads(lists["19711101 Arcade.lpl"])["items"]) == 1  # Short: no blanks
    plain = ap.playlists(ap.Device(), entries, DEVICE_LIST.allows, _view)  # No FlipPad
    assert len(json.loads(plain["19830715 Family Computer.lpl"])["items"]) == 11


# --- --watch ---

def test_a_change_in_a_watched_folder_wakes_it(tmp_path):
    from play.android_playlists import Folders
    folders = Folders()
    folders.watch([tmp_path])
    assert not folders.wait(0.05)
    (tmp_path / "Zelda II.nes").write_bytes(b"x")
    assert folders.wait(1)


def test_proton_drive_s_download_in_progress_does_not(tmp_path):
    from play.android_playlists import Folders
    folders = Folders()
    folders.watch([tmp_path])
    (tmp_path / ".proton-drive-tmp-1234").write_bytes(b"x")
    assert not folders.wait(0.2)
    (tmp_path / ".proton-drive-tmp-1234").rename(tmp_path / "Zelda II.nes")
    assert folders.wait(1)


def test_a_platform_folder_new_since_is_watched_too(tmp_path, monkeypatch):
    from play import android_playlists as module
    library = tmp_path / "content"
    library.mkdir()
    monkeypatch.setattr(module, "CLOUD_CONTENT", library)
    assert library in module.watched_folders()
    (library / "19860221 Famicom Disk System").mkdir()
    assert library / "19860221 Famicom Disk System" in module.watched_folders()
