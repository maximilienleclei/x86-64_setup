"""Game launching - exec's into the game, replacing the launcher process."""

from play.config import get_config
from play.launch import launch


def launch_game(normalized_title: str) -> str | None:
    """Attempt to launch a game. Returns error message on failure, doesn't return on success."""
    config = get_config(normalized_title)
    if not config:
        return "Game not configured"

    try:
        config.get_command()  # Validate before exec
    except ValueError as e:
        return str(e)

    launch(normalized_title)
    return "Failed to exec into game"
