"""Launch configs: the shell commands they make, and how they're stored."""

import shlex
import json
import shutil
import subprocess

import pytest

from play import config
from play.config import LaunchConfig, LaunchType

AWKWARD = """It's a "game" $HOME `x`"""  # Everything a shell would trip over


def _script(folder, name="run game.sh"):
    folder.mkdir(parents=True)
    exe = folder / name
    exe.write_text('#!/bin/sh\necho "ran in $PWD"\n')
    exe.chmod(0o755)
    return exe


def test_executable_command_survives_any_path(tmp_path):
    exe = _script(tmp_path / AWKWARD)
    command = LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(exe)).get_command(online=True)
    result = subprocess.run(["/bin/sh", "-c", command], capture_output=True, text=True)
    assert result.stdout.strip() == f"ran in {exe.parent}"


def _proton_game(tmp_path, monkeypatch, **kwargs):
    """A Proton config whose umu wrappers just print what they were given."""
    bin_dir = tmp_path / "bin"
    for name in (config.UMU_OFFLINE, config.UMU_ONLINE):
        _script(bin_dir / name, name).write_text(
            f'#!/bin/sh\necho "{name}|$1|$2|$PWD|$PROTONPATH|$WINEPREFIX|$GAMEID"\n')
    monkeypatch.setattr(shutil, "which", lambda name: str(bin_dir / name / name))
    proton = _script(tmp_path / "Proton 1", "proton")
    monkeypatch.setattr(LaunchConfig, "_find_proton_path", lambda self: str(proton))
    exe = _script(tmp_path / AWKWARD / "bin", "game.exe")
    prefix = str(tmp_path / "prefix" / AWKWARD)
    cfg = LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(exe), proton_prefix=prefix,
                       proton_version="Proton 1", **kwargs)
    return cfg, exe, proton, prefix


def _run(command):
    return subprocess.run(["/bin/sh", "-c", command], capture_output=True, text=True).stdout.strip()


def test_proton_runs_through_umu_offline(tmp_path, monkeypatch):
    """umu gets the Proton build's folder, the prefix and the Steam id; the
    sandbox gets the game's folder, and runs the exe from its own folder."""
    cfg, exe, proton, prefix = _proton_game(tmp_path, monkeypatch, steam_app_id=42)
    folder = str(tmp_path / AWKWARD)
    assert _run(cfg.get_command(folder)) == (
        f"{config.UMU_OFFLINE}|{folder}|./game.exe|{exe.parent}|{proton.parent}|{prefix}|umu-42")


def test_proton_online_and_without_steam_id(tmp_path, monkeypatch):
    cfg, exe, proton, prefix = _proton_game(tmp_path, monkeypatch)
    assert _run(cfg.get_command(online=True)) == (
        f"{config.UMU_ONLINE}|{exe.parent}|./game.exe|{exe.parent}|{proton.parent}|{prefix}|umu-0")


def test_proton_without_umu_says_so(tmp_path, monkeypatch):
    cfg, *_ = _proton_game(tmp_path, monkeypatch)
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(ValueError, match="umu-launcher"):
        cfg.get_command()


def test_game_folder_of(tmp_path):
    exe = tmp_path / "drive/20250101 Windows/Game/bin/x64/game.exe"
    assert config.game_folder_of(exe, [str(tmp_path / "other"), str(tmp_path / "drive/20250101 Windows/Game")]) \
        == str(tmp_path / "drive/20250101 Windows/Game")
    steam = tmp_path / "lib/steamapps/common/Game/bin/game.exe"
    assert config.game_folder_of(steam) == str(tmp_path / "lib/steamapps/common/Game")
    assert config.game_folder_of(exe) == str(exe.parent)


def test_offline_wraps_the_whole_command():
    command = LaunchConfig(LaunchType.CUSTOM, custom_command="echo 'a b'; echo c").get_command()
    assert command.startswith("unshare --user --net /bin/sh -c ")
    inner = subprocess.run(["/bin/sh", "-c", "printf %s " + command.split(" -c ", 1)[1]],
                           capture_output=True, text=True).stdout
    assert inner == "echo 'a b'; echo c"


