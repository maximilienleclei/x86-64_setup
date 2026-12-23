"""Games that come with their publisher's launcher, which is an app of its own (x86-64_setup's
config/app/<launcher>/, in the menu like Steam's): sources.tsv Source says which ("Ankama Launcher",
"Battle.net", "Epic Games Launcher", "Sober").
The launcher installs, updates and starts the game; the game's folder on a drive, named after it,
is the one the launcher sees and installs it into (Epic's and Ankama's in a folder of their own in it,
named as they name the game), so the game is found and sized like any other.
Download makes that folder on the place picked and opens the launcher; Play opens the launcher. The
launchers' scripts make their games' folders too, on the USB SSD when it is plugged in: one installed from
the launcher alone is there too (an empty one is no game: play/scan.py); those still empty are removed once
the launcher has closed (x86-64_setup's config/app/lib/launcher_folders.sh)."""

import logging
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from paths import HOME
from play.config import LaunchConfig, LaunchType

log = logging.getLogger("play.launchers")

# The only drive (its ~/mnt name) their games may be on: the USB SSD, which goes from one machine to
# another. The launchers' scripts show them no other one.
DRIVE = "USB_SSD_900GB"


@dataclass(frozen=True)
class Launcher:
    name: str      # Its app's name
    sources: tuple[str, ...]  # The sources.tsv Sources of its games
    command: str   # Its app (x86-64_setup: config/apps.py)
    icon: Path     # Its own icon, installed with it (Download's button for its games)
    # Each game's folder, the drive the launcher sees it as (its app's script says so too); the
    # others it sees on Z:, at their own path
    drives: dict[str, str] = field(default_factory=dict)
    windows: bool = True  # A Windows app (through Proton); else a Linux one, seeing the folders at their path
    # Each drive (its ~/mnt name) it sees as a drive letter of its own, its games' folders in it (its app's
    # script says so too): it is given the drive, and installs a game in the folder named after it there
    drive_letters: dict[str, str] = field(default_factory=dict)
    downloads_itself: bool = False  # Its one game, into its folder, without being asked


LAUNCHERS = {launcher.name: launcher for launcher in (
    Launcher("Ankama Launcher", ("Ankama Launcher",), "x86-64-setup-ankama-launcher",
             Path("/usr/share/icons/hicolor/256x256/apps/ankama-launcher.png"),
             {"Dofus 3.0": "D:", "Dofus Retro": "E:"}),
    # "Battle.net ($)": a game bought there too
    Launcher("Battle.net", ("Battle.net", "Battle.net ($)"), "x86-64-setup-battle-net",
             Path("/usr/share/icons/hicolor/256x256/apps/battle-net.png"),
             drive_letters={DRIVE: "D:"}),
    # Linux's, running its Windows games through the Proton it downloads
    Launcher("Epic Games Launcher", ("Epic Games Launcher",), "x86-64-setup-epic-games-launcher",
             Path("/usr/share/icons/hicolor/256x256/apps/EpicGamesLauncher.png"), windows=False),
    # Roblox's: its Android build, on Linux
    Launcher("Sober", ("Sober",), "x86-64-setup-sober",
             HOME / "app/Sober/flatpak/exports/share/icons/hicolor/scalable/apps/org.vinegarhq.Sober.svg",
             windows=False, downloads_itself=True),
)}


def of(source: str) -> Launcher | None:
    """The launcher a game comes with (its sources.tsv Source), None: none."""
    return next((launcher for launcher in LAUNCHERS.values() if source.strip() in launcher.sources), None)


def may_hold(source: str, drive: str | None) -> bool:
    """Whether a game (its sources.tsv Source) may be put on a drive (its ~/mnt name; None: a machine's
    Home): a launcher's on DRIVE only, any other anywhere."""
    return of(source) is None or drive == DRIVE


def install_folder(launcher: Launcher, game: str, dest: Path) -> str:
    """Where to install the game, as the launcher (Windows, through Proton) sees its folder: its own
    drive, or the drive it is in (the launcher adds the game's name), else on Z:, the whole system; a
    Linux one, the folder's own path (Epic's adds a folder of its own in it)."""
    if not launcher.windows:
        return str(dest)
    if dest.parent.name in launcher.drive_letters:
        return launcher.drive_letters[dest.parent.name] + "\\"
    return launcher.drives[game] + "\\" if game in launcher.drives else "Z:" + str(dest).replace("/", "\\")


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
