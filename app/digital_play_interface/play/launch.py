"""Game launching via exec (replaces launcher process)."""

import os
import signal
import sys
from pathlib import Path

from .config import get_config, LaunchConfig

RESTART_MARKER = Path("/tmp/game_launcher_restart")


def launch(normalized_title: str) -> bool:
    """Launch a game by exec'ing into it. Does not return on success."""
    config = get_config(normalized_title)
    if not config:
        return False

    command = config.get_command()

    # Write marker so run.sh restarts the launcher after the game exits
    RESTART_MARKER.touch()

    # Stop Nextcloud before exec'ing (managed by run.sh in gamescope sessions)
    nc_pid = os.environ.get("NEXTCLOUD_PID")
    if nc_pid:
        try:
            os.kill(int(nc_pid), signal.SIGTERM)
        except (ProcessLookupError, ValueError):
            pass

    # Replace this process with the game
    os.execvp("/bin/sh", ["/bin/sh", "-c", command])
