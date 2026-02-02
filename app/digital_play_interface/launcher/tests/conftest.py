"""Shared pytest fixtures for save session tests."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest

from launcher.core.save_sessions import (
    SessionManager,
    SaveSession,
    SessionTree,
    CurrentSessionInfo,
    sanitize_game_title,
)


@pytest.fixture
def tmp_backup_path(tmp_path: Path) -> Path:
    """Create a temporary backup directory for tests."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True)
    return backup_dir


@pytest.fixture
def mock_config(tmp_backup_path: Path) -> MagicMock:
    """Create a mock Config with backup path pointing to temp dir."""
    config = MagicMock()
    config.ludusavi_backup_path = str(tmp_backup_path)
    return config


@pytest.fixture
def mock_machine_name():
    """Patch socket.gethostname() to return 'desktop'."""
    with patch("launcher.core.save_sessions.get_machine_name", return_value="desktop"):
        yield "desktop"


@pytest.fixture
def mock_machine_id():
    """Patch get_machine_id() to return a fixed ID."""
    with patch("launcher.core.save_sessions.get_machine_id", return_value="desktop-id"):
        yield "desktop-id"


@pytest.fixture
def session_manager(mock_config, mock_machine_name, mock_machine_id) -> SessionManager:
    """Create a SessionManager instance using mocked config."""
    manager = SessionManager(config=mock_config)
    # Force the cached machine name/id to use our mocked values
    manager._machine_name = mock_machine_name
    manager._machine_id = mock_machine_id
    return manager


def create_session(
    session_id: str,
    machine_name: str,
    parent_session_id: str | None = None,
    timestamp: datetime | None = None,
    is_synced: bool = True,
) -> SaveSession:
    """Create a SaveSession with the given parameters."""
    if timestamp is None:
        timestamp = datetime.now()
    return SaveSession(
        session_id=session_id,
        parent_session_id=parent_session_id,
        machine_id=f"{machine_name}-id",
        machine_name=machine_name,
        timestamp=timestamp.isoformat(),
        is_synced=is_synced,
    )


def create_session_files(
    backup_path: Path,
    game_title: str,
    hostname: str,
    session_id: str,
    parent_session_id: str | None = None,
    timestamp: datetime | None = None,
    last_synced_session_id: str | None = None,
    additional_sessions: list[SaveSession] | None = None,
) -> SaveSession:
    """Create current_<hostname>.json and history_<hostname>.json for a machine.

    Args:
        backup_path: The root backup directory
        game_title: The game title (will be sanitized for folder name)
        hostname: The hostname for the session files
        session_id: The session ID to use
        parent_session_id: Optional parent session ID
        timestamp: Optional timestamp (defaults to now)
        last_synced_session_id: Optional last synced session ID
        additional_sessions: Additional sessions to include in history

    Returns:
        The created SaveSession
    """
    if timestamp is None:
        timestamp = datetime.now()

    # Create game backup folder
    game_folder = backup_path / sanitize_game_title(game_title)
    game_folder.mkdir(parents=True, exist_ok=True)

    # Create sessions directory
    sessions_dir = game_folder / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)

    # Create session folder (simulate backup files exist)
    session_folder = sessions_dir / session_id
    session_folder.mkdir(parents=True, exist_ok=True)
    # Create a dummy file to simulate backup data
    (session_folder / "drive-0").mkdir(exist_ok=True)
    (session_folder / "drive-0" / "save.dat").write_text("dummy save data")

    # Create the session object
    session = create_session(
        session_id=session_id,
        machine_name=hostname,
        parent_session_id=parent_session_id,
        timestamp=timestamp,
        is_synced=True,
    )

    # Build sessions dict
    sessions_dict = {session_id: session.to_dict()}

    # Add additional sessions if provided
    if additional_sessions:
        for s in additional_sessions:
            sessions_dict[s.session_id] = s.to_dict()
            # Create session folder
            s_folder = sessions_dir / s.session_id
            s_folder.mkdir(parents=True, exist_ok=True)
            (s_folder / "drive-0").mkdir(exist_ok=True)
            (s_folder / "drive-0" / "save.dat").write_text("dummy save data")

    # Create history file
    history_data = {
        "game_title": game_title,
        "sessions": sessions_dict,
        "archived_branches": [],
    }
    history_file = game_folder / f"history_{hostname}.json"
    with open(history_file, "w") as f:
        json.dump(history_data, f, indent=2)

    # Create current session file
    current_data = {
        "current_session_id": session_id,
        "last_synced_session_id": last_synced_session_id,
    }
    current_file = game_folder / f"current_{hostname}.json"
    with open(current_file, "w") as f:
        json.dump(current_data, f, indent=2)

    return session


def create_dirty_flag(backup_path: Path, game_title: str, hostname: str) -> Path:
    """Create a needs_backup flag file for a game.

    Returns the path to the flag file.
    """
    game_folder = backup_path / sanitize_game_title(game_title)
    game_folder.mkdir(parents=True, exist_ok=True)
    flag_path = game_folder / f"needs_backup_{hostname}.flag"
    flag_path.touch()
    return flag_path
