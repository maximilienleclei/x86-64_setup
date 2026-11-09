"""Game launching: the game runs as a child process, the interface stays open."""

import logging
import os
import signal
import subprocess

from .config import get_config

log = logging.getLogger("play.launch")


def game_command(normalized_title: str) -> str:
    """The shell command from a game's launch config (ValueError if it has none)."""
    config = get_config(normalized_title)
    if not config:
        raise ValueError("Game not configured")
    return config.get_command()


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
