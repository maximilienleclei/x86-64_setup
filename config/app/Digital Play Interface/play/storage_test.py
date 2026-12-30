import threading
import time
import zlib
from pathlib import Path

import pytest

from play import storage, scan
from play.storage import Location, JobError, Cancelled


def _loc(path: Path) -> Location:
    return Location(path.name, "", path, path)


def _game(root: Path, name="Game") -> Path:
    game = root / name
    (game / "bin").mkdir(parents=True)
    (game / "bin" / "game.exe").write_bytes(b"x" * 1000)
    (game / "data.pak").write_bytes(b"y" * 5000)
    (game / "link").symlink_to("data.pak")
    return game


def _progress():
    calls = []
    return calls, lambda fraction, text: calls.append((fraction, text))


def test_windows_folder(tmp_path):
    marked = tmp_path / "drive"
    marked.mkdir()
    (marked / f"consume#play#digital#content#{scan.WINDOWS}").touch()
    assert storage._windows_folder(marked) == marked

    other = tmp_path / "ps"
    other.mkdir()
    (other / "consume#play#digital#content#19941203 PlayStation").touch()
    assert storage._windows_folder(other) is None

    holder = tmp_path / "sd"
    holder.mkdir()
    (holder / "consume#play#digital#content").touch()
    assert storage._windows_folder(holder) == holder / scan.WINDOWS  # Made on first use
    (holder / scan.WINDOWS).mkdir()
    assert storage._windows_folder(holder) == holder / scan.WINDOWS

    named = tmp_path / f"play#digital#content#{scan.WINDOWS}"
    named.mkdir()
    assert storage._windows_folder(named) == named


def test_home_content_folder_makes_any_platform_folder(tmp_path):
    home = tmp_path / "consume#play#digital#content"
    home.mkdir()
    assert storage._platform_folder(home, scan.WINDOWS) == home / scan.WINDOWS
    ps3 = home / "20061111 PlayStation 3"
    assert storage._platform_folder(home, ps3.name) == ps3
    ps3.mkdir()
    (ps3 / "Demon's Souls").mkdir()
    assert scan.scan_root(home) == [(ps3.name, "Demon's Souls", str(ps3 / "Demon's Souls"))]


def test_hdd_games_folder_lists_consoles_not_android_or_quest(tmp_path):
    root = tmp_path / "play#digital#content"
    for platform, game in (("19851120 Windows", "Beat Saber"), ("20190521 Oculus Quest", "Beat Saber"),
                           ("20080923 Android", "Some App"), ("20061111 PlayStation 3", "Demon's Souls")):
        (root / platform / game).mkdir(parents=True)
    assert sorted(g[:2] for g in scan.scan_root(root)) == [
        ("19851120 Windows", "Beat Saber"), ("20061111 PlayStation 3", "Demon's Souls")]
    assert storage._platform_folder(root, "20000304 PlayStation 2") == root / "20000304 PlayStation 2"