def test_saved_whole_and_reloaded(tmp_path, monkeypatch):
    file = tmp_path / "launch.json"
    file.write_text(json.dumps({"skeleton": {}}))
    monkeypatch.setattr(config, "CONFIG_FILE", file)
    monkeypatch.setattr(config, "_loaded", False)
    monkeypatch.setattr(config, "_configs", {})
    monkeypatch.setattr(config, "_raw", {})
    config.set_config("game", LaunchConfig(LaunchType.CUSTOM, custom_command="x"))
    assert json.loads(file.read_text()) == {"skeleton": {}, "game": {"launch_type": "custom", "custom_command": "x"}}
    assert [p.name for p in tmp_path.iterdir()] == ["launch.json"]  # No temp file left


def test_usable_configs(tmp_path):
    exe = _script(tmp_path / "game", "game.exe")
    assert not config.is_usable(None)
    assert config.is_usable(LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(exe)))
    assert not config.is_usable(LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(tmp_path / "gone.exe")))
    assert config.is_usable(LaunchConfig(LaunchType.CUSTOM, custom_command="true"))


def test_guessed_config(tmp_path, monkeypatch):
    exe = _script(tmp_path / "12 orbits", "12 orbits.exe")
    monkeypatch.setattr(config.proton, "newest", lambda: "GE-Proton11-12")
    monkeypatch.setattr(config, "PROTON_PREFIXES", tmp_path / "prefix")
    made = config.guessed_config("12 orbits", ["12 orbits"], 529950, [str(exe.parent)], {"steam": {}, "name": {}})
    assert made == LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=529950, executable_path=str(exe),
                                proton_prefix=str(tmp_path / "prefix" / "12 orbits"), proton_version="GE-Proton11-12")
    assert config.guessed_config("x", ["x"], None, [str(tmp_path / "empty")], {"steam": {}, "name": {}}) is None
    monkeypatch.setattr(config.proton, "newest", lambda: None)
    assert config.guessed_config("12 orbits", ["12 orbits"], None, [str(exe.parent)], {"steam": {}, "name": {}}) is None


def test_online_through_steam_starts_steam_and_proton_as_steam_would(tmp_path, monkeypatch):
    cfg, exe, proton, prefix = _proton_game(tmp_path, monkeypatch, steam_app_id=42)
    folder = str(tmp_path / AWKWARD)
    command = cfg.get_command(folder, online=True, steam=True)
    session = shlex.quote(str(config.STEAM_SESSION))
    assert f"{session} start " in command and f"{session} stop " in command
    assert f"STEAM_COMPAT_CLIENT_INSTALL_PATH={config.STEAM_IN_SANDBOX}" in command
    assert "SteamAppId=42 SteamGameId=42" in command
    assert f"STEAM_COMPAT_SHADER_PATH={prefix}/shadercache" in command or "shadercache" in command  # Not Steam's (read-only)
    assert f"{config.PROTON_STEAM}" in command and "waitforexitandrun ./game.exe" in command
    assert command.index(" start ") < command.index("waitforexitandrun") < command.index(" stop ")
    assert cfg.get_command(folder, online=False, steam=True) == cfg.get_command(folder)  # Offline: never Steam


def test_offline_with_a_steam_home_starts_proton_as_steam_would_without_steam(tmp_path, monkeypatch):
    cfg, exe, proton, prefix = _proton_game(tmp_path, monkeypatch, steam_app_id=42)
    folder = str(tmp_path / AWKWARD)
    plain = cfg.get_command(folder)
    cfg.steam_home = str(tmp_path / "steam home")
    command = cfg.get_command(folder)
    assert config.PROTON_STEAM_HOME in command and "waitforexitandrun ./game.exe" in command
    assert f"X86_64_SETUP_STEAM_HOME={shlex.quote(cfg.steam_home)}" in command
    assert f"STEAM_COMPAT_CLIENT_INSTALL_PATH={config.STEAM_IN_SANDBOX}" in command and "SteamAppId=42" in command
    assert str(config.STEAM_SESSION) not in command  # No Steam started
    assert cfg.get_command(folder, online=True) != command  # Online: as before (umu, or through Steam)
    assert plain != command
    saved = LaunchConfig.from_dict(cfg.to_dict())
    assert saved.steam_home == cfg.steam_home


def test_a_steam_home_for_the_app_id_is_found_at_each_start(tmp_path, monkeypatch):
    cfg, exe, proton, prefix = _proton_game(tmp_path, monkeypatch, steam_app_id=42)
    monkeypatch.setattr(config, "STEAM_HOMES", tmp_path / "homes")
    folder = str(tmp_path / AWKWARD)
    assert config.PROTON_STEAM_HOME not in cfg.get_command(folder)  # None yet
    client = tmp_path / "homes/42/.steam/sdk64/steamclient.so"
    client.parent.mkdir(parents=True)
    client.write_bytes(b"")
    command = cfg.get_command(folder)
    assert config.PROTON_STEAM_HOME in command and f"X86_64_SETUP_STEAM_HOME={tmp_path}/homes/42" in command
    assert config.PROTON_STEAM_HOME not in cfg.get_command(folder, online=True)


