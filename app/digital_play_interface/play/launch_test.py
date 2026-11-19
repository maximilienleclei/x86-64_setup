"""A game's start command: online or not as the game is set, after the before_launch hook."""

from play import launch
from play.config import LaunchConfig, LaunchType


def _setup(monkeypatch, tmp_path, config, online, installs=()):
    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    (hooks_dir / "before_launch").write_text("#!/bin/sh\n")
    (hooks_dir / "before_launch").chmod(0o755)
    monkeypatch.setattr("play.hooks.HOOKS_DIR", hooks_dir)
    monkeypatch.setattr(launch, "get_config", lambda title: config)
    monkeypatch.setattr(launch, "is_online", lambda title: online)
    monkeypatch.setattr(launch, "get_install_locations", lambda title: [("19851120 Windows", p) for p in installs])
    seen = {}
    monkeypatch.setattr(LaunchConfig, "get_command",
                        lambda self, folder=None, online=False: seen.update(folder=folder, online=online) or "GAME")
    return hooks_dir / "before_launch", seen


def test_hook_gets_the_mode_steam_id_and_game_folder(monkeypatch, tmp_path):
    game = tmp_path / "drive/Game"
    config = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=42, executable_path=str(game / "bin/g.exe"))
    hook, seen = _setup(monkeypatch, tmp_path, config, online=False, installs=[str(game)])
    assert launch.game_command("g") == f"{hook} offline 42 {game}; GAME"
    assert seen == {"folder": str(game), "online": False}


def test_steam_client_games_tell_the_hook_their_install_folders(monkeypatch, tmp_path):
    config = LaunchConfig(LaunchType.STEAM, steam_app_id=7)
    hook, seen = _setup(monkeypatch, tmp_path, config, online=True, installs=["/d/A", "/e/A"])
    assert launch.game_command("a") == f"{hook} online 7 /d/A /e/A; GAME"
    assert seen["online"] is True


def test_custom_commands_get_no_hook(monkeypatch, tmp_path):
    config = LaunchConfig(LaunchType.CUSTOM, custom_command="x")
    _setup(monkeypatch, tmp_path, config, online=False)
    assert launch.game_command("c") == "GAME"
