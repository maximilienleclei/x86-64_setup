"""Game launching - exec's into the game, replacing the launcher process."""

from play.config import get_config
from play.launch import launch


def launch_game(normalized_title: str, command: str | None = None) -> str | None:
    """Attempt to launch a game (by its launch config, or the given command, e.g.
    an emulator's). Returns error message on failure, doesn't return on success."""
    if command is not None:
        launch(normalized_title, command)
        return "Failed to exec into game"

    config = get_config(normalized_title)
    if not config:
        return "Game not configured"

    try:
        config.get_command()  # Validate before exec
    except ValueError as e:
        return str(e)

    launch(normalized_title)
    return "Failed to exec into game"
