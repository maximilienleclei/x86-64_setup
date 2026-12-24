"""Which Steam games played online are behind Steam's current version, on this machine.

An online game's servers turn away a copy that isn't up to date, and the interface starts games without the Steam
client, so nothing else updates them. A game counts when it is a Steam game, set to play online (its wifi button,
play/online.py), and the copy it plays here (the first of play.config.get_install_locations()) has a version
(steamcmd's appmanifest) other than Steam's. Steam is asked of a game's current version again once its last answer
is older than the caller's max_age (play.storage.STEAM_BUILDS keeps it, with when), as its account, else
anonymously.

Update brings every copy of the game to Steam's version, not only the one played here (copies()): this machine's
other drives, the other machines' Homes and drives (play.devices, those answering). It also leaves a request for
every machine (play/steam_catchup.py): each one's own service brings its copies to that build whenever it is on, its
drives plugged in, the interface open there or not: a machine off, a drive unplugged, catch up once back.

Blocking (steamcmd, files on drives): off the UI thread (ui/interface/steam_updates.py).
"""

import logging
from collections import defaultdict
from pathlib import Path

import paths
from play import devices, storage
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


def folder_names(game) -> set[str]:
    """The names the game's folder has: its copies here, as Download names it, on the other machines."""
    names = {Path(p).name for _, p in get_install_locations(game.normalized_title)} | {game.name.replace("/", "-")}
    return names | devices.matched_names().get(game.normalized_title, set())


def places(game) -> tuple[list[Path], list[tuple["devices.RemoteLocation", Path]]]:
    """Where a game's copies are, from what is known already (nothing read on a drive: the UI thread's, for a
    job's slots): this machine's (its paths), the other machines' answering (their place, its path there)."""
    located = get_install_locations(game.normalized_title)
    local = [Path(p) for _, p in located]
    platform = storage.game_platform(game.system, located)
    if not paths.HOME_IS_PROTON_DRIVE or platform is None:  # The layout before: no other machine's place is reachable
        return local, []
    names = folder_names(game)
    remote = []
    for loc in devices.locations(platform, storage.locations(platform)):
        if isinstance(loc, devices.RemoteLocation) and loc.available and loc.holds:
            name = next((n for n in sorted(names) if loc.size(n) is not None), None)
            if name is not None:
                remote.append((loc, loc.path / name))
    return local, remote


def copies(game) -> tuple[list[Path], list[tuple["devices.RemoteLocation", Path]], object]:
    """The copies of a Steam game Update brings to Steam's version (places(); blocking): this machine's that
    steamcmd installed (an appmanifest: a copy without one would be downloaded whole again; another machine's
    is looked at there, play/remote.py). A copy in the library that Proton Drive has is updated on one machine
    only, the first that keeps it (this one first): Proton Drive takes the change to the others, and two of
    them writing it at once would clash. Last, that one (a path here, or (place, path) there; None: none)."""
    here, there = places(game)
    cloud = None
    local = []
    for copy in here:
        if not copy.is_dir() or storage.installed_build(copy, game.steam_app_id) is None:
            continue
        if paths.HOME_IS_PROTON_DRIVE and copy.is_relative_to(paths.CLOUD_CONTENT) and _in_cloud(copy):
            if cloud is not None:
                continue
            cloud = copy
        local.append(copy)
    remote = []
    for loc, path in there:
        if loc.drive is None and _in_cloud(paths.CLOUD_CONTENT / loc.platform / path.name):
            if cloud is not None:
                continue  # Kept by a machine updated already: Proton Drive brings it there
            cloud = (loc, path)
        remote.append((loc, path))
    return local, remote, cloud
