"""Detect installed games by listing the game content folders on every drive.

Layout conventions (see AGENTS.md):
- A platform folder is named "YYYYMMDD Platform" (optionally "...#content#YYYYMMDD Platform"),
  and holds one entry per game: a folder (Windows, PS1, ...) or a ROM/ISO file.
- A drive root holding an empty marker file "consume#play#digital#content#YYYYMMDD Platform"
  is itself a platform folder (e.g. the SSDs/USB HDD, which are all Windows).
- A folder holding a marker "consume#play#digital#content" (or Proton Drive's content/ dir, or
  ~/consume#play#digital#content) holds platform folders.

Only directory listings are read (no recursion, no stat calls), and absent/unplugged
drives just list as empty. ui/interface/install_watch.py runs scan_root() for every
root in parallel (so a spinning-up HDD doesn't hold up the others) and again when a
folder changes. The last result is cached so the UI starts with it immediately.
"""

import json
import logging
import os
import re
from pathlib import Path

from paths import CACHE_DIR, CLOUD_CONTENT, HOME, MNT
from play import launchers

log = logging.getLogger("play.scan")

WINDOWS = "19851120 Windows"

ROOTS = [
    HOME / "consume#play#digital#content",            # All hosts: platform folders on the home disk
    MNT / "NVMe_SSD_1000GB",                          # Desktop
    MNT / "SATA_SSD_240GB",                           # Desktop
    MNT / "SATA_SSD_480GB",                           # Desktop
    MNT / "SATA_HDD_8000GB" / "play#digital#content",  # Desktop: Windows and console platform folders
    MNT / "USB_HDD_2000GB",                           # Whichever host has it plugged in
    MNT / "USB_SSD_900GB",                            # Whichever host has it plugged in
    CLOUD_CONTENT,                                  # All hosts
]

# Storage label of each drive, shown as colored squares in the sidebar (in this order)
STORAGES = {
    "main": [ROOTS[0]],                       # Home content folder, all hosts
    "proton": [ROOTS[-1]],                   # Proton Drive content folder, all hosts
    "nvme": [MNT / "NVMe_SSD_1000GB"],        # Desktop only
    "ssd480": [MNT / "SATA_SSD_480GB"],       # Desktop only
    "ssd240": [MNT / "SATA_SSD_240GB"],       # Desktop only
    "hdd": [MNT / "SATA_HDD_8000GB"],         # Desktop only
    "ehdd": [MNT / "USB_HDD_2000GB"],         # All hosts (external)
    "essd": [MNT / "USB_SSD_900GB"],         # All hosts (external: the Windows boot SSD's Linux half)
}

# The hard drives (spinning, the SATA one SMR): a file written into one nearly full comes out in small pieces,
# slow to read (play.storage.KEEP_FREE: Download asks first)
HARD_DRIVES = {"hdd", "ehdd"}

# Which copy of a game plays, when this machine has several: the first of these that has it
PLAY_ORDER = ["proton", "main", "nvme", "ssd480", "ssd240", "essd", "hdd", "ehdd"]

CACHE_FILE = CACHE_DIR / "installed.json"
MAME_NAMES_FILE = Path(__file__).parent / "mame_names.json"

_PLATFORM_RE = re.compile(r"(?:^|#)(\d{8} [^#]+)$")
_CONTENT_MARKER = "consume#play#digital#content"
# Platform folders of devices nothing here plays (the HDD keeps them): their games
# would match Windows games' names
_NOT_PLAYED = {"20080923 Android", "20190521 Oculus Quest"}
# Beside the games, never one: each game's extras in a folder named after it (zZzZz/<game>),
# sorted last. play.storage copies, moves and deletes them with their game.
EXTRAS = "zZzZz"
_SKIP = {"lost+found", EXTRAS} | _NOT_PLAYED
# A one-file game's update beside it: "<game>.update.<ext>" ("Pikmin 4.update.nsp")
_UPDATE_RE = re.compile(r"^(.+)\.update$")
# Platform folders whose games keep MAME's romset names (mame_names.json): the arcade's, and the
# Dreamcast's, where the arcade's NAOMI games are kept for Flycast (it knows them by those names)
_MAME_NAMED = ("Arcade", "Sega Dreamcast")

