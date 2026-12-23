import re
from pathlib import Path

from play import launchers
from play.config import LaunchType

ANKAMA = launchers.LAUNCHERS["Ankama Launcher"]


def test_a_game_comes_with_the_launcher_its_source_names():
    assert launchers.of("Ankama Launcher ") is ANKAMA
    assert launchers.of("Battle.net").name == launchers.of("Battle.net ($)").name == "Battle.net"
    assert launchers.of("Proton Drive") is None and launchers.of("") is None


def test_play_opens_the_launchers_app():
    config = launchers.config(ANKAMA)
    assert config.launch_type == LaunchType.CUSTOM and config.custom_command == "x86-64-setup-ankama-launcher"
    assert config.get_command(online=True) == "x86-64-setup-ankama-launcher"


def test_download_makes_the_games_folder_and_opens_the_launcher(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(launchers, "start", started.append)
    dest = tmp_path / "USB_SSD_900GB" / "Dofus 3.0"
    assert launchers.install(ANKAMA, dest, lambda *_: None, None) == dest
    assert dest.is_dir() and started == [ANKAMA]


def test_each_games_drive_is_the_one_the_launchers_app_gives_it():
    for name, script_path, array, attribute in (
            ("Ankama Launcher", "Ankama Launcher/Ankama Launcher.sh", "games", "drives"),
            ("Battle.net", "Battle.net/Battle.net.sh", "drives", "drive_letters")):
        script = (Path(__file__).parents[2] / script_path).read_text()
        names = re.findall(r'"([^"]+)"', re.search(rf"^{array}=\((.*)\)$", script, re.M).group(1))
        letters = re.search(r"^letters=\((.*)\)$", script, re.M).group(1).split()
        assert {n: f"{letter.upper()}:" for n, letter in zip(names, letters, strict=True)} == \
            getattr(launchers.LAUNCHERS[name], attribute), name


def test_the_folder_to_install_into_is_the_one_the_launcher_sees():
    battle_net = launchers.of("Battle.net")
    assert launchers.install_folder(ANKAMA, "Dofus Retro", Path("/home/max/mnt/A/Dofus Retro")) == "E:\\"
    epic = launchers.LAUNCHERS["Epic Games Launcher"]
    assert launchers.install_folder(epic, "Control", Path("/home/max/mnt/A/Control")) == "/home/max/mnt/A/Control"
    assert launchers.of("Epic Games Launcher") is epic
    assert launchers.install_folder(battle_net, "Diablo IV", Path("/home/max/mnt/A/Diablo IV")) == \
        "Z:\\home\\max\\mnt\\A\\Diablo IV"
    # Battle.net is given the drive, and adds the game's name
    assert launchers.install_folder(battle_net, "StarCraft II", Path("/home/max/mnt/USB_SSD_900GB/StarCraft II")) == "D:\\"


def test_their_games_go_on_the_usb_ssd_only():
    for source in ("Ankama Launcher", "Battle.net", "Battle.net ($)", "Epic Games Launcher", "Sober"):
        assert launchers.may_hold(source, "USB_SSD_900GB")
        assert not launchers.may_hold(source, "NVMe_SSD_1000GB") and not launchers.may_hold(source, None)
    assert launchers.may_hold("Proton Drive", None) and launchers.may_hold("Steam (10, someone)", "NVMe_SSD_1000GB")


def test_the_launchers_scripts_show_them_that_drive_alone():
    for name in launchers.LAUNCHERS:
        script = (Path(__file__).parents[2] / name / f"{name}.sh").read_text()
        if "launcher_folders.sh" in script:  # Its games' folders: the library it loads makes them
            script += (Path(__file__).parents[2] / "lib" / "launcher_folders.sh").read_text()
        code = "\n".join(line for line in script.splitlines() if not line.lstrip().startswith("#"))
        assert set(re.findall(r"/home/max/mnt/([^/\"\s]+)", code)) <= {launchers.DRIVE, "${drives[$i]}"}, name
        assert launchers.DRIVE in code, name
