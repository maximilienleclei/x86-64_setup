"""Load games from merged_collections.json."""

import json
from pathlib import Path

from .models import Game, Ranking

MERGED_FILE = Path(__file__).parent / "merge" / "merged_collections.json"

_games: list[Game] | None = None
_games_by_title: dict[str, Game] | None = None


def _load() -> tuple[list[Game], dict[str, Game]]:
    global _games, _games_by_title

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

        game_id = hash(normalized_title) & 0x7FFFFFFF

        game = Game(
            id=game_id,
            title=display_title,
            normalized_title=normalized_title,
            rankings=rankings,
            tags=tags,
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
    _games = None
    _games_by_title = None
    _load()
