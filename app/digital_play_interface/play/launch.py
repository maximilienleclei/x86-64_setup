"""Game launching: the game runs as a child process, the interface stays open."""

import logging
import os
import signal
import subprocess
from pathlib import Path

from . import hooks
from .config import LaunchType, game_folder_of, get_config, get_install_locations
from .online import is_online

log = logging.getLogger("play.launch")


def game_command(normalized_title: str) -> str:
    """The shell command from a game's launch config (ValueError if it has none),
    online or not as the game is set (play/online.py), after the before_launch
    hook (play/hooks.py) when there is one."""
    config = get_config(normalized_title)
    if not config:
        raise ValueError("Game not configured")
    installs = [path for _, path in get_install_locations(normalized_title)]
    folder = None
    if config.executable_path:
        folder = game_folder_of(Path(config.executable_path), installs)
    online = is_online(normalized_title)
    command = config.get_command(folder, online=online)
    if config.launch_type == LaunchType.CUSTOM:
        return command
    folders = [folder] if folder else installs
    return hooks.command_prefix("before_launch", "online" if online else "offline",
                                str(config.steam_app_id or 0), *folders) + command


def start(command: str) -> subprocess.Popen:
    """Run a game's shell command in its own session (process group), so it can
    be stopped as a whole (kill combo) and outlives the interface if that closes."""
    log.info(f"Starting game: {command}")
    return subprocess.Popen(
        ["/bin/sh", "-c", command],
        start_new_session=True,
        stdin=subprocess.DEVNULL,
    )


def stop(process: subprocess.Popen):
    """Stop a game started by start() (SIGTERM to its whole process group)."""
    try:
        os.killpg(process.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
