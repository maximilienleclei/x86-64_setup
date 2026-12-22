"""Games that come with their publisher's launcher, which is an app of its own (x86-64_setup's
config/app/<launcher>/, in the menu like Steam's): sources.tsv Source names it ("Ankama Launcher").
The launcher installs, updates and starts the game; the game's folder on a drive, named after it,
is the one the launcher sees and installs it into, so the game is found and sized like any other.
Download makes that folder on the place picked and opens the launcher; Play opens the launcher."""

import logging
import subprocess
from dataclasses import dataclass
from pathlib import Path

from play.config import LaunchConfig, LaunchType

log = logging.getLogger("play.launchers")


@dataclass(frozen=True)
class Launcher:
    name: str      # As sources.tsv names it
    command: str   # Its app (x86-64_setup: config/apps.py)
    icon: Path     # Its own icon, installed with it (Download's button for its games)
    drives: dict[str, str]  # Each game's folder, the drive the launcher sees it as (its app's script says so too)


LAUNCHERS = {launcher.name: launcher for launcher in (
    Launcher("Ankama Launcher", "x86-64-setup-ankama-launcher",
             Path("/usr/share/icons/hicolor/256x256/apps/ankama-launcher.png"),
             {"Dofus 3.0": "D:", "Dofus Retro": "E:"}),
)}


def of(source: str) -> Launcher | None:
    """The launcher a game comes with (its sources.tsv Source), None: none."""
    return LAUNCHERS.get(source.strip())


def config(launcher: Launcher) -> LaunchConfig:
    """Play: the launcher's app (it has network of its own)."""
    return LaunchConfig(LaunchType.CUSTOM, custom_command=launcher.command)


def start(launcher: Launcher):
    """The launcher's app, on its own (it outlives the interface)."""
    subprocess.Popen([launcher.command], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)


def install(launcher: Launcher, dest: Path, on_progress, cancel) -> Path:
    """Download: the game's folder (dest), for the launcher to install the game into, and the launcher,
    which sees it from its next start (a running one is closed first: it sees the folders it started with)."""
    dest.mkdir(parents=True, exist_ok=True)
    on_progress(None, f"Opening the {launcher.name}...")
    start(launcher)
    return dest
