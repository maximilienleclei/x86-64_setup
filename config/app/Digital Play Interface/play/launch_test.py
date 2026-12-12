"""A game's start command: online or not, after the before_launch hook."""

from pathlib import Path

from play import launch
from play.config import LaunchConfig, LaunchType


def _setup(monkeypatch, tmp_path, config, installs=()):
    hooks_dir = tmp_path / "hooks"
    hooks_dir.mkdir()
    (hooks_dir / "before_launch").write_text("#!/bin/sh\n")
    (hooks_dir / "before_launch").chmod(0o755)
    monkeypatch.setattr("play.hooks.HOOKS_DIR", hooks_dir)
    monkeypatch.setattr(launch, "get_config", lambda title: config)
    monkeypatch.setattr(launch, "get_install_locations", lambda title: [("19851120 Windows", p) for p in installs])
    seen = {}
    monkeypatch.setattr(LaunchConfig, "get_command",
                        lambda self, folder=None, online=False, steam=False: seen.update(folder=folder, online=online) or "GAME")
    return hooks_dir / "before_launch", seen


def test_hook_gets_the_mode_steam_id_and_game_folder(monkeypatch, tmp_path):
    game = tmp_path / "drive/Game"
    config = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=42, executable_path=str(game / "bin/g.exe"))
    hook, seen = _setup(monkeypatch, tmp_path, config, installs=[str(game)])
    assert launch.game_command("g") == f"{hook} offline 42 {game}; GAME"
    assert seen == {"folder": str(game), "online": False}


def test_without_an_exe_the_hook_gets_the_install_folders(monkeypatch, tmp_path):
    config = LaunchConfig(LaunchType.EXECUTABLE, steam_app_id=7)
    hook, seen = _setup(monkeypatch, tmp_path, config, installs=["/d/A", "/e/A"])
    assert launch.game_command("a", online=True) == f"{hook} online 7 /d/A /e/A; GAME"
    assert seen["online"] is True


def test_custom_commands_get_no_hook(monkeypatch, tmp_path):
    config = LaunchConfig(LaunchType.CUSTOM, custom_command="x")
    _setup(monkeypatch, tmp_path, config)
    assert launch.game_command("c") == "GAME"


def test_everything_the_game_prints_goes_to_its_log(tmp_path):
    log = tmp_path / "games/g.log"
    process = launch.start("echo out; echo err >&2", log)
    process.wait()
    text = log.read_text()
    assert "$ echo out; echo err >&2" in text.splitlines()[0]
    assert text.splitlines()[-2:] == ["out", "err"]
    process = launch.start("echo again", log)  # Each run replaces the last
    process.wait()
    assert "out" not in log.read_text() and log.read_text().endswith("again\n")


def test_a_game_runs_with_the_desktops_idle_held_off(monkeypatch, tmp_path):
    inhibit = tmp_path / "fake-inhibit"
    seen = tmp_path / "seen"
    inhibit.write_text(f'#!/bin/sh\necho "$@" > {seen}\nshift 2\nexec "$@"\n')
    inhibit.chmod(0o755)
    monkeypatch.setattr(launch, "INHIBIT", (str(inhibit), "--power", "--"))
    process = launch.start("echo played > " + str(tmp_path / "out"))
    process.wait()
    assert seen.read_text().startswith("--power -- /bin/sh -c echo played")
    assert (tmp_path / "out").read_text() == "played\n"


def test_a_game_holds_off_dimming_as_well_as_sleep():
    # --power alone holds off only sleep: KDE still dimmed the TV while Overcooked was played with
    # controllers. --screenSaver holds off dimming and blanking (KDE's "change screen settings")
    # (conftest.py replaces INHIBIT in every test, so the one in launch.py is read from its source)
    import ast
    tree = ast.parse(Path(launch.__file__).read_text())
    inhibit = next(ast.literal_eval(node.value) for node in tree.body
                   if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "INHIBIT")
    assert inhibit[0] == "kde-inhibit" and inhibit[-1] == "--"
    assert {"--power", "--screenSaver"} <= set(inhibit)


def test_a_started_game_is_recorded_as_running(tmp_path):
    import paths
    process = launch.start("true")
    process.wait()
    assert paths.RUNNING_GAME.read_text() == f"{process.pid}\n"
