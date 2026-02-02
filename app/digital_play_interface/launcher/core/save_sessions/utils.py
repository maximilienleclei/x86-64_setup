"""Utility functions for save sessions."""

import socket
import uuid
from pathlib import Path

from ..data.launcher_config import get_config_dir


def sanitize_game_title(title: str) -> str:
    """Sanitize a game title for use as a folder name."""
    invalid_chars = [':', '/', '\\', '?', '*', '"', '<', '>', '|']
    result = title
    for char in invalid_chars:
        result = result.replace(char, '_')
    return result


def get_machine_id() -> str:
    """Get a persistent machine identifier."""
    machine_id_file = Path("/etc/machine-id")
    if machine_id_file.exists():
        try:
            return machine_id_file.read_text().strip()
        except OSError:
            pass

    config_dir = get_config_dir()
    local_id_file = config_dir / "machine_id"

    if local_id_file.exists():
        return local_id_file.read_text().strip()

    new_id = str(uuid.uuid4())
    local_id_file.write_text(new_id)
    return new_id


def get_machine_name() -> str:
    """Get human-readable machine name (hostname)."""
    return socket.gethostname()
