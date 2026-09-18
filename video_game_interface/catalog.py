"""Load the display-only game catalog from ``list.tsv``."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path


COLUMNS = ("Game", "Date", "Steam ID", "Steam Size")


@dataclass(frozen=True, slots=True)
class Game:
    """One row in the game catalog.

    The values intentionally stay as strings.  This catalog is currently a
    display source, so the UI should show exactly what the TSV contains.
    """

    title: str
    date: str
    steam_id: str
    steam_size: str

    def values(self) -> tuple[str, str, str, str]:
        return (self.title, self.date, self.steam_id, self.steam_size)


def load_games(path: str | Path) -> tuple[Game, ...]:
    """Load games from a TSV with exactly the current four columns.

    Failing on unexpected columns is deliberate: removed catalog fields should
    not silently reappear in the new interface.
    """

    catalog_path = Path(path)
    with catalog_path.open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, delimiter="\t")
        header = next(reader, None)
        if header != list(COLUMNS):
            actual = tuple(header or ())
            raise ValueError(
                f"{catalog_path} must have columns {COLUMNS!r}; got {actual!r}"
            )

        games: list[Game] = []
        for line_number, row in enumerate(reader, start=2):
            if len(row) != len(COLUMNS):
                raise ValueError(
                    f"{catalog_path}:{line_number} has {len(row)} columns; "
                    f"expected {len(COLUMNS)}"
                )
            if not row[0].strip():
                raise ValueError(f"{catalog_path}:{line_number} has no game name")
            games.append(Game(*row))

    return tuple(games)
