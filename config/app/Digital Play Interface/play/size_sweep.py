"""Sizes of every game of games.tsv that Download could get, found once and kept for good.

Proton Drive: each game of the content folder that games.tsv has, here or not (one kept here
can be unsynced later). Steam: each sources.tsv "Steam (APPID, account)" Windows game. A torrent: each
game whose sources.tsv Source is an infohash, and the torrents it goes with. One that is
known is never asked again; one that couldn't be found is asked at the next sweep. A sweep runs
when the interface opens and when games.tsv changes (ui.interface.size_sweep), off the UI
thread. Plain Python (no Qt)."""

import logging
import threading
from pathlib import Path
from typing import Callable

from play import proton_sync, qbittorrent, scan, storage
from save import proton_drive

log = logging.getLogger("play.size_sweep")

STEAM_BATCH = 50  # Games asked of one steamcmd
SWEEPING = threading.Event()  # A sweep is running: a size not known yet may still come


def steam_ids(games) -> list[int]:
    """The Steam games Download installs (as StoragePanel.needs_install), each once."""
    return sorted({g.steam_app_id for g in games
                   if g.steam_app_id is not None and g.steam_account and g.system == "Windows"})


def _by_account(games, app_ids: list[int]) -> dict[str, list[int]]:
    """Those Steam games by the sources.tsv account that has them."""
    wanted, accounts = set(app_ids), {}
    for g in games:
        if g.steam_app_id in wanted and g.steam_account and g.steam_app_id not in accounts.get(g.steam_account, []):
            accounts.setdefault(g.steam_account, []).append(g.steam_app_id)
    return {account: sorted(ids) for account, ids in accounts.items()}


def proton_locations(games) -> dict[str, list[Path]]:
    """Each games.tsv game's folders or files in Proton Drive's content folder (normalized title -> paths;
    nothing if Proton Drive isn't ready)."""
    found = scan.Matcher(games).match_all(proton_sync.scan_content())
    return {title: [Path(path) for _, path in locations] for title, locations in found.items()}


def proton_paths(games) -> list[Path]:
    """Every games.tsv game's folder or file in Proton Drive's content folder, each once."""
    return sorted({path for paths in proton_locations(games).values() for path in paths})


def game_sizes(games) -> dict[str, int]:
    """Each game's size as the sweeps found it (normalized title -> bytes), as Download gets it: Proton
    Drive's, else Steam's, else its torrents'; a game none is known of yet is left out. Asks Proton
    Drive's index (scan_content()): off the UI thread."""
    proton = proton_locations(games)
    sizes = {}
    for g in games:
        size = next((s for s in map(proton_sync.cloud_size, proton.get(g.normalized_title, [])) if s is not None), None)
        if size is None and g.steam_app_id is not None and g.steam_account and g.system == "Windows":
            size = storage.STEAM_SIZES.get(str(g.steam_app_id))
        if size is None and g.torrent_hash and not g.windows_only:
            size = qbittorrent.size(qbittorrent.group(g.torrent_hash))
        if size is not None:
            sizes[g.normalized_title] = size
    return sizes


def torrent_hashes(games) -> list[str]:
    """The torrents Download gets (each game's, and those it goes with), each once."""
    return sorted({h for g in games if g.torrent_hash and not g.windows_only for h in qbittorrent.group(g.torrent_hash)})


def missing(games) -> tuple[list[Path] | None, list[int]]:
    """What isn't known yet: Proton Drive paths (None: it isn't ready to ask), Steam ids."""
    proton = None
    if proton_drive.is_ready():
        proton = [p for p in proton_paths(games) if not proton_sync.SIZES.known(str(p))]
    return proton, [i for i in steam_ids(games) if not storage.STEAM_SIZES.known(str(i))]


def sweep(games, on_size: Callable[[], None] = lambda: None,
          stop: Callable[[], bool] = lambda: False) -> bool:
    """Finds the size of each game not known yet, Proton Drive's first (seconds each), then
    Steam's (a few steamcmd: as each game's account, then anonymous for those it didn't answer). on_size: after each size found. Returns whether Proton Drive was
    asked (False: it isn't ready yet, so its games wait for another sweep)."""
    SWEEPING.set()
    try:
        proton, steam = missing(games)
        if proton:
            log.info(f"Finding the size of {len(proton)} game(s) in Proton Drive")
        for path in proton or []:
            if stop():
                return proton is not None
            if proton_sync.fetch_size(path) is not None:
                on_size()
        if steam:
            log.info(f"Finding the size of {len(steam)} Steam game(s)")
        # As the account that has them: only its depots count (a game can list the same files for other
        # packages too), and Steam hides some games' depots from anonymous
        for account, ids in _by_account(games, steam).items():
            owned = storage.fetch_owned_depots(account) if not stop() else None
            for start in range(0, len(ids), STEAM_BATCH):
                if stop():
                    break
                if storage.fetch_steam_sizes(ids[start:start + STEAM_BATCH], account, owned):
                    on_size()
        # Those an account didn't answer (no login kept for it here): anonymously
        rest = [i for i in steam if not storage.STEAM_SIZES.known(str(i))]
        for start in range(0, len(rest), STEAM_BATCH):
            if stop():
                break
            if storage.fetch_steam_sizes(rest[start:start + STEAM_BATCH]):
                on_size()
        torrents = [h for h in torrent_hashes(games) if not qbittorrent.SIZES.known(h)]
        if torrents and not stop():
            log.info(f"Finding the size of {len(torrents)} torrent(s)")
            if qbittorrent.fetch_sizes(torrents):
                on_size()
        return proton is not None
    finally:
        SWEEPING.clear()
