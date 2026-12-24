"""Which Steam games played online are behind Steam's current version, on this machine.

An online game's servers turn away a copy that isn't up to date, and the interface starts games without the Steam
client, so nothing else updates them. A game counts when it is a Steam game, set to play online (its wifi button,
play/online.py), and the copy it plays here (the first of play.config.get_install_locations()) has a version
(steamcmd's appmanifest) other than Steam's. Steam is asked of a game's current version again once its last answer
is older than the caller's max_age (play.storage.STEAM_BUILDS keeps it, with when), as its account, else
anonymously.

Update brings every copy of the game to Steam's version, not only the one played here (copies()): this machine's
other drives, the other machines' Homes and drives (play.devices, those answering). A machine not answering, a
drive unplugged, is remembered (paths.STEAM_UPDATES_PENDING, this machine's own): once it answers or is plugged in
(here or in another machine), its copies are updated (due(), ui/window.py starts the job).

Blocking (steamcmd, files on drives): off the UI thread (ui/interface/steam_updates.py).
"""

import json
import logging
import os
import tempfile
import threading
from collections import defaultdict
from pathlib import Path

import paths
from play import devices, scan, storage
from play.config import get_install_locations
from play.online import plays_online
from save import proton_drive

log = logging.getLogger("play.steam_updates")

PAGE_MAX_AGE = 10 * 60  # A game's page shown: Steam asked again, unless it was in the last minutes (pages flipped)


def copy_to_play(game) -> Path | None:
    """The copy of a game this machine plays (a folder on one of its drives)."""
    return next((Path(p) for _, p in get_install_locations(game.normalized_title) if Path(p).is_dir()), None)


def behind(games, max_age: float = PAGE_MAX_AGE) -> set[str]:
    """The normalized titles of the games played online whose copy here is behind Steam; Steam asked of those
    whose last answer is older than max_age seconds."""
    candidates = []
    for game in games:
        if not game.steam_app_id or not plays_online(game):
            continue
        copy = copy_to_play(game)
        if copy is not None:
            candidates.append((game, copy))
    stale = defaultdict(list)
    for game, _ in candidates:
        age = storage.STEAM_BUILDS.age(str(game.steam_app_id))
        if age is None or age > max_age:
            stale[game.steam_account].append(game.steam_app_id)
    for account, app_ids in stale.items():
        storage.fetch_steam_builds(app_ids, account)
    found = set()
    for game, copy in candidates:
        current = storage.STEAM_BUILDS.get(str(game.steam_app_id))
        have = storage.installed_build(copy, game.steam_app_id)
        if current and have and have != current:  # (Not "older": a version taken back counts too)
            found.add(game.normalized_title)
    if found:
        log.info(f"Behind Steam, played online: {', '.join(sorted(found))}")
    return found


def _in_cloud(library_copy: Path) -> bool:
    """A copy in a machine's library (its path as this machine names it) that Proton Drive has: every machine
    keeping it gets a change made to it on one. Proton Drive's index unreadable: taken as so (never two
    machines writing it at once)."""
    try:
        return proton_drive.in_cloud(proton_drive.rel(library_copy))
    except proton_drive.ProtonDriveError:
        return True


def place_key(loc: storage.Location) -> str:
    """A place, the same whichever machine names it: a drive by its name (wherever it is plugged in), else
    "home:<host>", a machine's Home."""
    drive = devices.drive_name(loc)
    return drive if drive is not None else f"home:{loc.host or storage.this_host()}"


def _path_key(path: Path) -> str:
    """place_key() of a copy on this machine."""
    return path.relative_to(scan.MNT).parts[0] if path.is_relative_to(scan.MNT) else f"home:{storage.this_host()}"


def _rows(game) -> list[storage.Location]:
    """Every place a game's copies may be in (the storage panel's rows): every machine's, on today's layout."""
    located = get_install_locations(game.normalized_title)
    platform = storage.game_platform(game.system, located)
    if platform is None:
        return []
    here = storage.locations(platform)
    return devices.locations(platform, here) if paths.HOME_IS_PROTON_DRIVE else here


def unreached(game) -> set[str]:
    """The places (place_key()) an update can't reach now: a machine not answering, a drive unplugged."""
    return {place_key(loc) for loc in _rows(game) if loc.holds and not loc.available}


