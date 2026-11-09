"""Game launching via exec (replaces launcher process)."""

import os
import signal
import sys
from pathlib import Path

from .config import get_config, LaunchConfig

RESTART_MARKER = Path("/tmp/game_launcher_restart")


def _start_kill_combo_watcher(game_pid: int):
    """Child process: watch for L3+R3+L2+R2 and kill the game."""
    # Re-import in child since we forked
    from .monitor import KillComboMonitor, EVDEV_AVAILABLE
    if not EVDEV_AVAILABLE:
        os._exit(0)

    import time

    def on_kill_combo():
        # Kill the process group to catch the game and its children
        try:
            os.killpg(game_pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        # Also signal the game PID directly as fallback
        try:
            os.kill(game_pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            pass
        os._exit(0)

    monitor = KillComboMonitor(on_kill_combo)
    if not monitor.start():
        os._exit(0)

    # Wait until the game exits, then clean up
    while True:
        try:
            os.kill(game_pid, 0)  # Check if game is still alive
        except ProcessLookupError:
            break
        time.sleep(1)

    monitor.stop()
    os._exit(0)


def launch(normalized_title: str, command: str | None = None) -> bool:
    """Launch a game by exec'ing into it (its launch config's command, or the
    given one, e.g. an emulator's). Does not return on success."""
    if command is None:
        config = get_config(normalized_title)
        if not config:
            return False
        command = config.get_command()

    # Write marker so run.sh restarts the launcher after the game exits
    RESTART_MARKER.touch()

    # Fork a kill combo watcher before exec'ing into the game
    game_pid = os.getpid()
    watcher_pid = os.fork()
    if watcher_pid == 0:
        # Child: run the kill combo monitor
        _start_kill_combo_watcher(game_pid)
        os._exit(0)  # Shouldn't reach here

    # Parent: replace this process with the game
    os.execvp("/bin/sh", ["/bin/sh", "-c", command])
