"""Library package - game data loading."""

from .models import Game, Ranking
from .loader import get_all_games, get_game_by_title

__all__ = [
    "Game",
    "Ranking",
    "get_all_games",
    "get_game_by_title",
]
