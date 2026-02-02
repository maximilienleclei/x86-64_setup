"""Unit tests for save session sync state detection.

These tests mirror the manual test cases from SAVE_SYNC_TESTS.md.
"""

from datetime import datetime, timedelta
from pathlib import Path

import pytest

from launcher.core.save_sessions import (
    SessionManager,
    SyncState,
    sanitize_game_title,
)
from .conftest import create_session, create_session_files, create_dirty_flag


class TestSyncState:
    """Tests for SessionManager.get_sync_state()."""

    def test_no_backup_exists(self, session_manager: SessionManager, tmp_backup_path: Path):
        """Test 1: No backup exists → NO_BACKUP.

        When there is no backup folder for a game, get_sync_state should
        return NO_BACKUP.
        """
        game = "Test Game"
        # No files created - empty backup path

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.NO_BACKUP
        assert conflict_info is None

    def test_synced_state(self, session_manager: SessionManager, tmp_backup_path: Path):
        """Test 2: Synced state → SYNCED.

        When this machine has the only session and no dirty flag,
        get_sync_state should return SYNCED.
        """
        game = "Test Game"

        # Desktop has a session, no other machines
        create_session_files(
            tmp_backup_path,
            game,
            hostname="desktop",
            session_id="session-1",
        )

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.SYNCED
        assert conflict_info is None

    def test_backup_ahead(self, session_manager: SessionManager, tmp_backup_path: Path):
        """Test 3: Another machine has a newer session → BACKUP_AHEAD.

        When another machine (laptop) has a session that builds on our
        session, we should restore from the backup.
        """
        game = "Test Game"
        now = datetime.now()
        hour_ago = now - timedelta(hours=1)

        # Desktop has an older session
        desktop_session = create_session(
            session_id="desktop-session",
            machine_name="desktop",
            parent_session_id=None,
            timestamp=hour_ago,
        )
        create_session_files(
            tmp_backup_path,
            game,
            hostname="desktop",
            session_id="desktop-session",
            timestamp=hour_ago,
        )

        # Laptop has a newer session that builds on desktop's
        create_session_files(
            tmp_backup_path,
            game,
            hostname="laptop",
            session_id="laptop-session",
            parent_session_id="desktop-session",
            timestamp=now,
            last_synced_session_id="desktop-session",
            additional_sessions=[desktop_session],
        )

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.BACKUP_AHEAD
        assert conflict_info is None

    def test_local_ahead_dirty_flag(self, session_manager: SessionManager, tmp_backup_path: Path):
        """Test 4: Local has unsaved changes (dirty flag) → LOCAL_AHEAD.

        When the needs_backup flag exists for this machine, it means the
        game was played but not yet backed up.
        """
        game = "Test Game"

        # Desktop has a session
        create_session_files(
            tmp_backup_path,
            game,
            hostname="desktop",
            session_id="session-1",
        )

        # Create the dirty flag - simulates game was played but not backed up
        create_dirty_flag(tmp_backup_path, game, hostname="desktop")

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.LOCAL_AHEAD
        assert conflict_info is None

    def test_conflict_dirty_flag_plus_backup_ahead(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """Test 5: Local played + backup ahead → CONFLICT.

        When the local machine has played (dirty flag) AND the backup is
        also ahead, we have a conflict.
        """
        game = "Test Game"
        now = datetime.now()
        hour_ago = now - timedelta(hours=1)

        # Desktop has an older session
        desktop_session = create_session(
            session_id="desktop-session",
            machine_name="desktop",
            parent_session_id=None,
            timestamp=hour_ago,
        )
        create_session_files(
            tmp_backup_path,
            game,
            hostname="desktop",
            session_id="desktop-session",
            timestamp=hour_ago,
        )

        # Laptop has a newer session that builds on desktop's
        create_session_files(
            tmp_backup_path,
            game,
            hostname="laptop",
            session_id="laptop-session",
            parent_session_id="desktop-session",
            timestamp=now,
            last_synced_session_id="desktop-session",
            additional_sessions=[desktop_session],
        )

        # Create the dirty flag - local was played while backup is also ahead
        create_dirty_flag(tmp_backup_path, game, hostname="desktop")

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.CONFLICT
        # Note: conflict_info is None because the conflict is detected
        # via dirty flag + backup ahead, not via diverged branches
        assert conflict_info is None

    def test_conflict_diverged_branches(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """Test 6: Session conflict (diverged branches) → CONFLICT.

        When both machines have sessions that branch from a common parent
        (neither is ancestor of the other), we have a conflict.
        """
        game = "Test Game"
        now = datetime.now()
        hour_ago = now - timedelta(hours=1)
        two_hours_ago = now - timedelta(hours=2)

        # Create shared parent session
        parent_session = create_session(
            session_id="parent-session",
            machine_name="shared",
            parent_session_id=None,
            timestamp=two_hours_ago,
        )

        # Desktop has a session branching from parent
        create_session_files(
            tmp_backup_path,
            game,
            hostname="desktop",
            session_id="desktop-session",
            parent_session_id="parent-session",
            timestamp=hour_ago,
            last_synced_session_id="parent-session",
            additional_sessions=[parent_session],
        )

        # Laptop has a session also branching from parent (diverged)
        create_session_files(
            tmp_backup_path,
            game,
            hostname="laptop",
            session_id="laptop-session",
            parent_session_id="parent-session",
            timestamp=now,
            last_synced_session_id="parent-session",
            additional_sessions=[parent_session],
        )

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.CONFLICT
        assert conflict_info is not None
        assert conflict_info.local_session.session_id == "desktop-session"
        assert conflict_info.backup_session.session_id == "laptop-session"
        assert conflict_info.common_ancestor_id == "parent-session"


class TestDirtyFlagMethods:
    """Tests for dirty flag (needs_backup) methods."""

    def test_set_needs_backup_creates_flag(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """Test 9: Game launch creates flag.

        Calling set_needs_backup should create the needs_backup flag file.
        """
        game = "Test Game"

        # Flag should not exist initially
        assert not session_manager.needs_backup(game)

        # Set the flag (simulates game launch)
        session_manager.set_needs_backup(game)

        # Flag should now exist
        assert session_manager.needs_backup(game)

        # Verify the file exists on disk
        game_folder = tmp_backup_path / sanitize_game_title(game)
        flag_path = game_folder / "needs_backup_desktop.flag"
        assert flag_path.exists()

    def test_clear_needs_backup_removes_flag(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """Test 10: Game exit clears flag.

        Calling clear_needs_backup should remove the needs_backup flag file.
        """
        game = "Test Game"

        # Create the flag
        session_manager.set_needs_backup(game)
        assert session_manager.needs_backup(game)

        # Clear the flag (simulates successful backup after game exit)
        session_manager.clear_needs_backup(game)

        # Flag should no longer exist
        assert not session_manager.needs_backup(game)

        # Verify the file is removed from disk
        game_folder = tmp_backup_path / sanitize_game_title(game)
        flag_path = game_folder / "needs_backup_desktop.flag"
        assert not flag_path.exists()

    def test_needs_backup_returns_false_when_no_flag(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """needs_backup should return False when no flag exists."""
        game = "Test Game"

        assert not session_manager.needs_backup(game)

    def test_clear_needs_backup_is_idempotent(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """clear_needs_backup should not raise when flag doesn't exist."""
        game = "Test Game"

        # Should not raise when clearing a non-existent flag
        session_manager.clear_needs_backup(game)
        assert not session_manager.needs_backup(game)


class TestSyncStateEdgeCases:
    """Additional edge case tests for get_sync_state."""

    def test_empty_backup_folder_no_backup(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """Empty backup folder should return NO_BACKUP."""
        game = "Test Game"

        # Create empty game folder
        game_folder = tmp_backup_path / sanitize_game_title(game)
        game_folder.mkdir(parents=True)

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.NO_BACKUP
        assert conflict_info is None

    def test_legacy_backup_without_session_tracking(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """Legacy backup (no session files) should return SYNCED."""
        game = "Test Game"

        # Create game folder with backup data but no session files
        game_folder = tmp_backup_path / sanitize_game_title(game)
        game_folder.mkdir(parents=True)
        (game_folder / "drive-0").mkdir()
        (game_folder / "drive-0" / "save.dat").write_text("save data")

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.SYNCED
        assert conflict_info is None

    def test_legacy_backup_with_dirty_flag(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """Legacy backup with dirty flag should return LOCAL_AHEAD."""
        game = "Test Game"

        # Create game folder with backup data but no session files
        game_folder = tmp_backup_path / sanitize_game_title(game)
        game_folder.mkdir(parents=True)
        (game_folder / "drive-0").mkdir()
        (game_folder / "drive-0" / "save.dat").write_text("save data")

        # Create dirty flag
        create_dirty_flag(tmp_backup_path, game, hostname="desktop")

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.LOCAL_AHEAD
        assert conflict_info is None

    def test_no_local_session_with_backup_ahead(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """No local session but backup exists → BACKUP_AHEAD."""
        game = "Test Game"

        # Only laptop has a session, desktop has none
        create_session_files(
            tmp_backup_path,
            game,
            hostname="laptop",
            session_id="laptop-session",
        )

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.BACKUP_AHEAD
        assert conflict_info is None

    def test_same_session_on_both_machines(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """Same session ID on both machines → SYNCED."""
        game = "Test Game"

        # Both machines point to the same session
        session = create_session(
            session_id="shared-session",
            machine_name="desktop",
        )
        create_session_files(
            tmp_backup_path,
            game,
            hostname="desktop",
            session_id="shared-session",
        )
        create_session_files(
            tmp_backup_path,
            game,
            hostname="laptop",
            session_id="shared-session",
            additional_sessions=[session],
        )

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.SYNCED
        assert conflict_info is None

    def test_local_is_ahead_of_backup(
        self, session_manager: SessionManager, tmp_backup_path: Path
    ):
        """Local session is child of backup → SYNCED (local ahead, backup ancestor)."""
        game = "Test Game"
        now = datetime.now()
        hour_ago = now - timedelta(hours=1)

        # Laptop has an older session
        laptop_session = create_session(
            session_id="laptop-session",
            machine_name="laptop",
            parent_session_id=None,
            timestamp=hour_ago,
        )
        create_session_files(
            tmp_backup_path,
            game,
            hostname="laptop",
            session_id="laptop-session",
            timestamp=hour_ago,
        )

        # Desktop has a newer session that builds on laptop's
        create_session_files(
            tmp_backup_path,
            game,
            hostname="desktop",
            session_id="desktop-session",
            parent_session_id="laptop-session",
            timestamp=now,
            last_synced_session_id="laptop-session",
            additional_sessions=[laptop_session],
        )

        state, conflict_info = session_manager.get_sync_state(game)

        assert state == SyncState.SYNCED
        assert conflict_info is None


class TestSanitizeGameTitle:
    """Tests for the sanitize_game_title function."""

    def test_colon_replaced(self):
        """Colons should be replaced with underscores."""
        assert sanitize_game_title("The Witcher 3: Wild Hunt") == "The Witcher 3_ Wild Hunt"

    def test_multiple_invalid_chars(self):
        """All invalid characters should be replaced."""
        assert sanitize_game_title('Game: "Test" <1>') == "Game_ _Test_ _1_"

    def test_clean_title_unchanged(self):
        """Clean titles should remain unchanged."""
        assert sanitize_game_title("Portal 2") == "Portal 2"
