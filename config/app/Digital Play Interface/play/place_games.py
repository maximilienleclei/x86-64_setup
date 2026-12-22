"""What a place (a machine's Home or a drive: a row of the storage panel) has of the game list, every
platform's, the largest first.

This machine's: as last scanned (play.config), their sizes the ones known (play.devices.sizes_here(), for
worker threads: a game not measured yet is). Another machine's: as it last said (play.devices).
What isn't in the game list (a BIOS beside its games) isn't listed: it can't be deleted from there.
Standard library only (no Qt)."""

from dataclasses import dataclass, replace
from pathlib import Path

from library import Game
from play import config, devices, launchers, storage


@dataclass(frozen=True)
class PlaceGame:
    """A game's folder or file there (several games: a bundle like "DOOM, DOOM II, Final DOOM")."""
    games: tuple[Game, ...]
    path: Path  # On its machine
    size: int | None = None  # With what goes with it (play.storage.companions()); None: not known yet

    @property
    def name(self) -> str:
        return ", ".join(g.name for g in self.games)


def largest_first(entries: list[PlaceGame]) -> list[PlaceGame]:
    """By size (one not known yet: last), then name."""
    return sorted(entries, key=lambda e: (e.size is None, -(e.size or 0), e.name.lower()))


def games_in(loc: storage.Location) -> list[PlaceGame]:
    """The games there. Instant; this machine's have no size yet (measured())."""
    if isinstance(loc, devices.RemoteLocation):
        found = devices.entries_in(loc)
    else:
        found = [(titles, path, None) for path, titles in config.games_under(loc.root).items()]
    known = devices.games_by_title()
    entries = []
    for titles, path, size in found:
        games = tuple(known[t] for t in titles if t in known)
        if games:
            entries.append(PlaceGame(games, path, size))
    return largest_first(entries)


def with_sizes(entries: list[PlaceGame], sizes: dict[Path, int]) -> list[PlaceGame]:
    return largest_first([replace(e, size=sizes.get(e.path, e.size)) for e in entries])


def measured(root: Path, entries: list[PlaceGame]) -> dict[Path, int]:
    """The size of each of this machine's games under root, with its companions. Blocking.
    One its publisher's launcher installs is measured every time: its folder is there before the game is."""
    parts = {e.path: [e.path, *storage.companions(e.path)] for e in entries}
    again = {e.path for e in entries if any(launchers.of(g.source) for g in e.games)}
    sizes = devices.sizes_here(root, [p for paths in parts.values() for p in paths], again)
    return {path: sum(sizes[p] for p in paths) for path, paths in parts.items()}
