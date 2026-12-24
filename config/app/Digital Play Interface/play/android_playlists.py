"""RetroArch playlists for each Android device: its games, labelled "YYYY-MM-DD Name", by date.

    python -m play.android_playlists          (from this folder): the playlists written once
    python -m play.android_playlists --watch  and again after each change of what they come from
                                              (the desktop: x86-64_setup's x86-64-setup-android-playlists.service)

The desktop's Syncthing sends the game library to the Android devices through a view in
which the characters Android refuses in a name show as look-alikes (x86-64_setup's
config/app/Syncthing/colon_view.py: "Zelda II: ....nes" is "Zelda II∶ ....nes" there), a
character RetroArch's menu font lacks. RetroArch's playlists show a label of their own:
here each game's games.tsv name, with its real ":", after its release date, so a platform's
list reads in release order.

Each device gets its own playlists, of the games it has: those the desktop sends (the
library's .stignore, SENT_IGNORES) that its own include list lets through (AArch64_setup's
library/<device>.stignore), in the synced RetroArch folder's PLAYLISTS/<device>/, one per
platform, named as its library folder ("19941203 PlayStation.lpl"), which the device's RetroArch reads (its
playlist_directory: AArch64_setup's retroarch.md). Each game names the device's path to its
file and the device's core that plays it (games.tsv System). A playlist is written only when
it changes, and one this wrote whose platform the device no longer has is deleted; anything
else in the folder (RetroArch's history, favourites) is the device's own and stays.

--watch polls nothing: it waits (inotify) on what the playlists come from (watched_folders(): the
library and its platform folders, games.tsv's, the include lists', Syncthing's sent list's), and
writes them again SETTLE_SECONDS after the last of a burst of changes.
"""

import argparse
import ctypes
import importlib.util
import json
import logging
import os
import re
import select
import struct
from dataclasses import dataclass
from pathlib import Path

from paths import ANDROID_PLAYLISTS as PLAYLISTS
from paths import ANDROID_SETUP, CLOUD_CONTENT, GAMES_FILE
from play.emulator import RETROARCH_CORES, content_path
from play.scan import _MAME_NAMED, SYSTEM_PLATFORMS, Matcher, _list, _platform_of

log = logging.getLogger("play.android_playlists")

CHECKOUT = Path(__file__).resolve().parents[4]  # x86-64_setup
# Where Syncthing writes what each device has (/usr/local/share: x86-64_setup's setup_syncthing)
SENT_IGNORES = Path("/usr/local/share/x86-64-setup/syncthing/content.stignore")
# The playlists this writes: "YYYYMMDD <platform>.lpl", as the library's folders (others in the folder
# are the device's own; "YYYY-MM-DD <platform>.lpl" is how they were named before: deleted too)
_OURS = re.compile(r"^(?:(?:\d{8}|\d{4}-\d{2}-\d{2}) .+|\u00a0+)\.lpl$")
# A blank playlist's name: no-break spaces, which sort after the platforms' digits and show as nothing
_BLANK = "\u00a0"


@dataclass(frozen=True)
class Device:
    """An Android device's RetroArch: its storage's user (/storage/emulated/<user>), its package."""
    user: int = 0
    package: str = "com.retroarch.aarch64"
    # Empty playlists after the platforms, and blank games after the games of a long playlist
    # (LONG): room to scroll the last ones above the 8BitDo FlipPad, which covers a phone's lower part
    blanks: int = 0

    @property
    def library(self) -> str:
        return f"/storage/emulated/{self.user}/consume#play#digital#content"

    def core(self, system: str) -> str:
        """The device's core file of a games.tsv System (its own build's name, where it differs)."""
        stem = ANDROID_CORES.get(system) or RETROARCH_CORES[system].removesuffix(".so")
        return f"/data/user/{self.user}/{self.package}/cores/{stem}_android.so"


