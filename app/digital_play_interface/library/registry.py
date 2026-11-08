"""Central game registry with lazy-loaded caching from library.json."""

import hashlib
import json
import threading
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Ranking:
    """A single ranking entry."""

    source: str
    curr_rank: int
    prev_rank: int | None = None

    @property
    def rank(self) -> int:
        return self.curr_rank

    @property
    def change(self) -> int | None:
        """Rank change (positive = improved, negative = dropped)."""
        if self.prev_rank is None:
            return None
        return self.prev_rank - self.curr_rank


@dataclass
class Game:
    """Game with rankings from multiple sources."""

    id: int
    title: str
    normalized_title: str
    rankings: list[Ranking] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    # Name shown in the UI (games.tsv spelling). `title` stays the identity for saves/prefixes.
    name: str = ""

    def __post_init__(self):
        if not self.name:
            self.name = self.title

    @property
    def live_rankings(self) -> list[Ranking]:
        """Rankings the game is still on (excludes sources it dropped out of, curr_rank == -1).

        `rankings` keeps the dropped ones so the rank table can still show them,
        but they don't count as a source for dots, sorting or filtering.
        """
        return [r for r in self.rankings if r.curr_rank > 0]

    @property
    def source_ids(self) -> set[str]:
        return {r.source for r in self.live_rankings}

    @property
    def source_count(self) -> int:
        return len(self.live_rankings)

    @property
    def best_rank(self) -> int:
        live = self.live_rankings
        if not live:
            return 9999
        return min(r.curr_rank for r in live)

    def get_ranking(self, source_id: str) -> Ranking | None:
        for r in self.rankings:
            if r.source == source_id:
                return r
        return None


MERGED_FILE = Path(__file__).parent / "merge" / "library.json"

_games: list[Game] | None = None
_games_by_title: dict[str, Game] | None = None
_load_lock = threading.Lock()


def _load() -> tuple[list[Game], dict[str, Game]]:
    global _games, _games_by_title

    if _games is not None:
        return _games, _games_by_title

    with _load_lock:
        # Double-check after acquiring lock
        if _games is not None:
            return _games, _games_by_title

        games = []
        games_by_title = {}

        if not MERGED_FILE.exists():
            _games = games
            _games_by_title = games_by_title
            return games, games_by_title

        with open(MERGED_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)

        for normalized_title, entry in data.items():
            display_title = entry.get("display_title", normalized_title)
            collections = entry.get("collections", [])

            rankings = []
            tags = []

            for item in collections:
                if isinstance(item, dict):
                    rankings.append(
                        Ranking(
                            source=item["source"],
                            curr_rank=item["curr_rank"],
                            prev_rank=item.get("prev_rank"),
                        )
                    )
                elif isinstance(item, str):
                    tags.append(item)

            game_id = int(hashlib.md5(normalized_title.encode()).hexdigest()[:8], 16) & 0x7FFFFFFF

            game = Game(
                id=game_id,
                title=display_title,
                normalized_title=normalized_title,
                rankings=rankings,
                tags=tags,
                name=entry.get("name", display_title),
            )
            games.append(game)
            games_by_title[normalized_title] = game

        _games = games
        _games_by_title = games_by_title
        return games, games_by_title


def get_all_games() -> list[Game]:
    games, _ = _load()
    return list(games)


def get_game_by_title(normalized_title: str) -> Game | None:
    _, games_by_title = _load()
    return games_by_title.get(normalized_title)


def reload():
    global _games, _games_by_title
    with _load_lock:
        _games = None
        _games_by_title = None
    _load()
