"""Games this machine plays in another system: the ones that don't run on Linux in the Windows of the USB SSD,
and those whose Easy Anti-Cheat wants CachyOS's signed kernel in the boot entry with it (x86-64_setup's
doc/BOOT_SAFETY.md). Play restarts into it, once (config/system/boot/x86-64-setup-restart-into, run from this
checkout). Only on the desktop and legion: on the others these games can't be played."""

import logging
import os
import socket
import subprocess
from pathlib import Path

from paths import MNT
from play.launchers import DRIVE

log = logging.getLogger("play.other_system")

HOSTS = ("desktop", "legion")
WINDOWS, EAC = "windows", "eac"
NAMES = {WINDOWS: "Windows", EAC: "the Easy Anti-Cheat system"}

EAC_GAMES = {"fortnite"}  # normalized titles

_BOOT = Path(__file__).resolve().parents[3] / "system/boot"
# A Steam game that is part of another one's install: Call of Duty: Warzone, of Call of Duty
_STEAM_INSTALLED_WITH = {1962663: 1938090}
# The Riot Client's folders that aren't named after their game
_RIOT_FOLDERS = {"Legends of Runeterra": "LoR"}


def here() -> bool:
    """Whether this machine is one that restarts into another system to play."""
    return socket.gethostname() in HOSTS


def in_eac_system() -> bool:
    """Whether this is the Easy Anti-Cheat boot entry's kernel."""
    return os.uname().release.endswith("-eac")


def drive_plugged_in() -> bool:
    """The USB SSD, which has the Windows."""
    return os.path.ismount(MNT / DRIVE)


def windows_games() -> set[str] | None:
    """What is installed in the plugged-in Windows ("steam <app id>", "riot <folder>"), None: there is no Windows.
    Mounts its partitions for the look, read-only: not on the UI thread."""
    try:
        done = subprocess.run(["sudo", "-n", "bash", str(_BOOT / "x86-64-setup-windows-boot"), "games"],
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning(f"Looking for Windows failed: {e}")
        return None
    if done.returncode:
        log.info(f"No Windows: {done.stderr.strip()}")
        return None
    return set(done.stdout.splitlines())


def installed_in_windows(game, found: set[str]) -> bool:
    """Whether a game is among windows_games()."""
    app_id = game.steam_app_id or game.windows_steam_id
    if app_id is not None:
        return f"steam {_STEAM_INSTALLED_WITH.get(app_id, app_id)}" in found
    return game.source == "Riot Client" and f"riot {_RIOT_FOLDERS.get(game.name, game.name)}" in found


def restart(target: str) -> str | None:
    """Close the session and start the other system. An error message, or None: the session is closing.
    Waits for the script to say which: not on the UI thread."""
    try:
        process = subprocess.Popen(["bash", str(_BOOT / "x86-64-setup-restart-into"), target], text=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   start_new_session=True)  # (It outlives the interface)
    except OSError as e:
        return str(e)
    said = process.stdout.readline().strip()
    if said == "restarting":
        return None
    rest = process.stdout.read().strip()
    return "\n".join(filter(None, (said, rest))) or "It didn't say why"