def places(game, only: set[str] | None = None) -> tuple[list[Path], list[tuple["devices.RemoteLocation", Path]]]:
    """Where a game's copies are, from what is known already (nothing read on a drive: the UI thread's, for a
    job's slots): this machine's (its paths), the other machines' answering (their place, its path there).
    only: in those places (place_key()) only."""
    located = get_install_locations(game.normalized_title)
    local = [Path(p) for _, p in located if only is None or _path_key(Path(p)) in only]
    platform = storage.game_platform(game.system, located)
    if not paths.HOME_IS_PROTON_DRIVE or platform is None:  # The layout before: no other machine's place is reachable
        return local, []
    names = {Path(p).name for _, p in located} | {game.name.replace("/", "-")}
    names |= devices.matched_names().get(game.normalized_title, set())
    remote = []
    for loc in devices.locations(platform, storage.locations(platform)):
        if (isinstance(loc, devices.RemoteLocation) and loc.available and loc.holds
                and (only is None or place_key(loc) in only)):
            name = next((n for n in sorted(names) if loc.size(n) is not None), None)
            if name is not None:
                remote.append((loc, loc.path / name))
    return local, remote


def copies(game, only: set[str] | None = None, cloud: bool = True) -> tuple[
        list[Path], list[tuple["devices.RemoteLocation", Path]], bool]:
    """The copies of a Steam game Update brings to Steam's version (places(); blocking): this machine's that
    steamcmd installed (an appmanifest: a copy without one would be downloaded whole again; another machine's
    is looked at there, play/remote.py). A copy in the library that Proton Drive has is updated on one machine
    only, the first that keeps it (this one first): Proton Drive takes the change to the others, and two of
    them writing it at once would clash; cloud False: none (one was updated already). And whether one is."""
    here, there = places(game, only)
    cloud_done = False
    local = []
    for copy in here:
        if not copy.is_dir() or storage.installed_build(copy, game.steam_app_id) is None:
            continue
        if paths.HOME_IS_PROTON_DRIVE and copy.is_relative_to(paths.CLOUD_CONTENT) and _in_cloud(copy):
            if cloud_done or not cloud:
                continue
            cloud_done = True
        local.append(copy)
    remote = []
    for loc, path in there:
        if loc.drive is None and _in_cloud(paths.CLOUD_CONTENT / loc.platform / path.name):
            if cloud_done or not cloud:
                continue  # Kept by a machine updated already: Proton Drive brings it there
            cloud_done = True
        remote.append((loc, path))
    return local, remote, cloud_done


# --- The places an update missed (paths.STEAM_UPDATES_PENDING): {title: {"places": [...], "cloud": bool}} ---
# cloud: the library's copy Proton Drive has is still to update (no machine keeping it answered)

_pending_lock = threading.Lock()
_pending: dict[str, dict] | None = None


def _load() -> dict[str, dict]:
    global _pending
    if _pending is None:
        try:
            data = json.loads(paths.STEAM_UPDATES_PENDING.read_text())
            _pending = {str(t): {"places": [str(p) for p in e["places"]], "cloud": bool(e.get("cloud"))}
                        for t, e in data.items()}
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            _pending = {}
    return _pending


def _save():
    try:
        target = paths.STEAM_UPDATES_PENDING
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(dict(sorted(_load().items())), f, indent=1, ensure_ascii=False)
        os.replace(tmp, target)
    except OSError as e:
        log.warning(f"Couldn't keep the Steam updates still to do: {e}")


def pending() -> dict[str, dict]:
    """The games with an update some place missed (a copy of the list)."""
    with _pending_lock:
        return {t: {"places": list(e["places"]), "cloud": e["cloud"]} for t, e in _load().items()}


def remember(title: str, missed: set[str], cloud: bool):
    """An update of the game done everywhere it could be: those places missed it (all it missed: what an earlier
    one missed was reached now, or is among them)."""
    with _pending_lock:
        entries = _load()
        if missed:
            entries[title] = {"places": sorted(missed), "cloud": cloud}
            log.info(f"{title}: updated once {', '.join(sorted(missed))} can be reached")
        elif entries.pop(title, None) is None:
            return
        _save()


def reached(title: str, done: set[str], cloud_updated: bool):
    """Those places of a game's missed update are seen to (updated, or holding no copy of it)."""
    with _pending_lock:
        entries = _load()
        entry = entries.get(title)
        if entry is None:
            return
        entry["places"] = [p for p in entry["places"] if p not in done]
        entry["cloud"] = entry["cloud"] and not cloud_updated
        if not entry["places"]:
            del entries[title]
        _save()


def due(game) -> set[str]:
    """The places that missed the game's update, reachable now, that have a copy of it (places(): from what is
    known, no drive read): its update there is to start. Those reachable without one are seen to (reached())."""
    entry = pending().get(game.normalized_title)
    if entry is None:
        return set()
    reachable = {place_key(loc) for loc in _rows(game) if loc.holds and loc.available} & set(entry["places"])
    if not reachable:
        return set()
    local, remote = places(game, reachable)
    holding = {_path_key(p) for p in local} | {place_key(loc) for loc, _ in remote}
    if reachable - holding:
        reached(game.normalized_title, reachable - holding, False)
    return holding
