"""Game launching: the game runs as a child process, the interface stays open."""

import logging
import os
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import paths

from . import controller_order, crt, hooks, rewired, scaled
from .config import LaunchConfig, LaunchType, game_folder_of, get_config, get_install_locations

log = logging.getLogger("play.launch")

# While a game runs, the desktop must not dim or blank the screen, nor go to sleep:
# a controller's input doesn't count as activity for KDE's idle timer (only keyboard
# and mouse do), so playing with one dimmed the TV after a few minutes. KDE's
# kde-inhibit holds that off for as long as the command it runs: --power holds
# off sleep only, --screenSaver the dimming and blanking (both take effect about
# 5 s after the start: KDE ignores shorter holds). It returns 0, not the game's
# exit code, which is only logged.
INHIBIT = ("kde-inhibit", "--power", "--screenSaver", "--")


def game_command(normalized_title: str, online: bool = False, steam: bool = False,
                 config: LaunchConfig | None = None, screen: tuple[int, int] | None = None) -> str:
    """The shell command from a game's launch config (ValueError if it has none; config: this
    one instead, play.config.config_to_play()'s),
    online or not (play/online.py plays_online()), through the Steam client or not
    (play/online.py through_steam()), after the before_launch hook (play/hooks.py)
    when there is one, its players' pads in reverse for a Rewired game that needs it (play/rewired.py); a CRT game's inside gamescope with the CRT preset (play/crt.py), a game that stays
    smaller than the screen inside gamescope, scaled (play/scaled.py),
    screen: the screen's size in pixels."""
    config = config or get_config(normalized_title)
    if not config:
        raise ValueError("Game not configured")
    installs = [path for _, path in get_install_locations(normalized_title)]
    folder = None
    if config.executable_path:
        folder = game_folder_of(Path(config.executable_path), installs)
    command = config.get_command(folder, online=online, steam=steam)
    if config.launch_type != LaunchType.CUSTOM:
        folders = [folder] if folder else installs
        command = hooks.command_prefix("before_launch", "online" if online else "offline",
                                       str(config.steam_app_id or 0), *folders) + command
        if rewired.pads_reversed(folder):  # Rewired numbers them the other way (play/rewired.py)
            command = f"export {rewired.PAD_ORDER_ENV}=reversed; {command}"
    crt_command = crt.command_for(normalized_title, command, screen)
    if crt_command != command:
        return crt_command
    return scaled.command_for(normalized_title, command, screen)


def start(command: str, log_path: Path | None = None, controllers: list[str] = ()) -> subprocess.Popen:
    """Run a game's shell command in its own session (process group), so it
    outlives the interface if that closes.
    log_path: where all it prints goes (replaced each run; log_files.game_log()).
    controllers: the controllers' devices in the players' order (play.controller_order: the game sees them so)."""
    log.info(f"Starting game: {command}" + (f" (output: {log_path})" if log_path else ""))
    output = None
    if log_path is not None:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            output = open(log_path, "w", encoding="utf-8")
            output.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} $ {command}\n\n")
            output.flush()
        except OSError as e:
            log.warning(f"No game log ({e})")
            output = None
    argv = ["/bin/sh", "-c", command]
    if shutil.which(INHIBIT[0]):
        argv = [*INHIBIT, *argv]
    try:
        process = subprocess.Popen(
            argv,
            env={**os.environ, **controller_order.environment(list(controllers))} if controllers else None,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT if output else None,
        )
        _record_running(process.pid)
        return process
    finally:
        if output:
            output.close()  # (The game keeps its own copy)


def _record_running(pid: int):
    """Leave the game's process ID in paths.RUNNING_GAME: the Sony TV's display
    profile lowers its SDR brightness for as long as that process lives."""
    try:
        paths.RUNNING_GAME.write_text(f"{pid}\n")
    except OSError as e:
        log.warning(f"Could not record the running game ({e})")