# Syncthing's device names (x86-64_setup's private/secrets/syncthing_devices.json), each with its
# include list AArch64_setup/library/<name>.stignore (its README lists the same paths)
DEVICES = {
    "s9": Device(blanks=5),
    "s10": Device(blanks=5),
    "tablet": Device(),
    "phone": Device(user=25, blanks=5),
    "tv": Device(package="com.retroarch"),
}
# games.tsv System -> the core's name on Android, where it isn't the PCs' (AArch64_setup's retroarch.md)
ANDROID_CORES = {
    "MAME": "mamearcade_libretro",  # The arcade-only build
    "PCSX2": "armsx2_libretro",
}


def _colon_view():
    """x86-64_setup's config/app/Syncthing/colon_view.py: names as the devices store them."""
    script = CHECKOUT / "config/app/Syncthing/colon_view.py"
    spec = importlib.util.spec_from_file_location("colon_view", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- Syncthing's ignore patterns (.stignore), as far as the library's use them ---

def _glob(pattern: str) -> str:
    """A Syncthing glob as a regular expression: * and ? stop at /, ** doesn't."""
    out, i = [], 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        if c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            end = pattern.find("]", i + 1)
            if end == -1:
                out.append(re.escape(c))
            else:
                out.append("[" + pattern[i + 1:end].replace("\\", "\\\\") + "]")
                i = end
        elif c == "{":
            end = pattern.find("}", i + 1)
            if end == -1:
                out.append(re.escape(c))
            else:
                out.append("(?:" + "|".join(_glob(p) for p in pattern[i + 1:end].split(",")) + ")")
                i = end
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


class Ignores:
    """A .stignore's lines in order: the first that matches a path, or a folder above it, decides."""

    def __init__(self, text: str):
        self._rules: list[tuple[re.Pattern, bool]] = []
        for line in text.splitlines():
            line = line.strip()
            if not line or line.startswith("//") or line.startswith("#include"):
                continue
            included, flags = False, 0
            while True:
                if line.startswith("!"):
                    included, line = True, line[1:]
                elif line.startswith("(?i)"):
                    flags, line = re.IGNORECASE, line[4:]
                elif line.startswith("(?d)"):
                    line = line[4:]
                else:
                    break
            if line.startswith("/"):
                regex = _glob(line[1:].rstrip("/"))
            else:  # Unanchored: at any depth
                regex = "(?:.*/)?" + _glob(line.rstrip("/"))
            self._rules.append((re.compile(f"^{regex}$", flags), included))

    @classmethod
    def read(cls, path: Path) -> "Ignores | None":
        try:
            return cls(path.read_text(encoding="utf-8"))
        except OSError:
            return None

    def allows(self, path: str) -> bool:
        """Whether Syncthing takes path (relative to the folder, / separated)."""
        parts = path.split("/")
        candidates = ["/".join(parts[:n]) for n in range(len(parts), 0, -1)]
        for regex, included in self._rules:
            if any(regex.match(p) for p in candidates):
                return included
        return True


# --- The playlists ---

def dashed(date: str) -> str:
    """'19941203' or '1994-12-03' -> '1994-12-03' ('' if neither)."""
    digits = date.replace("-", "")
    return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}" if re.fullmatch(r"\d{8}", digits) else ""


def label(name: str, date: str) -> str:
    day = dashed(date)
    return f"{day} {name}" if day else name


def _platform_system(platform_name: str) -> str | None:
    """The system that plays a platform's games when games.tsv doesn't say (the first listed)."""
    for system, platforms in SYSTEM_PLATFORMS.items():
        if platform_name in platforms and system in RETROARCH_CORES:
            return system
    return None


@dataclass(frozen=True)
class Entry:
    platform: str   # Its platform folder ("19941203 PlayStation")
    content: str    # The file to load, relative to the library ("19941203 PlayStation/Crash/Crash.cue")
    entry: str      # The game's own entry, relative to the library (its file, or its folder)
    label: str
    system: str


