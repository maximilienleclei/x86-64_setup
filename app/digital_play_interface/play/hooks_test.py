"""Optional personal hooks."""

import subprocess

from play import hooks


def _hook(folder, name, body):
    folder.mkdir(exist_ok=True)
    path = folder / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return path


def test_missing_hook_adds_nothing(tmp_path):
    assert hooks.command_prefix("before_launch", "offline", "1", hooks_dir=tmp_path) == ""
    hooks.run("after_install", "1", "/x", hooks_dir=tmp_path)  # Nothing happens, nothing raised


def test_before_launch_runs_first_and_never_stops_the_game(tmp_path):
    log = tmp_path / "log"
    _hook(tmp_path / "hooks", "before_launch", f'echo "$@" >> "{log}"; exit 3\n')
    prefix = hooks.command_prefix("before_launch", "online", "42", "/games/A b'c", hooks_dir=tmp_path / "hooks")
    result = subprocess.run(["/bin/sh", "-c", prefix + "echo game"], capture_output=True, text=True)
    assert result.stdout.strip() == "game"
    assert log.read_text() == "online 42 /games/A b'c\n"


def test_after_install_waits_for_the_hook(tmp_path):
    log = tmp_path / "log"
    _hook(tmp_path / "hooks", "after_install", f'echo "$@" > "{log}"\n')
    hooks.run("after_install", "7", "/games/G", hooks_dir=tmp_path / "hooks")
    assert log.read_text() == "7 /games/G\n"