# games.tsv System (emulator) -> platform folder names (without date) it plays
SYSTEM_PLATFORMS = {
    "Windows": {"Windows"},
    "MAME": {"Arcade"},
    "Mesen": {"Family Computer"},
    "Gearsystem": {"Sega Mark III", "Sega Game Gear"},
    "Genesis Plus GX": {"Mega Drive"},
    "SameBoy": {"Game Boy", "Game Boy Color"},
    "Snes9x": {"Super Famicom"},
    "Beetle PCE Fast": {"PC Engine Super CD-ROM²"},
    "SwanStation": {"PlayStation"},
    "Mupen64Plus-Next": {"Nintendo 64"},
    "Flycast": {"Sega Dreamcast", "Arcade"},  # The arcade's NAOMI games
    "PCSX2": {"PlayStation 2"},
    "mGBA": {"Game Boy Advance"},
    "Dolphin": {"Nintendo GameCube", "Nintendo Wii"},
    "xemu": {"Xbox"},
    "melonDS DS": {"Nintendo DS"},
    "PPSSPP": {"PlayStation Portable"},
    "Xenia": {"Xbox 360"},
    "RPCS3": {"PlayStation 3"},
    "Azahar": {"Nintendo 3DS"},
    "Cemu": {"Nintendo Wii U"},
    "Eden": {"Nintendo Switch"},
    "Lichii": {"Nintendo Switch 2"},
    "shadPS4": {"PlayStation 4"},
    "SharpEmu": {"PlayStation 5"},
}

# The drive the publishers' launchers install their games into (play/launchers.py: Battle.net, the Ankama
# Launcher, the Epic Games Launcher, Sober): a game's folder there with no file in it is no game (one Download
# made, the launcher not yet in it; the one its uninstall leaves)
LAUNCHERS_ROOT = MNT / launchers.DRIVE

# A found game: (platform, path)
Location = tuple[str, str]


def game_platforms(platform: str, system: str, copies: list[Location]) -> set[str]:
    """The platforms a game is for, by name ("PlayStation 2"): its games.tsv Platform, else those of its
    copies' platform folders, else its System's (both of a system's two, Dolphin's GameCube and Wii);
    a System this has none for is its own."""
    if platform:
        return {platform}
    found = {folder.split(" ", 1)[-1] for folder, _ in copies}
    return found or set(SYSTEM_PLATFORMS.get(system) or {system})


_platform_dates: dict[str, str] | None = None


# The dates of platforms with games in games.tsv but no folder in the library (none of their games kept),
# as a folder would be named: its first release anywhere
FOLDERLESS_PLATFORM_DATES: dict[str, str] = {}


def platform_dates() -> dict[str, str]:
    """Each platform's date ("Nintendo GameCube" -> "20010914"), from the platform folders' names in the
    library (one small folder on the home disk, listed once), else FOLDERLESS_PLATFORM_DATES."""
    global _platform_dates
    if _platform_dates is None:
        _platform_dates = dict(FOLDERLESS_PLATFORM_DATES)
        for entry in _list(CLOUD_CONTENT):
            folder = _platform_of(entry.name)
            if folder:
                date, name = folder.split(" ", 1)
                _platform_dates[name] = date
    return _platform_dates


def _platform_of(name: str) -> str | None:
    """'19851120 Windows' / 'play#digital#content#19851120 Windows' -> '19851120 Windows'."""
    m = _PLATFORM_RE.search(name)
    return m.group(1) if m else None


def _list(path: Path) -> list[os.DirEntry]:
    try:
        with os.scandir(path) as it:
            return [e for e in it if not e.name.startswith(".") and e.name not in _SKIP]
    except OSError:
        return []


def title_of(path: Path) -> str:
    """A game's name from its folder or file ("Killer7.iso" -> "Killer7")."""
    return path.name if path.is_dir() else path.stem


def update_of(name: str) -> str | None:
    """The game a file name is the update of ("Pikmin 4.update.nsp" -> "Pikmin 4"), else None."""
    stem, ext = os.path.splitext(name)
    m = _UPDATE_RE.match(stem)
    return m.group(1) if m and ext else None


