"""Games that come with their publisher's Windows launcher: sources.tsv Source names the launcher
("Ankama Launcher"). Download puts the launcher in the game's folder, installed by the launcher's
own setup through Proton, with network (it downloads itself); Play starts the launcher, always online,
in one prefix that every game of that launcher shares (one sign-in, ~/app/Proton/prefix/<launcher>).
The launcher installs, updates and starts the game itself."""

import logging
import os
import shutil
import struct
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from paths import CACHE_DIR, PROTON_PREFIXES
from play import proton
from play.config import UMU_ONLINE, LaunchConfig, LaunchType

log = logging.getLogger("play.launchers")

_TIMEOUT = 120  # Seconds, for the launcher's setup to arrive
_SETUP = "setup.exe"  # Its name while it runs in the game's folder
ICONS = CACHE_DIR / "launchers"  # Each launcher's own icon, taken from its setup (fetch_icon())


@dataclass(frozen=True)
class Launcher:
    name: str           # As sources.tsv names it, and its prefix's name
    setup_url: str      # Its setup program, from its publisher (always the newest)
    setup_args: tuple[str, ...]  # What installs it silently; "{dir}": the folder, as Windows sees it
    exe: str            # The launcher, in the game's folder once installed

    @property
    def prefix(self) -> Path:
        return PROTON_PREFIXES / self.name

    @property
    def icon(self) -> Path:
        return ICONS / f"{self.name}.png"


LAUNCHERS = {launcher.name: launcher for launcher in (
    Launcher("Ankama Launcher",
             "https://launcher.cdn.ankama.com/installers/production/Ankama%20Launcher-Setup.exe",
             # An NSIS (electron-builder) setup: /D= last, unquoted
             ("/S", "/D={dir}"), "Ankama Launcher/Ankama Launcher.exe"),
)}


def of(source: str) -> Launcher | None:
    """The launcher a game comes with (its sources.tsv Source), None: none."""
    return LAUNCHERS.get(source.strip())


def largest_icon(exe: bytes) -> bytes | None:
    """The largest icon of a Windows program (its resources), if it's a PNG; None: none, or not a program."""
    try:
        pe = struct.unpack_from("<I", exe, 0x3C)[0]
        if exe[pe:pe + 4] != b"PE\0\0":
            return None
        sections, optional_size = struct.unpack_from("<H", exe, pe + 6)[0], struct.unpack_from("<H", exe, pe + 20)[0]
        optional = pe + 24
        directories = optional + (96 if struct.unpack_from("<H", exe, optional)[0] == 0x10B else 112)
        resources = struct.unpack_from("<I", exe, directories + 2 * 8)[0]  # The third data directory
        table = [struct.unpack_from("<8sIIII", exe, optional + optional_size + 40 * i) for i in range(sections)]

        def offset(rva: int) -> int:
            for _, virtual_size, address, raw_size, raw in table:
                if address <= rva < address + max(virtual_size, raw_size):
                    return rva - address + raw
            raise ValueError(f"RVA {rva:#x} in no section")
        base = offset(resources)

        def entries(at: int):
            named, numbered = struct.unpack_from("<HH", exe, at + 12)
            return [struct.unpack_from("<II", exe, at + 16 + 8 * i) for i in range(named + numbered)]

        def data(target: int) -> bytes:
            while target & 0x80000000:  # A directory: its first entry (the first language)
                target = entries(base + (target & 0x7FFFFFFF))[0][1]
            rva, size = struct.unpack_from("<II", exe, base + target)
            return exe[offset(rva):offset(rva) + size]
        icons, groups = {}, []
        for kind, target in entries(base):
            if kind in (3, 14):  # RT_ICON, RT_GROUP_ICON
                for name, item in entries(base + (target & 0x7FFFFFFF)):
                    (icons.__setitem__(name, data(item)) if kind == 3 else groups.append(data(item)))
        sizes = []
        for group in groups:
            for i in range(struct.unpack_from("<H", group, 4)[0]):
                width, *_, icon_id = struct.unpack_from("<BBBBHHIH", group, 6 + 14 * i)
                if icon_id in icons:
                    sizes.append((width or 256, icons[icon_id]))
    except (struct.error, ValueError, IndexError):
        return None
    png = [(width, icon) for width, icon in sizes if icon.startswith(b"\x89PNG\r\n\x1a\n")]
    return max(png, key=lambda s: s[0])[1] if png else None


def fetch_icon(launcher: Launcher) -> Path | None:
    """The launcher's icon (Download's button for its games), taken from its setup once; None: it has none."""
    if launcher.icon.is_file():
        return launcher.icon
    with urllib.request.urlopen(launcher.setup_url, timeout=_TIMEOUT) as response:
        png = largest_icon(response.read())
    if png is None:
        return None
    ICONS.mkdir(parents=True, exist_ok=True)
    partial = launcher.icon.with_suffix(".part")
    partial.write_bytes(png)
    partial.replace(launcher.icon)
    return launcher.icon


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
