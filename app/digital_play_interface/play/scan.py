"""Detect installed games by listing the game content folders on every drive.

Layout conventions (see AGENTS.md):
- A platform folder is named "YYYYMMDD Platform" (optionally "...#content#YYYYMMDD Platform"),
  and holds one entry per game: a folder (Windows, PS1, ...) or a ROM/ISO file.
- A drive root holding an empty marker file "consume#play#digital#content#YYYYMMDD Platform"
  is itself a platform folder (e.g. the SSDs/USB HDD, which are all Windows).
- A folder holding a marker "consume#play#digital#content" (or Dropbox's content/ dir)
  holds platform folders.

Only directory listings are read (no recursion, no stat calls), roots are scanned in
parallel so a spinning-up HDD doesn't hold up the others, and absent/unplugged drives
just list as empty. The last result is cached so the UI starts with it immediately.
"""

import json
import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Callable

log = logging.getLogger("play.scan")

HOME = Path.home()
MNT = HOME / "mnt"
WINDOWS = "19851120 Windows"

ROOTS = [
    HOME / f"consume#play#digital#content#{WINDOWS}",  # All hosts
    MNT / "NVMe_SSD_1000GB",                          # Desktop
    MNT / "SATA_SSD_240GB",                           # Desktop
    MNT / "SATA_SSD_480GB",                           # Desktop
    MNT / "SATA_HDD_8000GB" / f"play#digital#content#{WINDOWS}",  # Desktop
    MNT / "USB_HDD_2000GB",                           # Whichever host has it plugged in
    MNT / "SD_512GB",                                 # Whichever host has it plugged in
    HOME / "cloud/Dropbox/consume/play/digital/content",  # All hosts
]

CACHE_FILE = HOME / ".cache/video_game_interface/installed.json"
MAME_NAMES_FILE = Path(__file__).parent / "mame_names.json"

_PLATFORM_RE = re.compile(r"(?:^|#)(\d{8} [^#]+)$")
_CONTENT_MARKER = "consume#play#digital#content"
_SKIP = {"lost+found"}

# A found game: (platform, path)
Location = tuple[str, str]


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


def _game_entries(platform: str, entries: list[os.DirEntry]) -> list[tuple[str, str, str]]:
    """(platform, game name, path) for each game in a platform folder."""
    games = []
    for e in entries:
        if e.name.startswith(_CONTENT_MARKER) or e.name.endswith("~"):
            continue
        is_dir = e.is_dir()  # Uses d_type from the listing, no extra stat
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
        return _game_entries(platform, entries)

    # Folder of platform folders
    games = []
    for e in entries:
        sub_platform = _platform_of(e.name)
        if sub_platform and e.is_dir():
            games.extend(_game_entries(sub_platform, _list(Path(e.path))))
    return games


def scan(on_root_done: Callable[[list[tuple[str, str, str]]], None] | None = None) -> list[tuple[str, str, str]]:
    """Scan all roots in parallel; on_root_done gets each root's games as soon as it's listed."""
    found = []
    with ThreadPoolExecutor(max_workers=len(ROOTS)) as pool:
        futures = {pool.submit(scan_root, root): root for root in ROOTS}
        for future in as_completed(futures):
            try:
                games = future.result()
            except Exception as e:  # Never let one bad drive kill the scan
                log.warning(f"Scan of {futures[future]} failed: {e}")
                continue
            log.debug(f"{futures[future]}: {len(games)} games")
            found.extend(games)
            if on_root_done:
                on_root_done(games)
    return found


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

        self._index: dict[str, str] = {}
        for g in games:
            for title in (g.name, g.title):
                self._index.setdefault(loose_key(normalize_title(title)), g.normalized_title)
        for g in games:  # A game's own key wins over another game's name
            self._index[loose_key(g.normalized_title)] = g.normalized_title

    def match(self, platform: str, name: str) -> str | None:
        if platform.endswith(" Arcade"):
            name = self._mame.get(name.lower(), name)
        normalized = self._normalize(name)
        title = self._index.get(self._loose(normalized))
        if title is None and normalized in self._merges:
            title = self._index.get(self._loose(self._merges[normalized]))
        return title

    def match_many(self, platform: str, name: str) -> list[str]:
        """Titles for one entry; a folder like "DOOM, DOOM II, Final DOOM" bundles several games."""
        title = self.match(platform, name)
        if title:
            return [title]
        parts = [self.match(platform, part) for part in name.split(", ")]
        return parts if len(parts) > 1 and all(parts) else []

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
