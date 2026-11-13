"""Launch configs: the shell commands they make, and how they're stored."""

import json
import subprocess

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
    command = LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(exe), offline=False).get_command()
    result = subprocess.run(["/bin/sh", "-c", command], capture_output=True, text=True)
    assert result.stdout.strip() == f"ran in {exe.parent}"


def test_proton_command(tmp_path, monkeypatch):
    """Proton is run with waitforexitandrun, the Steam ids and the prefix (AGENTS.md)."""
    proton = _script(tmp_path / "Proton 1", "proton")
    proton.write_text('#!/bin/sh\necho "$1|$2|$SteamAppId|$SteamGameId|$UMU_ID|$STEAM_COMPAT_DATA_PATH"\n')
    monkeypatch.setattr(LaunchConfig, "_find_proton_path", lambda self: str(proton))
    monkeypatch.setattr(LaunchConfig, "_find_steam_path", staticmethod(lambda: None))
    exe = _script(tmp_path / AWKWARD, "game.exe")
    prefix = str(tmp_path / AWKWARD / "prefix")
    cfg = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=42, executable_path=str(exe), proton_prefix=prefix,
                       proton_version="Proton 1", offline=False, skip_steam_wrapper=True)
    command = cfg.get_command()
    assert command.endswith("wineserver -k")
    result = subprocess.run(["/bin/sh", "-c", command.rsplit(";", 1)[0]], capture_output=True, text=True)
    assert result.stdout.strip() == f"waitforexitandrun|./game.exe|42|42|umu-42|{prefix}"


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
    config.set_config("game", LaunchConfig(LaunchType.STEAM, steam_app_id=7))
    assert json.loads(file.read_text()) == {"skeleton": {}, "game": {"launch_type": "steam", "steam_app_id": 7}}
    assert [p.name for p in tmp_path.iterdir()] == ["launch.json"]  # No temp file left
