from play import launchers
from play.config import LaunchType

ANKAMA = launchers.LAUNCHERS["Ankama Launcher"]


def test_a_game_comes_with_the_launcher_its_source_names():
    assert launchers.of("Ankama Launcher ") is ANKAMA
    assert launchers.of("Proton Drive") is None and launchers.of("") is None


def test_play_opens_the_launchers_app():
    config = launchers.config(ANKAMA)
    assert config.launch_type == LaunchType.CUSTOM and config.custom_command == "x86-64-setup-ankama-launcher"
    assert config.get_command(online=True) == "x86-64-setup-ankama-launcher"


def test_download_makes_the_games_folder_and_opens_the_launcher(tmp_path, monkeypatch):
    started = []
    monkeypatch.setattr(launchers, "start", started.append)
    dest = tmp_path / "USB_SSD_1000GB" / "Dofus 3.0"
    assert launchers.install(ANKAMA, dest, lambda *_: None, None) == dest
    assert dest.is_dir() and started == [ANKAMA]
