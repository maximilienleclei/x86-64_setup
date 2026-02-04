"""Library package - game data loading."""

from .registry import Game, Ranking, get_all_games, get_game_by_title

__all__ = [
    "Game",
    "Ranking",
    "get_all_games",
    "get_game_by_title",
]