def test_old_steam_client_configs_are_emptied(tmp_path, monkeypatch):
    """Configs that started a game through the Steam client: gone, so Play makes a new one."""
    file = tmp_path / "launch.json"
    file.write_text(json.dumps({"old": {"launch_type": "steam", "steam_app_id": 7, "skip_steam_wrapper": True},
                                "kept": {"launch_type": "custom", "custom_command": "x"}}))
    monkeypatch.setattr(config, "CONFIG_FILE", file)
    monkeypatch.setattr(config, "_loaded", False)
    monkeypatch.setattr(config, "_configs", {})
    monkeypatch.setattr(config, "_raw", {})
    assert config.get_config("old") is None and config.get_config("kept").custom_command == "x"
    config.set_config("other", LaunchConfig(LaunchType.CUSTOM, custom_command="y"))
    assert json.loads(file.read_text())["old"] == {}


def test_the_copy_played_is_the_first_in_play_order_whatever_the_scan_order(monkeypatch):
    from paths import CLOUD_CONTENT, MNT
    monkeypatch.setattr(config, "_scanned", {})
    home, nvme = str(CLOUD_CONTENT / "19851120 Windows/G"), str(MNT / "NVMe_SSD_1000GB/G")
    hdd, usb = str(MNT / "SATA_HDD_8000GB/play#digital#content/19851120 Windows/G"), str(MNT / "USB_HDD_2000GB/G")
    config.set_scanned({"g": [("W", p) for p in (usb, hdd, nvme, home)]})
    assert [p for _, p in config.get_install_locations("g")] == [home, nvme, hdd, usb]


def test_config_to_play_starts_the_same_exe_in_the_first_copy_that_has_it(tmp_path):
    fast, slow, other = (tmp_path / d / "G" for d in ("fast", "slow", "other"))
    for folder in (fast, slow, other):
        (folder / "bin").mkdir(parents=True)
    (slow / "bin/g.exe").write_text("")
    saved = config.LaunchConfig(config.LaunchType.EXECUTABLE, executable_path=str(slow / "bin/g.exe"),
                                proton_version="P", steam_app_id=3)
    folders = [str(fast), str(slow)]
    assert config.config_to_play(saved, folders) == saved  # The fast one hasn't the exe (incomplete)
    (fast / "bin/g.exe").write_text("")
    played = config.config_to_play(saved, folders)
    assert played.executable_path == str(fast / "bin/g.exe") and (played.proton_version, played.steam_app_id) == ("P", 3)
    assert saved.executable_path == str(slow / "bin/g.exe")  # The saved one isn't touched
    # Saved by another machine, on a drive that isn't here: the same game folder here
    elsewhere = config.LaunchConfig(config.LaunchType.EXECUTABLE, executable_path="/nowhere/G/bin/g.exe")
    assert config.config_to_play(elsewhere, folders).executable_path == str(fast / "bin/g.exe")
    # Picked by hand, in none of the copies: kept
    (other / "bin/g.exe").write_text("")
    by_hand = config.LaunchConfig(config.LaunchType.EXECUTABLE, executable_path=str(other / "bin/g.exe"))
    assert config.config_to_play(by_hand, folders) == by_hand


def test_a_game_not_proven_yet_is_logged(tmp_path, monkeypatch):
    from dataclasses import replace
    config, *_ = _proton_game(tmp_path, monkeypatch)
    assert "WINEDEBUG" not in config.get_command()
    command = replace(config, logged=True).get_command()
    assert "; WINEDEBUG=-all,err+all,+loaddll DXVK_LOG_LEVEL=warn" in command and "logged" not in config.to_dict()


def test_the_newer_upscaler_is_told_to_proton_for_that_start_only(tmp_path, monkeypatch):
    from dataclasses import replace
    config, *_ = _proton_game(tmp_path, monkeypatch)
    assert "UPGRADE" not in config.get_command()
    command = replace(config, upscaler="dlss").get_command()
    assert "PROTON_DLSS_UPGRADE=1" in command and "upscaler" not in replace(config, upscaler="dlss").to_dict()
