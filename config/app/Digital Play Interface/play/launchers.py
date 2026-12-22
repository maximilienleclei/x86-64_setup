"""Games that come with their publisher's Windows launcher: sources.tsv Source names the launcher
("Ankama Launcher"). Download puts the launcher in the game's folder, installed by the launcher's
own setup through Proton, with network (it downloads itself); Play starts the launcher, always online,
in one prefix that every game of that launcher shares (one sign-in, ~/app/Proton/prefix/<launcher>).
The launcher installs, updates and starts the game itself."""

import logging
import os
import shutil
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from paths import PROTON_PREFIXES
from play import proton
from play.config import UMU_ONLINE, LaunchConfig, LaunchType

log = logging.getLogger("play.launchers")

_TIMEOUT = 120  # Seconds, for the launcher's setup to arrive
_SETUP = "setup.exe"  # Its name while it runs in the game's folder


@dataclass(frozen=True)
class Launcher:
    name: str           # As sources.tsv names it, and its prefix's name
    setup_url: str      # Its setup program, from its publisher (always the newest)
    setup_args: tuple[str, ...]  # What installs it silently; "{dir}": the folder, as Windows sees it
    exe: str            # The launcher, in the game's folder once installed

    @property
    def prefix(self) -> Path:
        return PROTON_PREFIXES / self.name


LAUNCHERS = {launcher.name: launcher for launcher in (
    Launcher("Ankama Launcher",
             "https://launcher.cdn.ankama.com/installers/production/Ankama%20Launcher-Setup.exe",
             # An NSIS (electron-builder) setup: /D= last, unquoted
             ("/S", "/D={dir}"), "Ankama Launcher/Ankama Launcher.exe"),
)}


def of(source: str) -> Launcher | None:
    """The launcher a game comes with (its sources.tsv Source), None: none."""
    return LAUNCHERS.get(source.strip())


def windows_path(path: Path) -> str:
    """A path as Proton's Windows sees it (Z: is /)."""
    return "Z:" + str(path).replace("/", "\\")


def config(launcher: Launcher, folders: list[str]) -> LaunchConfig | None:
    """Play: the launcher in the first of the game's folders that has it, in the launcher's prefix, with
    the newest Proton build. None: no folder has it, or there's no Proton build."""
    version = proton.newest()
    exe = next((Path(f) / launcher.exe for f in folders if (Path(f) / launcher.exe).is_file()), None)
    if exe is None or version is None:
        return None
    return LaunchConfig(LaunchType.EXECUTABLE, executable_path=str(exe), proton_prefix=str(launcher.prefix),
                        proton_version=version)


def install(launcher: Launcher, dest: Path, on_progress, cancel: threading.Event) -> Path:
    """The launcher into dest (the game's folder), by its setup, through Proton with network."""
    from play import storage
    from play.emulator import which_wrapper

    wrapper = which_wrapper(UMU_ONLINE)
    version = proton.newest()
    executable = proton.executable(version) if version else None
    if not wrapper or not executable:
        raise storage.JobError("Proton isn't set up here (x86-64_setup: config/app/Proton)")
    if (dest / launcher.exe).is_file():
        return dest  # There already: it updates itself
    made = not dest.exists()
    dest.mkdir(parents=True, exist_ok=True)
    setup = dest / _SETUP
    try:
        on_progress(None, f"Downloading the {launcher.name}...")
        with urllib.request.urlopen(launcher.setup_url, timeout=_TIMEOUT) as response, setup.open("wb") as out:
            shutil.copyfileobj(response, out)
        if cancel.is_set():
            raise storage.Cancelled()
        on_progress(None, f"Installing the {launcher.name}...")
        folder = windows_path(dest / Path(launcher.exe).parent)
        args = [a.replace("{dir}", folder) for a in launcher.setup_args]
        env = {**os.environ, "PROTONPATH": str(Path(executable).parent),
               "WINEPREFIX": str(launcher.prefix), "GAMEID": "umu-0"}
        storage._run([wrapper, str(dest), str(setup), *args], lambda line: log.debug(f"setup: {line}"),
                     cancel, env=env)
        if not (dest / launcher.exe).is_file():
            raise storage.JobError(f"The {launcher.name}'s setup ended without installing it")
    except BaseException:
        if made:
            shutil.rmtree(dest, ignore_errors=True)
        raise
    finally:
        setup.unlink(missing_ok=True)
    return dest
