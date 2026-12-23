"""Which Steam games played online are behind Steam's current version, on this machine.

An online game's servers turn away a copy that isn't up to date, and the interface starts games without the Steam
client, so nothing else updates them. A game counts when it is a Steam game, set to play online (its wifi button,
play/online.py), and the copy it plays here (the first of play.config.get_install_locations()) has a version
(steamcmd's appmanifest) other than Steam's. Steam is asked of a game's current version at most once every
CHECK_EVERY (play.storage.STEAM_BUILDS keeps it, with when), as its account, else anonymously.

Blocking (steamcmd, files on drives): off the UI thread (ui/interface/steam_updates.py).
"""

import logging
from collections import defaultdict
from pathlib import Path

from play import storage
from play.config import get_install_locations
from play.online import plays_online

log = logging.getLogger("play.steam_updates")

CHECK_EVERY = 24 * 3600


def copy_to_play(game) -> Path | None:
    """The copy of a game this machine plays (a folder on one of its drives)."""
    return next((Path(p) for _, p in get_install_locations(game.normalized_title) if Path(p).is_dir()), None)


def behind(games) -> set[str]:
    """The normalized titles of the games played online whose copy here is behind Steam."""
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
        if age is None or age > CHECK_EVERY:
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