def library_entries(library: Path, games, sent: "Ignores | None") -> list[Entry]:
    """Every game the desktop sends that a RetroArch core plays, with its label and system."""
    matcher = Matcher(games)
    by_title = {g.normalized_title: g for g in games}
    entries = []
    for folder in sorted(_list(library), key=lambda e: e.name):
        platform = _platform_of(folder.name)
        if platform is None or not folder.is_dir() or (sent and not sent.allows(folder.name)):
            continue
        fallback = _platform_system(platform.split(" ", 1)[1])
        for item in sorted(_list(Path(folder.path)), key=lambda e: e.name):
            relative = f"{folder.name}/{item.name}"
            if sent and not sent.allows(relative):
                continue
            title = os.path.splitext(item.name)[0] if item.is_file() else item.name
            game = by_title.get(matcher.match(platform, title) or "")
            if game is None and platform.split(" ", 1)[1] in _MAME_NAMED:
                continue  # A BIOS or a machine MAME needs beside the games (neogeo.zip, apple2e.zip)
            system = game.system if game and game.system in RETROARCH_CORES else fallback
            if system is None:
                continue
            content = content_path(system, item.path)
            if content is None:
                continue
            name = game.name if game else title
            entries.append(Entry(folder.name, os.path.relpath(content, library), relative,
                                 label(name, game.release_date if game else ""), system))
    return entries


LONG = 9  # Games in a playlist from which it ends with blank ones (Device.blanks)

_HEADER = {
    "version": "1.5",
    "default_core_path": "",
    "default_core_name": "",
    "label_display_mode": 0,
    "right_thumbnail_mode": 0,
    "left_thumbnail_mode": 0,
    "sort_mode": 2,  # Off: in the order written (by date), whatever the device's own setting
}


def playlists(device: Device, entries: list[Entry], allows, to_view) -> dict[str, bytes]:
    """The device's playlists (file name -> contents) of the entries its include list allows
    (allows(path as the device stores it))."""
    by_platform: dict[str, list[dict]] = {}
    for e in entries:
        stored = to_view(e.content)
        if not (allows(to_view(e.entry)) and allows(stored)):
            continue
        by_platform.setdefault(e.platform, []).append({
            "path": f"{device.library}/{stored}",
            "label": e.label,
            "core_path": device.core(e.system),
            "core_name": e.system,
            "crc32": "DETECT",
            "db_name": f"{e.platform}.lpl",
        })
    result = {}
    for playlist, items in by_platform.items():
        items.sort(key=lambda item: (item["label"].casefold(), item["path"]))
        if device.blanks and len(items) >= LONG:
            items += [_blank_game(device, n) for n in range(1, device.blanks + 1)]
        result[f"{playlist}.lpl"] = _encode({**_HEADER, "items": items})
    for n in range(1, device.blanks + 1):
        result[f"{_BLANK * n}.lpl"] = _encode({**_HEADER, "items": []})
    return result


def _blank_game(device: Device, n: int) -> dict:
    """A game that shows as nothing (its label no-break spaces: an empty one would show its file's
    name) and plays nothing (no such file)."""
    return {"path": f"{device.library}/{_BLANK * n}", "label": _BLANK * n, "core_path": "DETECT",
            "core_name": "DETECT", "crc32": "DETECT", "db_name": ""}


def _encode(document: dict) -> bytes:
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def write_playlists(folder: Path, wanted: dict[str, bytes]) -> list[str]:
    """Write the playlists that changed and delete those of ours no longer wanted: what changed."""
    folder.mkdir(parents=True, exist_ok=True)
    changed = []
    for name, data in wanted.items():
        path = folder / name
        try:
            if path.read_bytes() == data:
                continue
        except OSError:
            pass
        partial = folder / f".{name}.partial"
        partial.write_bytes(data)
        partial.replace(path)
        changed.append(name)
    for path in folder.iterdir():
        if _OURS.match(path.name) and path.name not in wanted:
            path.unlink()
            changed.append(path.name)
    return changed