def disc_folder_of(name: str) -> str:
    """The folder of a MAME romset's disc images (CHDs), beside it: "cvs2.zip" -> "cvs2"."""
    return name[:-4] if name.lower().endswith(".zip") else ""


def is_empty(path: str | Path) -> bool:
    """Whether a folder holds no file, at any depth: nothing, or only empty folders (Epic's and Ankama's
    launchers install into a folder of their own in the game's, which their uninstall may leave). Stops at
    the first file, so a game's folder costs a listing or two; one that can't be read: not empty."""
    try:
        with os.scandir(path) as it:
            for e in it:
                if not e.is_dir(follow_symlinks=False) or not is_empty(e.path):
                    return False
    except OSError:
        return False
    return True


def empty_folders(root: Path) -> list[Path]:
    """The empty game folders of the launchers' drive (LAUNCHERS_ROOT; any other root: none), and the
    empty folders in them: no games, but watched, for the game a launcher installs into one."""
    if root != LAUNCHERS_ROOT:
        return []
    found = []
    for e in _list(root):
        if e.is_dir(follow_symlinks=False) and is_empty(e.path):
            found += [Path(folder) for folder, _, _ in os.walk(e.path)]
    return found


def _game_entries(platform: str, entries: list[os.DirEntry], skip_empty: bool = False) -> list[tuple[str, str, str]]:
    """(platform, game name, path) for each game in a platform folder; skip_empty: an empty folder
    is none (LAUNCHERS_ROOT's: an empty folder costs a listing each, only there)."""
    games = []
    files = {os.path.splitext(e.name)[0] for e in entries if not e.is_dir()}
    disc_folders = {disc_folder_of(e.name) for e in entries if not e.is_dir()} - {""}
    for e in entries:
        if e.name.startswith(_CONTENT_MARKER) or e.name.endswith("~"):
            continue
        if not e.is_dir() and update_of(e.name) in files:
            continue  # An update beside its game: part of it, not a game
        if e.is_dir() and e.name in disc_folders:
            continue  # A romset's disc images beside it ("cvs2/" by "cvs2.zip"): part of it
        is_dir = e.is_dir()  # Uses d_type from the listing, no extra stat
        if is_dir and skip_empty and is_empty(e.path):
            continue  # A launcher's game folder with no game in it (yet, or any more)
        name = e.name if is_dir else os.path.splitext(e.name)[0]
        games.append((platform, name, e.path))
    return games


def scan_root(root: Path) -> list[tuple[str, str, str]]:
    """List the games under one root as (platform, game name, path)."""
    entries = _list(root)
    if not entries:
        return []

    platform = _platform_of(root.name)
    if platform is None:
        # Drive root that is itself a platform folder (marker file)
        for e in entries:
            if e.name.startswith(_CONTENT_MARKER + "#"):
                platform = _platform_of(e.name)
                break
    if platform:
        return _game_entries(platform, entries, skip_empty=root == LAUNCHERS_ROOT)

    # Folder of platform folders
    games = []
    for e in entries:
        sub_platform = _platform_of(e.name)
        if sub_platform and e.is_dir():
            games.extend(_game_entries(sub_platform, _list(Path(e.path))))
    return games


def storage_of(path: str | Path) -> str | None:
    """Storage label of a path (None if it's in none of the STORAGES folders).

    Plain string prefixes: this is asked for every installed game at startup,
    and pathlib's is_relative_to is slow.
    """
    path = f"{Path(path)}/"
    for label, roots in STORAGES.items():
        if any(path.startswith(f"{root}/") for root in roots):
            return label
    return None


def in_play_order(locations: list[Location]) -> list[Location]:
    """A game's copies, the one to play first (PLAY_ORDER; scans list them in any order)."""
    def rank(location: Location) -> tuple[int, str]:
        label = storage_of(location[1])
        return (PLAY_ORDER.index(label) if label in PLAY_ORDER else len(PLAY_ORDER), location[1])
    return sorted(locations, key=rank)


# --- Matching scanned names to library games ---

