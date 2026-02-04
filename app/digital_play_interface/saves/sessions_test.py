"""Unit tests for save session sync state detection."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from .sessions import (
    SaveSession,
    SessionStorage,
    SyncAnalyzer,
    SyncState,
)
from .ludusavi import sanitize_game_title


# === Fixtures ===


@pytest.fixture
def tmp_backup_path(tmp_path: Path) -> Path:
    """Create a temporary backup directory for tests."""
    backup_dir = tmp_path / "backups"
    backup_dir.mkdir(parents=True)
    return backup_dir


@pytest.fixture
def storage(tmp_backup_path: Path) -> SessionStorage:
    """Create a SessionStorage instance."""
    return SessionStorage(backup_base_path=tmp_backup_path, machine_name="desktop")


@pytest.fixture
def analyzer(storage: SessionStorage) -> SyncAnalyzer:
    """Create a SyncAnalyzer instance."""
    return SyncAnalyzer(storage=storage, machine_name="desktop")


# === Helpers ===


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
    """Create current_<hostname>.json and history_<hostname>.json for a machine."""
    if timestamp is None:
        timestamp = datetime.now()

    game_folder = backup_path / sanitize_game_title(game_title)
    game_folder.mkdir(parents=True, exist_ok=True)

    sessions_dir = game_folder / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)

    session_folder = sessions_dir / session_id
    session_folder.mkdir(parents=True, exist_ok=True)
    (session_folder / "drive-0").mkdir(exist_ok=True)
    (session_folder / "drive-0" / "save.dat").write_text("dummy save data")

    session = create_session(
        session_id=session_id,
        machine_name=hostname,
        parent_session_id=parent_session_id,
        timestamp=timestamp,
        is_synced=True,
    )

    sessions_dict = {session_id: session.to_dict()}

    if additional_sessions:
        for s in additional_sessions:
            sessions_dict[s.session_id] = s.to_dict()
            s_folder = sessions_dir / s.session_id
            s_folder.mkdir(parents=True, exist_ok=True)
            (s_folder / "drive-0").mkdir(exist_ok=True)
            (s_folder / "drive-0" / "save.dat").write_text("dummy save data")

    history_data = {
        "game_title": game_title,
        "sessions": sessions_dict,
        "archived_branches": [],
    }
    history_file = game_folder / f"history_{hostname}.json"
    with open(history_file, "w") as f:
        json.dump(history_data, f, indent=2)

    current_data = {
        "current_session_id": session_id,
        "last_synced_session_id": last_synced_session_id,
    }
    current_file = game_folder / f"current_{hostname}.json"
    with open(current_file, "w") as f:
        json.dump(current_data, f, indent=2)

    return session


# === Tests ===


class TestSyncState:
    """Tests for SyncAnalyzer.get_sync_state()."""

    def test_no_backup_exists(self, analyzer: SyncAnalyzer, tmp_backup_path: Path):
        """No backup exists -> NO_BACKUP."""
        game = "Test Game"

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=False)

        assert state == SyncState.NO_BACKUP
        assert conflict_info is None

    def test_no_backup_with_local_changes(self, analyzer: SyncAnalyzer, tmp_backup_path: Path):
        """No backup but local changes -> LOCAL_AHEAD."""
        game = "Test Game"

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=True)

        assert state == SyncState.LOCAL_AHEAD
        assert conflict_info is None

    def test_synced_state(self, analyzer: SyncAnalyzer, tmp_backup_path: Path):
        """This machine has the only session, no local changes -> SYNCED."""
        game = "Test Game"

        create_session_files(
            tmp_backup_path,
            game,
            hostname="desktop",
            session_id="session-1",
        )

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=False)

        assert state == SyncState.SYNCED
        assert conflict_info is None

    def test_local_ahead_with_changes(self, analyzer: SyncAnalyzer, tmp_backup_path: Path):
        """This machine has session + local changes -> LOCAL_AHEAD."""
        game = "Test Game"

        create_session_files(
            tmp_backup_path,
            game,
            hostname="desktop",
            session_id="session-1",
        )

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=True)

        assert state == SyncState.LOCAL_AHEAD
        assert conflict_info is None

    def test_backup_ahead(self, analyzer: SyncAnalyzer, tmp_backup_path: Path):
        """Another machine has a newer session -> BACKUP_AHEAD."""
        game = "Test Game"
        now = datetime.now()
        hour_ago = now - timedelta(hours=1)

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

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=False)

        assert state == SyncState.BACKUP_AHEAD
        assert conflict_info is None

    def test_conflict_local_changes_plus_backup_ahead(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        """Local changes + backup ahead -> CONFLICT."""
        game = "Test Game"
        now = datetime.now()
        hour_ago = now - timedelta(hours=1)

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

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=True)

        assert state == SyncState.CONFLICT
        assert conflict_info is None

    def test_conflict_diverged_branches(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        """Session conflict (diverged branches) -> CONFLICT."""
        game = "Test Game"
        now = datetime.now()
        hour_ago = now - timedelta(hours=1)
        two_hours_ago = now - timedelta(hours=2)

        parent_session = create_session(
            session_id="parent-session",
            machine_name="shared",
            parent_session_id=None,
            timestamp=two_hours_ago,
        )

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

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=False)

        assert state == SyncState.CONFLICT
        assert conflict_info is not None
        assert conflict_info.local_session.session_id == "desktop-session"
        assert conflict_info.backup_session.session_id == "laptop-session"
        assert conflict_info.common_ancestor_id == "parent-session"


class TestSyncStateEdgeCases:
    """Additional edge case tests for get_sync_state."""

    def test_empty_backup_folder_no_backup(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        """Empty backup folder -> NO_BACKUP."""
        game = "Test Game"

        game_folder = tmp_backup_path / sanitize_game_title(game)
        game_folder.mkdir(parents=True)

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=False)

        assert state == SyncState.NO_BACKUP
        assert conflict_info is None

    def test_legacy_backup_without_session_tracking(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        """Legacy backup (no session files) -> SYNCED."""
        game = "Test Game"

        game_folder = tmp_backup_path / sanitize_game_title(game)
        game_folder.mkdir(parents=True)
        (game_folder / "drive-0").mkdir()
        (game_folder / "drive-0" / "save.dat").write_text("save data")

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=False)

        assert state == SyncState.SYNCED
        assert conflict_info is None

    def test_legacy_backup_with_local_changes(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        """Legacy backup with local changes -> LOCAL_AHEAD."""
        game = "Test Game"

        game_folder = tmp_backup_path / sanitize_game_title(game)
        game_folder.mkdir(parents=True)
        (game_folder / "drive-0").mkdir()
        (game_folder / "drive-0" / "save.dat").write_text("save data")

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=True)

        assert state == SyncState.LOCAL_AHEAD
        assert conflict_info is None

    def test_no_local_session_with_backup_ahead(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        """No local session but backup exists -> BACKUP_AHEAD."""
        game = "Test Game"

        create_session_files(
            tmp_backup_path,
            game,
            hostname="laptop",
            session_id="laptop-session",
        )

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=False)

        assert state == SyncState.BACKUP_AHEAD
        assert conflict_info is None

    def test_same_session_on_both_machines(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        """Same session ID on both machines -> SYNCED."""
        game = "Test Game"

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

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=False)

        assert state == SyncState.SYNCED
        assert conflict_info is None

    def test_local_is_ahead_of_backup(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        """Local session is child of backup -> SYNCED."""
        game = "Test Game"
        now = datetime.now()
        hour_ago = now - timedelta(hours=1)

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

        state, conflict_info = analyzer.get_sync_state(game, has_local_changes=False)

        assert state == SyncState.SYNCED
        assert conflict_info is None


class TestDirtyFlag:
    """Tests for dirty flag (needs_backup) methods on SessionStorage."""

    def test_set_needs_backup_creates_flag(self, storage: SessionStorage, tmp_backup_path: Path):
        """set_needs_backup creates flag file."""
        game = "Test Game"

        assert not storage.needs_backup(game)

        storage.set_needs_backup(game)

        assert storage.needs_backup(game)

        flag_path = tmp_backup_path / sanitize_game_title(game) / "needs_backup_desktop.flag"
        assert flag_path.exists()

    def test_clear_needs_backup_removes_flag(self, storage: SessionStorage, tmp_backup_path: Path):
        """clear_needs_backup removes flag file."""
        game = "Test Game"

        storage.set_needs_backup(game)
        assert storage.needs_backup(game)

        storage.clear_needs_backup(game)

        assert not storage.needs_backup(game)

        flag_path = tmp_backup_path / sanitize_game_title(game) / "needs_backup_desktop.flag"
        assert not flag_path.exists()

    def test_needs_backup_false_when_no_flag(self, storage: SessionStorage):
        """needs_backup returns False when no flag exists."""
        game = "Test Game"
        assert not storage.needs_backup(game)

    def test_clear_needs_backup_is_idempotent(self, storage: SessionStorage):
        """clear_needs_backup doesn't raise when flag doesn't exist."""
        game = "Test Game"
        storage.clear_needs_backup(game)
        assert not storage.needs_backup(game)


class TestSanitizeGameTitle:
    """Tests for sanitize_game_title function."""

    def test_colon_replaced(self):
        """Colons replaced with underscores."""
        assert sanitize_game_title("The Witcher 3: Wild Hunt") == "The Witcher 3_ Wild Hunt"

    def test_multiple_invalid_chars(self):
        """All invalid characters replaced."""
        assert sanitize_game_title('Game: "Test" <1>') == "Game_ _Test_ _1_"

    def test_clean_title_unchanged(self):
        """Clean titles unchanged."""
        assert sanitize_game_title("Portal 2") == "Portal 2"