def write_all() -> None:
    """Every device's playlists written again, those that changed."""
    from library.registry import get_all_games

    sent = Ignores.read(SENT_IGNORES)
    if sent is None:
        log.info(f"Nothing is sent to the devices here ({SENT_IGNORES} isn't there)")
        return
    games = get_all_games()
    # Without them (Proton Drive not ready), every device's playlists would empty, or lose their dates
    if not CLOUD_CONTENT.is_dir() or not games:
        log.warning(f"The library ({CLOUD_CONTENT}) or games.tsv isn't there: the playlists are left as they are")
        return
    view = _colon_view()
    entries = library_entries(CLOUD_CONTENT, games, sent)

    def to_view(path: str) -> str:
        return "/".join(view.to_view(part) for part in path.split("/"))

    for name, device in DEVICES.items():
        own = Ignores.read(ANDROID_SETUP / "library" / f"{name}.stignore")
        if own is None:
            log.warning(f"{name}: no include list ({ANDROID_SETUP}/library/{name}.stignore): left as it is")
            continue
        for changed in write_playlists(PLAYLISTS / name, playlists(device, entries, own.allows, to_view)):
            log.info(f"{name}: {changed}")


# --- --watch ---

SETTLE_SECONDS = 30  # Proton Drive brings a game a file at a time, a commit games.tsv with the rest
IN_CLOSE_WRITE, IN_MOVED_FROM, IN_MOVED_TO = 0x8, 0x40, 0x80
IN_CREATE, IN_DELETE, IN_IGNORED = 0x100, 0x200, 0x8000
CHANGES = IN_CLOSE_WRITE | IN_MOVED_FROM | IN_MOVED_TO | IN_CREATE | IN_DELETE
_EVENT = struct.Struct("iIII")  # wd, mask, cookie, len: then the name, len bytes
_DOWNLOADING = ".proton-drive-tmp-"  # Proton Drive's file being downloaded: its rename to the game's name counts


def watched_folders() -> list[Path]:
    """The folders of what the playlists come from: the library and its platform folders, games.tsv's,
    the include lists', Syncthing's sent list's."""
    folders = [CLOUD_CONTENT, GAMES_FILE.parent, ANDROID_SETUP / "library", SENT_IGNORES.parent]
    return folders + [Path(e.path) for e in _list(CLOUD_CONTENT) if _platform_of(e.name) and e.is_dir()]


def inotify_events(data: bytes) -> list[tuple[int, int, str]]:
    """(watch descriptor, mask, name) of each event in data, an inotify read."""
    events, offset = [], 0
    while offset + _EVENT.size <= len(data):
        wd, mask, _cookie, length = _EVENT.unpack_from(data, offset)
        offset += _EVENT.size
        events.append((wd, mask, data[offset:offset + length].rstrip(b"\0").decode(errors="replace")))
        offset += length
    return events


class Folders:
    """inotify on folders: wait() blocks until something in one of them changes."""

    def __init__(self):
        self._libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self._libc.inotify_init1(os.O_CLOEXEC)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1")
        self.watched: dict[int, Path] = {}

    def watch(self, folders) -> None:
        """Watch each of folders not watched yet (a platform folder new since)."""
        known = set(self.watched.values())
        for folder in folders:
            if folder in known or not folder.is_dir():
                continue
            wd = self._libc.inotify_add_watch(self.fd, os.fsencode(folder), CHANGES)
            if wd < 0:
                log.warning(f"Could not watch {folder}: {os.strerror(ctypes.get_errno())}")
            else:
                self.watched[wd] = folder

    def wait(self, timeout: float | None = None) -> bool:
        """Whether a change came before timeout (None: wait for one however long)."""
        while True:
            ready, _, _ = select.select([self.fd], [], [], timeout)
            if not ready:
                return False
            changed = False
            for wd, mask, name in inotify_events(os.read(self.fd, 65536)):
                if mask & IN_IGNORED:  # Its folder gone
                    self.watched.pop(wd, None)
                changed |= not name.startswith(_DOWNLOADING)
            if changed:
                return True


def watch() -> None:
    folders = Folders()
    while True:
        folders.watch(watched_folders())
        write_all()
        folders.wait()
        while folders.wait(SETTLE_SECONDS):
            pass


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--watch", action="store_true", help="write them again after each change")
    if parser.parse_args().watch:
        watch()
    write_all()


if __name__ == "__main__":
    main()