def test_copy_and_move(tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    a.mkdir()
    src = _game(a)
    calls, progress = _progress()

    dest = storage.copy(src, _loc(b), progress, threading.Event())
    assert dest == b / "Game"
    assert any(isinstance(fraction, float) for fraction, _ in calls)  # rsync's progress understood (Cancel's %)
    assert storage.tree_stats(src) == storage.tree_stats(dest) == (6000 + len("data.pak"), 3)
    assert (dest / "link").is_symlink()
    assert src.exists()

    with pytest.raises(JobError, match="Already there"):
        storage.copy(src, _loc(b), progress, threading.Event())

    moved = storage.move(dest, _loc(c), progress, threading.Event())  # Same drive: rename
    assert moved == c / "Game" and not dest.exists()
    assert storage.tree_stats(moved) == storage.tree_stats(src)

    storage.delete(moved, progress)
    assert not moved.exists()


def test_companions_go_with_their_game(tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    a.mkdir()
    rom = a / "Pikmin 4.nsp"
    rom.write_bytes(b"x" * 10)
    (a / "Pikmin 4.update.nsp").write_bytes(b"u" * 5)
    (a / "zZzZz" / "Pikmin 4").mkdir(parents=True)
    (a / "zZzZz" / "Pikmin 4" / "dlc.nsp").write_bytes(b"d")
    (a / "Pikmin 5.nsp").write_bytes(b"y")  # Another game: not a companion
    assert storage.companions(rom) == [a / "Pikmin 4.update.nsp", a / "zZzZz" / "Pikmin 4"]
    _, progress = _progress()

    storage.copy(rom, _loc(b), progress, threading.Event())
    assert sorted(p.relative_to(b).as_posix() for p in b.rglob("*") if p.is_file()) == [
        "Pikmin 4.nsp", "Pikmin 4.update.nsp", "zZzZz/Pikmin 4/dlc.nsp"]

    storage.move(rom, _loc(c), progress, threading.Event())
    assert sorted(p.name for p in a.iterdir()) == ["Pikmin 5.nsp", "zZzZz"]
    assert not (a / "zZzZz" / "Pikmin 4").exists()
    assert (c / "Pikmin 4.update.nsp").exists() and (c / "zZzZz" / "Pikmin 4" / "dlc.nsp").exists()

    storage.delete_game(b / "Pikmin 4.nsp", progress)
    assert sorted(p.name for p in b.iterdir()) == ["zZzZz"] and not list((b / "zZzZz").iterdir())


def test_a_game_folder_takes_its_extras_folder(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    game = _game(a, "Elden Ring Nightreign")
    (a / "zZzZz" / "Elden Ring Nightreign" / "Artbook").mkdir(parents=True)
    _, progress = _progress()
    storage.move(game, _loc(b), progress, threading.Event())
    assert (b / "Elden Ring Nightreign" / "bin" / "game.exe").exists()
    assert (b / "zZzZz" / "Elden Ring Nightreign" / "Artbook").is_dir()


def test_scan_skips_extras_and_updates(tmp_path):
    switch = tmp_path / "20170303 Nintendo Switch"
    (switch / "zZzZz" / "Pikmin 4").mkdir(parents=True)
    for name in ("Pikmin 4.nsp", "Pikmin 4.update.nsp", "Lone.update.nsp"):  # "Lone" isn't there: a game
        (switch / name).write_bytes(b"x")
    assert sorted(g[1] for g in scan.scan_root(switch)) == ["Lone.update", "Pikmin 4"]


def test_a_romsets_disc_images_go_with_it(tmp_path):
    dc = tmp_path / "19981127 Sega Dreamcast"
    (dc / "cvs2").mkdir(parents=True)
    (dc / "cvs2" / "gdl-0007a.chd").write_bytes(b"c")
    for name in ("cvs2.zip", "naomi.zip"):
        (dc / name).write_bytes(b"z")
    (dc / "Jet Grind Radio").mkdir()  # A game folder with no romset beside it: a game
    assert sorted(g[1] for g in scan.scan_root(dc)) == ["Jet Grind Radio", "cvs2", "naomi"]
    assert storage.companions(dc / "cvs2.zip") == [dc / "cvs2"]
    _, progress = _progress()
    b = tmp_path / "b"
    storage.copy(dc / "cvs2.zip", _loc(b), progress, threading.Event())
    assert (b / "cvs2" / "gdl-0007a.chd").exists()


def test_a_missing_platform_folder_can_be_made_in_the_home_and_hdd_folders(tmp_path):
    for name in ("consume#play#digital#content", "play#digital#content"):
        root = tmp_path / name
        root.mkdir()
        folder = storage._platform_folder(root, "20061111 PlayStation 3")
        assert storage.Location("x", "", folder, root).usable


def test_cancelled_copy_leaves_nothing(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    src = _game(a)
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(Cancelled):
        storage.copy(src, _loc(b), lambda f, t: None, cancel)
    assert not (b / "Game").exists() and not storage.partial_path(b / "Game").exists()
    assert src.exists()


def test_copy_is_hidden_until_complete(tmp_path):
    """Written as .Game.partial (not listed by play.scan); a partial copy left by
    a crash is completed, without what doesn't belong."""
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    src = _game(a)
    partial = storage.partial_path(b / "Game")
    assert partial.name.startswith(".")
    partial.mkdir(parents=True)
    (partial / "stale.tmp").write_bytes(b"old")
    (partial / "data.pak").write_bytes(b"half")
    assert scan.scan_root(b) == []

    dest = storage.copy(src, _loc(b), lambda f, t: None, threading.Event())
    assert not partial.exists() and not (dest / "stale.tmp").exists()
    assert storage.tree_stats(src) == storage.tree_stats(dest)


def test_not_enough_space(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    src = _game(a)

    class Usage:
        free = 10
    monkeypatch.setattr(storage.shutil, "disk_usage", lambda p: Usage)
    with pytest.raises(JobError, match="Not enough space"):
        storage.copy(src, _loc(b), lambda f, t: None, threading.Event())


def test_steam_install_progress(tmp_path, monkeypatch):
    fake = tmp_path / "steamcmd"
    fake.write_text(
        "#!/bin/sh\n"
        "printf 'Logging in user ...\\n'\n"
        "printf ' Update state (0x61) downloading, progress: 50.00 (500000 / 1000000)\\n'\n"
        "printf \"Success! App '413150' fully installed.\\n\"\n"
    )
    fake.chmod(0o755)
    monkeypatch.setattr(storage, "steamcmd", lambda: str(fake))
    calls, progress = _progress()
    storage.steam_install(413150, tmp_path / "games" / "Stardew Valley", "user", progress, threading.Event())
    assert (0.5, "Downloading: 500.0 KB / 1.0 MB") in calls


def test_steam_install_needs_login(tmp_path, monkeypatch):
    fake = tmp_path / "steamcmd"
    fake.write_text("#!/bin/sh\nprintf 'Cached credentials not found.\\npassword: \\nERROR (Invalid Password)\\n'\n")
    fake.chmod(0o755)
    monkeypatch.setattr(storage, "steamcmd", lambda: str(fake))
    dest = tmp_path / "games" / "Terraria"
    with pytest.raises(storage.NotLoggedIn, match="isn't logged in"):
        storage.steam_install(105600, dest, "user", lambda f, t: None, threading.Event())
    assert not dest.exists() and not storage.partial_path(dest).exists()  # Nothing left


def test_steam_install_with_its_saved_login_refused_needs_login(tmp_path, monkeypatch):
    """As steamcmd says it when Steam revoked the saved login (the account logged in again elsewhere)."""
    fake = tmp_path / "steamcmd"
    fake.write_text("#!/bin/sh\nprintf 'Logging in using cached credentials.\\n"
                    "Logging in user '\\''user'\\'' [U:1:1] to Steam Public...\\033[0mERROR (Access Denied)\\n'\n")
    fake.chmod(0o755)
    monkeypatch.setattr(storage, "steamcmd", lambda: str(fake))
    with pytest.raises(storage.NotLoggedIn):  # (The login terminal opens, then the install goes on)
        storage.steam_install(105600, tmp_path / "games" / "Terraria", "user", lambda f, t: None, threading.Event())


def test_the_login_terminal_forgets_the_accounts_saved_login_first(tmp_path, monkeypatch):
    monkeypatch.setattr(storage.paths, "STEAMCMD_HOME", tmp_path)
    config = tmp_path / ".steam/config/config.vdf"
    config.parent.mkdir(parents=True)
    other = format(zlib.crc32(b"other"), "x") + "1"
    config.write_text('"InstallConfigStore"\n{\n\t"ConnectCache"\n\t{\n'
                      f'\t\t"ec0006bb1"\t\t"refused-token"\n\t\t"{other}"\t\t"its-token"\n\t}}\n}}\n')
    monkeypatch.setattr(storage, "wait_for_terminal", lambda *args: None)
    storage.steam_login("unknow2502", lambda f, t: None, threading.Event())  # (CRC32 of it: ec0006bb, then 1)
    text = config.read_text()
    assert "refused-token" not in text and "its-token" in text and text.count("{") == text.count("}")


def test_steam_install_failing_half_way_is_resumed(tmp_path, monkeypatch):
    fake = tmp_path / "steamcmd"
    fake.write_text(
        "#!/bin/sh\n"
        "touch \"$4/part\"\n"
        "printf ' Update state (0x61) downloading, progress: 50.00 (500000 / 1000000)\\n'\n"
        "[ -e \"$4/fail\" ] || { touch \"$4/fail\"; printf 'ERROR! Timeout downloading\\n'; exit 1; }\n"
        "printf \"Success! App '10' fully installed.\\n\"\n"
    )
    fake.chmod(0o755)
    monkeypatch.setattr(storage, "steamcmd", lambda: str(fake))
    dest = tmp_path / "games" / "Game"
    with pytest.raises(JobError, match="Download again to resume"):
        storage.steam_install(10, dest, "user", lambda f, t: None, threading.Event())
    assert not dest.exists() and (storage.partial_path(dest) / "part").exists()

    storage.steam_install(10, dest, "user", lambda f, t: None, threading.Event())
    assert (dest / "part").exists() and not storage.partial_path(dest).exists()


def test_relocate_configs(tmp_path, monkeypatch):
    from play import config
    from play.config import LaunchConfig, LaunchType
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "launch.json")
    monkeypatch.setattr(config, "_loaded", True)
    monkeypatch.setattr(config, "_raw", {})
    monkeypatch.setattr(config, "_configs", {
        "game": LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(tmp_path / "a/Game/bin/game.exe")),
        "other": LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(tmp_path / "a/Other/o.exe")),
    })
    assert storage.relocate_configs(tmp_path / "a/Game", tmp_path / "b/Game") == 1
    assert config._configs["game"].executable_path == str(tmp_path / "b/Game/bin/game.exe")
    assert config._configs["other"].executable_path == str(tmp_path / "a/Other/o.exe")


def test_format_size():
    assert storage.format_size(13_603_581_952) == "13.6 GB"
    assert storage.format_size(1_967_845_998_592) == "1.97 TB"
    assert storage.format_size(512) == "512 B"


def test_platform_folder_and_rom_files(tmp_path):
    ps = "19941203 PlayStation"
    holder = tmp_path / "sd"
    (holder / ps).mkdir(parents=True)
    (holder / "consume#play#digital#content").touch()
    assert storage._platform_folder(holder, ps) == holder / ps
    assert storage._platform_folder(holder, "19960623 Nintendo 64") == holder / "19960623 Nintendo 64"
    windows_drive = tmp_path / "drive"
    windows_drive.mkdir()
    (windows_drive / f"consume#play#digital#content#{scan.WINDOWS}").touch()
    assert storage._platform_folder(windows_drive, ps) is None
    assert storage.game_platform("SwanStation", [], [scan.WINDOWS, ps]) == ps
    assert storage.game_platform("SwanStation", [("19941203 PlayStation", "x")]) == ps
    assert storage.game_platform("Windows", []) == scan.WINDOWS
    assert storage.game_platform("Web Browser", [], [ps]) is None

    # A ROM file: copied, measured and deleted like a folder
    rom = holder / ps / "Game.chd"
    rom.write_bytes(b"z" * 3000)
    dest_dir = tmp_path / "hdd" / ps
    calls, progress = _progress()
    copy = storage.copy(rom, _loc(dest_dir), progress, threading.Event())
    assert copy == dest_dir / "Game.chd" and storage.tree_stats(copy) == (3000, 1)
    storage.delete(copy, progress)
    assert not copy.exists()


def test_every_drive_listed_for_an_emulated_platform(tmp_path, monkeypatch):
    ps = "19941203 PlayStation"
    holder = tmp_path / "sd"
    (holder / ps).mkdir(parents=True)
    (holder / "consume#play#digital#content").touch()
    windows_drive = tmp_path / "drive"
    windows_drive.mkdir()
    (windows_drive / f"consume#play#digital#content#{scan.WINDOWS}").touch()
    monkeypatch.setattr(scan, "ROOTS", [windows_drive, holder])
    locs = storage.locations(ps)
    assert [l.path for l in locs] == [windows_drive, holder / ps]
    assert [l.holds for l in locs] == [False, True]
    assert locs[0].available and not locs[0].usable and locs[1].usable
    assert storage.space(locs[0]) is not None  # Its space is still shown


def test_only_this_hosts_drives_listed(tmp_path, monkeypatch):
    mnt = tmp_path / "mnt"
    (mnt / "USB_HDD_2000GB").mkdir(parents=True)  # This host's, unplugged: its empty mount point
    monkeypatch.setattr(scan, "MNT", mnt)
    monkeypatch.setattr(scan, "ROOTS", [mnt / "SATA_HDD_8000GB" / "play#digital#content", mnt / "USB_HDD_2000GB"])
    monkeypatch.setattr(storage, "this_host", lambda: "legion")
    locs = storage.locations()
    assert [(l.name, l.host) for l in locs] == [("USB_HDD_2000GB", "legion")]
    assert locs[0].holds and not locs[0].available and storage.space(locs[0]) is None


def test_steam_login_waits_for_the_terminal(monkeypatch):
    monkeypatch.setattr(storage, "login_command", lambda account: ["true"])
    storage.steam_login("user", lambda f, t: None, threading.Event())  # Returns once it's closed


def test_steam_login_cancelled_closes_the_terminal(monkeypatch):
    monkeypatch.setattr(storage, "login_command", lambda account: ["sleep", "30"])
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(storage.Cancelled):
        storage.steam_login("user", lambda f, t: None, cancel)


def test_steamcmd_runs_with_its_kept_home(tmp_path, monkeypatch):
    """Its logins are kept in paths.STEAMCMD_HOME (in ~/app, across reboots), not ~/.steam."""
    import paths
    fake = tmp_path / "steamcmd"
    fake.write_text("#!/bin/sh\necho \"home $HOME\" > \"$4/home\"\nprintf \"Success! App '10' fully installed.\\n\"\n")
    fake.chmod(0o755)
    monkeypatch.setattr(storage, "steamcmd", lambda: str(fake))
    dest = tmp_path / "games" / "Game"
    storage.steam_install(10, dest, "user", lambda f, t: None, threading.Event())
    assert (dest / "home").read_text().strip() == f"home {paths.STEAMCMD_HOME}"
    assert f"HOME={paths.STEAMCMD_HOME}" in storage.login_command("user")[-1]


def test_steam_size_from_app_info():
    """Stardew Valley: its Windows depot only (not macOS / Linux ones, not the shared redistributables)."""
    info = (Path(__file__).parent / "testdata" / "steamcmd_app_info_413150.txt").read_text()
    assert storage.steam_app_size(info, 413150) == 691846347
    assert storage.steam_app_size(info, 1) is None


def test_steam_size_skips_other_languages_and_dlc():
    info = '''"5"
{
	"depots"
	{
		"6" { "config" { "oslist" "windows" } "manifests" { "public" { "size" "100" } } }
		"7" { "config" { "oslist" "windows" "language" "french" } "manifests" { "public" { "size" "50" } } }
		"8" { "dlcappid" "9" "manifests" { "public" { "size" "20" } } }
		"10" { "manifests" { "public" "123456" } "maxsize" "30" }
	}
}'''
    assert storage.steam_app_size(info, 5) == 130


def test_steam_size_leaves_out_copies_for_packages_the_account_hasn_t_and_steam_china_s():
    """Once Human's three copies of the game (two packages, and Steam China's); a family's game: none owned."""
    info = '''"5"
{
	"depots"
	{
		"6" { "config" { "realm" "steamglobal" } "manifests" { "public" { "size" "100" } } }
		"7" { "config" { "realm" "steamglobal" } "manifests" { "public" { "size" "100" } } }
		"8" { "config" { "realm" "steamchina" } "manifests" { "public" { "size" "100" } } }
		"9" { "manifests" { "public" { "size" "1" } } }
	}
}'''
    assert storage.steam_app_size(info, 5) == 201  # Ownership unknown: Steam China's left out only
    assert storage.steam_app_size(info, 5, {6, 8, 9}) == 101  # 7: a copy of 6 for another package
    assert storage.steam_app_size(info, 5, {6}) == 101  # 9 not owned, but no copy: kept (an old license)
    assert storage.steam_app_size(info, 5, {42}) == 201  # None of its depots owned: all of them


def test_owned_depots_from_licenses_and_the_packages_they_cut_short(monkeypatch):
    licenses = """Logging in user 'alice'...
License packageID 0:
 - State   : Active (flags 0x0) - Purchased : Thu Jan  1 00:00:00 1970 in "US", Complimentary
 - Apps\t: 5, 7, 8, ... (900 in total)
 - Depots   : 1, 2, 3, ... (900 in total)
License packageID 765319:
 - State   : Active (flags 0x200) - Purchased : Thu Mar 27 20:31:48 2025 in "CN", Complimentary
 - Apps\t: 2139460,  (1 in total)
 - Depots   : 2139461, 2139463,  (2 in total)
License packageID 9:
 - Depots   :  (0 in total)
"""
    assert storage.license_depots(licenses) == ({1, 2, 3, 2139461, 2139463}, [0])
    assert storage.license_depots("Login Failure") is None
    package = '''"0"
{
	"packageid"		"0"
	"depotids"
	{
		"0"		"4"
		"1"		"5"
	}
}'''
    runs = []
    monkeypatch.setattr(storage, "_steamcmd", lambda account, commands: runs.append(commands)
                        or (licenses if commands == ["+licenses_print"] else package))
    assert storage.fetch_owned_depots("alice") == {1, 2, 3, 4, 5, 2139461, 2139463}
    assert runs == [["+licenses_print"], ["+package_info_print", "0"]]
    monkeypatch.setattr(storage, "_steamcmd", lambda account, commands: None)
    assert storage.fetch_owned_depots("alice") is None


def test_steam_size_past_a_windows_folder_printed_unescaped():
    """Hades: steamcmd prints its launch options' "workingdir" "x64\\", which must not swallow its depots."""
    info = '''"5"
{
	"config" { "launch" { "0" { "workingdir"		"x64\\" } "1" { "description" "say \\"hi\\"" } } }
	"depots"
	{
		"6" { "manifests" { "public" { "size" "100" } } }
	}
}
"7"
{
	"depots" { "8" { "manifests" { "public" { "size" "3" } } } }
}'''
    assert storage.steam_app_size(info, 5) == 100 and storage.steam_app_size(info, 7) == 3


def test_size_cache_kept_across_restarts(tmp_path):
    cache = storage.SizeCache(tmp_path / "sizes.json")
    cache.set("a", 5)
    again = storage.SizeCache(tmp_path / "sizes.json")
    assert again.get("a") == 5 and again.known("a") and again.get("b") is None and not again.known("b")


def test_size_cache_keeps_a_size_for_good(tmp_path, monkeypatch):
    cache = storage.SizeCache(tmp_path / "sizes.json")
    cache.set("a", 5)
    monkeypatch.setattr(storage.time, "time", lambda: 10 ** 12)  # Years later
    assert storage.SizeCache(tmp_path / "sizes.json").known("a")


def test_steam_sizes_of_many_games_in_one_steamcmd(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "STEAM_SIZES", storage.SizeCache(tmp_path / "steam.json"))
    monkeypatch.setattr(storage, "steamcmd", lambda: "steamcmd")
    runs = []

    def run(args, **kwargs):
        runs.append(args)
        out = "\n".join(f'"{i}"\n{{\n "depots" {{ "1" {{ "manifests" {{ "public" {{ "size" "{i}0" }} }} }} }}\n}}'
                        for i in (11, 12))
        return storage.subprocess.CompletedProcess(args, 0, out, "")
    monkeypatch.setattr(storage.subprocess, "run", run)
    assert storage.fetch_steam_sizes([11, 12, 13]) == {11: 110, 12: 120}  # 13: no depot listed
    assert len(runs) == 1 and runs[0].count("+app_info_print") == 3
    assert storage.STEAM_SIZES.get("12") == 120 and not storage.STEAM_SIZES.known("13")


def test_fetch_proton_space_is_the_account_s(monkeypatch):
    """The client's answer, not the folder's own disk; without one, the last known value."""
    monkeypatch.setattr(storage, "_proton_space", None)
    assert storage.fetch_proton_space() is None  # (conftest: the client never answers)
    monkeypatch.setattr(storage.proton_drive, "space", lambda: (300, 1000))
    assert storage.fetch_proton_space() == storage.Space(1000, 700)
    monkeypatch.setattr(storage.proton_drive, "space", lambda: None)
    assert storage.fetch_proton_space() == storage.Space(1000, 700)


def test_steam_sizes_as_an_account_never_ask_for_its_password(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "STEAM_SIZES", storage.SizeCache(tmp_path / "steam.json"))
    monkeypatch.setattr(storage, "steamcmd", lambda: "steamcmd")
    runs = []
    monkeypatch.setattr(storage.subprocess, "run",
                        lambda args, **kwargs: runs.append(args) or storage.subprocess.CompletedProcess(args, 0, "", ""))
    assert storage.fetch_steam_sizes([11], "alice") == {}
    assert runs[0][1:5] == ["+@NoPromptForPassword", "1", "+login", "alice"]
    storage.fetch_steam_sizes([11])
    assert runs[1][1:3] == ["+login", "anonymous"]


def test_rsync_progress_lines_are_read_with_or_without_a_unit():
    """rsync 3.5 writes the bytes with a B after them."""
    for line in ("30,000,000 100%  882.00MB/s    0:00:00 (xfr#1, to-chk=0/2)",
                 "30,000,000B 100%    882MB/s    0:00:00 (xfr#1, to-chk=0/2)"):
        m = storage._RSYNC_PROGRESS.match(line)
        assert m and m.group(1) == "30,000,000" and m.group(2) == "100"


def test_a_drive_left_under_keep_free_says_what_it_would_have_left():
    tb = storage.Space(10**12, 10**11)  # 100 GB free of 1 TB
    assert storage.left_too_little(tb, 10**10) is None  # 90 GB left: over 5%
    assert storage.left_too_little(tb, 6 * 10**10) == 4 * 10**10
    assert storage.left_too_little(tb, 2 * 10**11) == 0  # (Doesn't fit at all: the copy says so itself)
    assert storage.left_too_little(storage.Space(10**12, 4 * 10**10), None) == 4 * 10**10  # Its size unknown


def test_an_update_downloads_what_changed_in_place_without_validating(tmp_path, monkeypatch):
    fake = tmp_path / "steamcmd"
    args = tmp_path / "args"
    fake.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {args}\nprintf \"Success! App '570' fully installed.\\n\"\n")
    fake.chmod(0o755)
    monkeypatch.setattr(storage, "steamcmd", lambda: str(fake))
    hooked = []
    monkeypatch.setattr(storage.hooks, "run", lambda *a: hooked.append(a))
    game = tmp_path / "games" / "Dota 2"
    (game / "game").mkdir(parents=True)
    storage.steam_install(570, game, "user", lambda f, t: None, threading.Event(), update=True)
    said = args.read_text().splitlines()
    assert said[said.index("+force_install_dir") + 1] == str(game)  # In place, not a partial copy
    assert "validate" not in said and not hooked  # Only what changed; no install hook
    storage.steam_install(570, game, "user", lambda f, t: None, threading.Event())
    assert "validate" in args.read_text().splitlines()  # An install still validates


APP_INFO = '''AppID : 570, change number : 1/0, last change : 2026-12-01
"570"
{
	"common"
	{
		"name"		"Dota 2"
	}
	"depots"
	{
		"branches"
		{
			"public"
			{
				"buildid"		"25600001"
				"timeupdated"		"1797000000"
			}
			"beta"
			{
				"buildid"		"25700000"
			}
		}
	}
}
'''


def test_steams_current_version_is_its_public_branchs_build():
    assert storage.steam_app_build(APP_INFO, 570) == 25600001
    assert storage.steam_app_build(APP_INFO, 730) is None


def test_the_installed_version_is_steamcmds_manifests(tmp_path):
    game = tmp_path / "Dota 2"
    (game / "steamapps").mkdir(parents=True)
    (game / "steamapps/appmanifest_228980.acf").write_text('"AppState"\n{\n\t"appid"\t\t"228980"\n\t"buildid"\t\t"1"\n}\n')
    (game / "steamapps/appmanifest_570.acf").write_text('"AppState"\n{\n\t"appid"\t\t"570"\n\t"buildid"\t\t"25539253"\n}\n')
    assert storage.installed_build(game, 570) == 25539253  # The game's own, not the redistributables'
    assert storage.installed_build(game, 730) is None


def test_versions_are_asked_as_the_account_then_anonymously(monkeypatch, tmp_path):
    monkeypatch.setattr(storage, "STEAM_BUILDS", storage.SizeCache(tmp_path / "builds.json"))
    asked = []

    def app_info(app_ids, account):
        asked.append((list(app_ids), account))
        return APP_INFO if account is None else ""  # The account answers nothing (no login kept)
    monkeypatch.setattr(storage, "_app_info", app_info)
    assert storage.fetch_steam_builds([570], "user") == {570: 25600001}
    assert asked == [([570], "user"), ([570], None)]
    assert storage.STEAM_BUILDS.get("570") == 25600001 and storage.STEAM_BUILDS.age("570") < 5


def _ticks(path: Path) -> int:
    return len(path.read_text().splitlines()) if path.exists() else 0


def _run_in_thread(cmd, cancel, **kwargs):
    result = {}

    def run():
        try:
            result["code"] = storage._run(cmd, lambda line: None, cancel, **kwargs)
        except Cancelled:
            result["cancelled"] = True
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread, result


def _wait(condition, timeout=5.0):
    end = time.monotonic() + timeout
    while not condition() and time.monotonic() < end:
        time.sleep(0.02)
    return condition()


def test_a_paused_job_s_process_is_stopped_until_resumed(tmp_path):
    ticks = tmp_path / "ticks"
    cancel = storage.Control()
    script = f"for i in $(seq 40); do echo $i >> {ticks}; sleep 0.02; done"
    thread, result = _run_in_thread(["sh", "-c", script], cancel)
    assert _wait(lambda: _ticks(ticks) >= 2)
    cancel.pause()
    time.sleep(0.1)
    stopped_at = _ticks(ticks)
    time.sleep(0.3)
    assert _ticks(ticks) == stopped_at < 40  # Nothing while paused
    cancel.resume()
    thread.join(5)
    assert result == {"code": 0} and _ticks(ticks) == 40  # Went on from where it was, once


def test_a_process_started_while_paused_waits_too(tmp_path):
    ticks = tmp_path / "ticks"
    cancel = storage.Control()
    cancel.pause()
    thread, result = _run_in_thread(["sh", "-c", f"echo 1 >> {ticks}"], cancel)
    time.sleep(0.3)
    assert not result
    cancel.resume()
    thread.join(5)
    assert result == {"code": 0} and _ticks(ticks) == 1


def test_a_restartable_process_is_ended_while_paused_then_started_again(tmp_path):
    starts = tmp_path / "starts"
    cancel = storage.Control()
    thread, result = _run_in_thread(["sh", "-c", f"echo s >> {starts}; sleep 0.5"], cancel, restart=True)
    assert _wait(lambda: _ticks(starts) == 1)
    cancel.pause()
    time.sleep(0.8)
    assert _ticks(starts) == 1 and not result  # Ended, not started again yet
    cancel.resume()
    thread.join(5)
    assert result == {"code": 0} and _ticks(starts) == 2


def test_a_paused_job_can_be_cancelled(tmp_path):
    for restart in (False, True):
        cancel = storage.Control()
        thread, result = _run_in_thread(["sleep", "30"], cancel, restart=restart)
        time.sleep(0.2)
        cancel.pause()
        time.sleep(0.3)
        cancel.set()
        thread.join(7)
        assert not thread.is_alive() and result == {"cancelled": True}


def test_the_login_terminal_waits_for_the_game_to_end(monkeypatch):
    cancel = storage.Control()
    cancel.pause()
    opened = []
    monkeypatch.setattr(storage.subprocess, "Popen", lambda *a, **k: opened.append(a))
    cancel.set()
    with pytest.raises(Cancelled):
        storage.wait_for_terminal(["konsole"], "Log in...", lambda f, t: None, cancel)
    assert not opened


def test_a_failed_rsync_says_why(tmp_path, caplog):
    """What rsync said is in the error and the log, not only its exit code."""
    with pytest.raises(JobError) as error:
        storage.rsync(["-a", "--info=progress2", f"{tmp_path / 'missing'}/", f"{tmp_path / 'there'}/"], 0,
                      lambda fraction, text: None, threading.Event())
    assert "exit code 23" in str(error.value) and "No such file or directory" in str(error.value)
    assert any("No such file or directory" in r.message for r in caplog.records)