def _load_mame_names() -> dict[str, str]:
    try:
        return json.loads(MAME_NAMES_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


class Matcher:
    """Maps scanned file/folder names onto library normalized titles."""

    def __init__(self, games):
        from library.merge.run import normalize_title, loose_key, FIX_FILE

        self._normalize = normalize_title
        self._loose = loose_key
        try:
            fix = json.loads(FIX_FILE.read_text(encoding="utf-8"))
            self._merges = {normalize_title(k): normalize_title(v) for k, v in fix.get("merges", {}).items()}
        except (OSError, json.JSONDecodeError):
            self._merges = {}
        self._mame = _load_mame_names()

        # key -> candidate games as (normalized_title, platforms); same-named games
        # (Sonic on Mega Drive/Mark III, God of War PS2/PC) are told apart by platform
        self._index: dict[str, list[tuple[str, set[str]]]] = {}
        self._year = {g.normalized_title: int(g.release_date[:4]) for g in games if g.release_date[:4].isdigit()}

        def add(key: str, g):
            candidates = self._index.setdefault(key, [])
            if all(t != g.normalized_title for t, _ in candidates):
                candidates.append((g.normalized_title, SYSTEM_PLATFORMS.get(g.system, set())))

        for g in games:  # A game's own key ranks before another game's name
            add(loose_key(g.normalized_title), g)
        for g in games:
            for title in (g.name, g.title):
                add(loose_key(normalize_title(title)), g)

    def _pick(self, key: str, platform: str, near_year: float | None = None) -> str | None:
        """The game whose games.tsv System plays this platform folder (then, if given, the one
        released closest to near_year); a game whose System has no platform folder of its own
        (SYSTEM_PLATFORMS) matches in any. None when the name is only another system's game's:
        MAME's tetris.zip in the arcade folder isn't the Windows Tetris."""
        candidates = self._index.get(key)
        if not candidates:
            return None
        platform_name = platform.split(" ", 1)[-1]  # "19941203 PlayStation" -> "PlayStation"
        on_platform = ([t for t, platforms in candidates if platform_name in platforms]
                       or [t for t, platforms in candidates if not platforms])
        if not on_platform:
            return None
        if near_year is not None and len(on_platform) > 1:
            return min(on_platform, key=lambda t: abs(self._year.get(t, 9999) - near_year))
        return on_platform[0]

    def match(self, platform: str, name: str, near_year: float | None = None) -> str | None:
        if platform.split(" ", 1)[-1] in _MAME_NAMED:
            name = self._mame.get(name.lower(), name)
        normalized = self._normalize(name)
        title = self._pick(self._loose(normalized), platform, near_year)
        if title is None and normalized in self._merges:
            title = self._pick(self._loose(self._merges[normalized]), platform, near_year)
        return title

    def match_many(self, platform: str, name: str) -> list[str]:
        """Titles for one entry; a folder like "DOOM, DOOM II, Final DOOM" bundles several games."""
        title = self.match(platform, name)
        if title:
            return [title]
        names = name.split(", ")
        parts = [self.match(platform, part) for part in names]
        if len(parts) < 2 or not all(parts):
            return []
        # Bundled games are of the same era: re-pick same-named ones (DOOM 1993 vs 2016)
        # by closeness to the other games' release years
        years = [self._year[t] for t in parts if t in self._year]
        if years:
            era = sorted(years)[len(years) // 2]
            parts = [self.match(platform, part, era) for part in names]
        return parts

    def match_all(self, scanned: list[tuple[str, str, str]]) -> dict[str, list[Location]]:
        installed: dict[str, list[Location]] = {}
        for platform, name, path in scanned:
            for title in self.match_many(platform, name):
                installed.setdefault(title, []).append((platform, path))
        return installed


# --- Cache ---

def load_cache() -> dict[str, list[Location]]:
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        return {k: [tuple(loc) for loc in v] for k, v in data.items()}
    except (OSError, json.JSONDecodeError, AttributeError):
        return {}


def save_cache(installed: dict[str, list[Location]]):
    try:
        CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(installed, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(CACHE_FILE)
    except OSError as e:
        log.warning(f"Failed to write install cache: {e}")
