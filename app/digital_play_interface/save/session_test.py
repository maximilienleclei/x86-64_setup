"""Unit tests for save session system."""

import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from .session import (
    ConflictInfo,
    SaveSession,
    SessionStorage,
    SessionTracker,
    SessionTree,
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


@pytest.fixture
def tracker(storage: SessionStorage) -> SessionTracker:
    """Create a SessionTracker instance."""
    return SessionTracker(storage=storage)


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

    sessions_dir = game_folder / "session"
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

    def test_colon_preserved(self):
        """Colons are valid on Linux and preserved."""
        assert sanitize_game_title("The Witcher 3: Wild Hunt") == "The Witcher 3: Wild Hunt"

    def test_slash_replaced(self):
        """Slashes replaced with underscores."""
        assert sanitize_game_title("Game/Test") == "Game_Test"

    def test_clean_title_unchanged(self):
        """Clean titles unchanged."""
        assert sanitize_game_title("Portal 2") == "Portal 2"


# === SessionTree DAG Tests ===


class TestSessionTree:
    """Tests for SessionTree DAG operations."""

    def _build_chain(self) -> SessionTree:
        """Build: A -> B -> C (linear chain)."""
        tree = SessionTree(game_title="Test")
        tree.add_session(create_session("A", "m", parent_session_id=None))
        tree.add_session(create_session("B", "m", parent_session_id="A"))
        tree.add_session(create_session("C", "m", parent_session_id="B"))
        return tree

    def test_get_ancestors_linear_chain(self):
        tree = self._build_chain()
        assert tree.get_ancestors("C") == ["B", "A"]

    def test_get_ancestors_root_has_none(self):
        tree = self._build_chain()
        assert tree.get_ancestors("A") == []

    def test_get_ancestors_middle(self):
        tree = self._build_chain()
        assert tree.get_ancestors("B") == ["A"]

    def test_get_ancestors_unknown_session(self):
        tree = self._build_chain()
        assert tree.get_ancestors("nonexistent") == []

    def test_is_ancestor_of_self(self):
        tree = self._build_chain()
        assert tree.is_ancestor_of("B", "B") is True

    def test_is_ancestor_of_direct_parent(self):
        tree = self._build_chain()
        assert tree.is_ancestor_of("A", "B") is True

    def test_is_ancestor_of_grandparent(self):
        tree = self._build_chain()
        assert tree.is_ancestor_of("A", "C") is True

    def test_is_ancestor_of_not_ancestor(self):
        tree = self._build_chain()
        assert tree.is_ancestor_of("C", "A") is False

    def test_is_ancestor_of_unrelated(self):
        """Diverged branches are not ancestors of each other."""
        tree = SessionTree(game_title="Test")
        tree.add_session(create_session("root", "m", parent_session_id=None))
        tree.add_session(create_session("left", "m", parent_session_id="root"))
        tree.add_session(create_session("right", "m", parent_session_id="root"))
        assert tree.is_ancestor_of("left", "right") is False
        assert tree.is_ancestor_of("right", "left") is False

    def test_find_common_ancestor_diverged(self):
        tree = SessionTree(game_title="Test")
        tree.add_session(create_session("root", "m", parent_session_id=None))
        tree.add_session(create_session("left", "m", parent_session_id="root"))
        tree.add_session(create_session("right", "m", parent_session_id="root"))
        assert tree.find_common_ancestor("left", "right") == "root"

    def test_find_common_ancestor_one_is_ancestor(self):
        tree = self._build_chain()
        assert tree.find_common_ancestor("A", "C") == "A"

    def test_find_common_ancestor_same_session(self):
        tree = self._build_chain()
        assert tree.find_common_ancestor("B", "B") == "B"

    def test_find_common_ancestor_no_common(self):
        """Two unconnected roots have no common ancestor."""
        tree = SessionTree(game_title="Test")
        tree.add_session(create_session("X", "m", parent_session_id=None))
        tree.add_session(create_session("Y", "m", parent_session_id=None))
        assert tree.find_common_ancestor("X", "Y") is None

    def test_find_common_ancestor_deep_diverge(self):
        """A -> B -> C (left) and A -> B -> D (right). Common ancestor is B."""
        tree = SessionTree(game_title="Test")
        tree.add_session(create_session("A", "m", parent_session_id=None))
        tree.add_session(create_session("B", "m", parent_session_id="A"))
        tree.add_session(create_session("C", "m", parent_session_id="B"))
        tree.add_session(create_session("D", "m", parent_session_id="B"))
        assert tree.find_common_ancestor("C", "D") == "B"

    def test_serialization_roundtrip(self):
        tree = self._build_chain()
        tree.archived_branches = ["old-branch"]
        restored = SessionTree.from_dict(tree.to_dict())
        assert set(restored.sessions.keys()) == {"A", "B", "C"}
        assert restored.sessions["C"].parent_session_id == "B"
        assert restored.archived_branches == ["old-branch"]


# === SessionTracker Tests ===


def _place_save_files(game_backup_path: Path, content: str = "save data"):
    """Place fake save files in the game backup directory (simulating ludusavi output)."""
    game_backup_path.mkdir(parents=True, exist_ok=True)
    drive = game_backup_path / "drive-0"
    drive.mkdir(exist_ok=True)
    (drive / "save.dat").write_text(content)


class TestCreateSession:
    """Tests for SessionTracker.create_session()."""

    def test_first_session_migrates_legacy(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """First create_session on a legacy backup triggers migration."""
        game = "Test Game"
        _place_save_files(storage.get_game_backup_path(game), "my save")

        session = tracker.create_session(game)

        assert session is not None
        assert session.parent_session_id is None
        assert session.is_synced is True
        # Save files moved into session dir
        session_dir = storage.get_session_path(game, session.session_id)
        assert (session_dir / "drive-0" / "save.dat").read_text() == "my save"
        # Main dir cleaned up (no non-system files)
        game_path = storage.get_game_backup_path(game)
        for item in game_path.iterdir():
            assert storage.is_session_system_file(item.name)

    def test_second_session_chains_to_first(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Second session has first as parent."""
        game = "Test Game"
        _place_save_files(storage.get_game_backup_path(game), "save v1")

        first = tracker.create_session(game)

        # Simulate new ludusavi backup placing files
        _place_save_files(storage.get_game_backup_path(game), "save v2")

        second = tracker.create_session(game)

        assert second is not None
        assert second.parent_session_id == first.session_id
        session_dir = storage.get_session_path(game, second.session_id)
        assert (session_dir / "drive-0" / "save.dat").read_text() == "save v2"

    def test_create_session_updates_current_pointer(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Current session pointer is updated after create."""
        game = "Test Game"
        _place_save_files(storage.get_game_backup_path(game))

        session = tracker.create_session(game)

        current = storage.load_current_session_info(game)
        assert current is not None
        assert current.current_session_id == session.session_id

    def test_create_session_updates_history(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Session tree is updated after create."""
        game = "Test Game"
        _place_save_files(storage.get_game_backup_path(game))

        session = tracker.create_session(game)

        tree = storage.load_session_history(game)
        assert tree is not None
        assert session.session_id in tree.sessions

    def test_create_session_cleans_main_dir(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Save files are removed from main dir after session creation."""
        game = "Test Game"
        _place_save_files(storage.get_game_backup_path(game))

        tracker.create_session(game)

        game_path = storage.get_game_backup_path(game)
        non_system = [
            f for f in game_path.iterdir() if not storage.is_session_system_file(f.name)
        ]
        assert non_system == []

    def test_create_session_nonexistent_game_returns_none(
        self, tracker: SessionTracker, tmp_backup_path: Path
    ):
        """No backup dir -> returns None."""
        assert tracker.create_session("Nonexistent Game") is None

    def test_create_session_preserves_multiple_save_dirs(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Games with multiple drive dirs get all of them copied."""
        game = "Multi Drive Game"
        game_path = storage.get_game_backup_path(game)
        game_path.mkdir(parents=True)
        for drive in ["drive-0", "drive-C"]:
            d = game_path / drive
            d.mkdir()
            (d / "save.dat").write_text(f"{drive} data")

        session = tracker.create_session(game)

        session_dir = storage.get_session_path(game, session.session_id)
        assert (session_dir / "drive-0" / "save.dat").read_text() == "drive-0 data"
        assert (session_dir / "drive-C" / "save.dat").read_text() == "drive-C data"


class TestPruneOldSessions:
    """Tests for SessionTracker._prune_old_sessions()."""

    def test_prune_single_device_keeps_tip(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """With one device, ancestors of tip are pruned on disk."""
        game = "Test Game"

        # Create chain: s1 -> s2 -> s3
        _place_save_files(storage.get_game_backup_path(game), "v1")
        s1 = tracker.create_session(game)
        _place_save_files(storage.get_game_backup_path(game), "v2")
        s2 = tracker.create_session(game)
        _place_save_files(storage.get_game_backup_path(game), "v3")
        s3 = tracker.create_session(game)

        sessions_dir = storage.get_sessions_dir(game)
        # Tip (s3) must remain; ancestors (s1, s2) are pruned
        assert (sessions_dir / s3.session_id).exists()
        assert not (sessions_dir / s1.session_id).exists()
        assert not (sessions_dir / s2.session_id).exists()

    def test_prune_two_devices_keeps_both_tips(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """With two devices, only ancestors of BOTH tips are pruned."""
        game = "Test Game"

        # Desktop: root -> d1
        _place_save_files(storage.get_game_backup_path(game), "v1")
        root = tracker.create_session(game)
        _place_save_files(storage.get_game_backup_path(game), "v2")
        d1 = tracker.create_session(game)

        # Simulate laptop being on root
        create_session_files(
            tmp_backup_path, game, hostname="laptop",
            session_id=root.session_id,
            additional_sessions=[root],
        )

        # Force another prune
        tracker._prune_old_sessions(game)

        sessions_dir = storage.get_sessions_dir(game)
        # Both tips must exist
        assert (sessions_dir / d1.session_id).exists()
        assert (sessions_dir / root.session_id).exists()

    def test_prune_diverged_keeps_both_branches(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Diverged branches: common ancestor pruned, both tips kept."""
        game = "Test Game"

        # Desktop: root -> desktop-tip
        _place_save_files(storage.get_game_backup_path(game), "v1")
        root = tracker.create_session(game)
        _place_save_files(storage.get_game_backup_path(game), "v2")
        desktop_tip = tracker.create_session(game)

        # Laptop branched from root
        laptop_session = create_session("laptop-tip", "laptop", parent_session_id=root.session_id)
        create_session_files(
            tmp_backup_path, game, hostname="laptop",
            session_id="laptop-tip",
            parent_session_id=root.session_id,
            additional_sessions=[root],
        )

        tracker._prune_old_sessions(game)

        sessions_dir = storage.get_sessions_dir(game)
        assert (sessions_dir / desktop_tip.session_id).exists()
        assert (sessions_dir / "laptop-tip").exists()
        # Root is ancestor of both tips -> pruned
        assert not (sessions_dir / root.session_id).exists()


class TestRestoreSessionFiles:
    """Tests for SessionTracker.restore_session_files()."""

    def test_restore_copies_files_to_main_dir(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Restore copies session snapshot back to game backup dir."""
        game = "Test Game"
        _place_save_files(storage.get_game_backup_path(game), "original")
        session = tracker.create_session(game)

        result = tracker.restore_session_files(game, session.session_id)

        assert result is True
        game_path = storage.get_game_backup_path(game)
        assert (game_path / "drive-0" / "save.dat").read_text() == "original"

    def test_restore_nonexistent_session_returns_false(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Restoring a session that doesn't exist on disk returns False."""
        game = "Test Game"
        storage.get_game_backup_path(game).mkdir(parents=True)
        assert tracker.restore_session_files(game, "nonexistent") is False

    def test_restore_overwrites_existing_files(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Restore overwrites files in main dir."""
        game = "Test Game"
        _place_save_files(storage.get_game_backup_path(game), "v1")
        s1 = tracker.create_session(game)
        _place_save_files(storage.get_game_backup_path(game), "v2")
        s2 = tracker.create_session(game)

        # Restore s1 (if its snapshot still exists)
        session_path = storage.get_session_path(game, s1.session_id)
        if session_path.exists():
            tracker.restore_session_files(game, s1.session_id)
            game_path = storage.get_game_backup_path(game)
            assert (game_path / "drive-0" / "save.dat").read_text() == "v1"


class TestResolveConflict:
    """Tests for SessionTracker.resolve_conflict()."""

    def test_resolve_archives_discarded_branch(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Discarded session ID is added to archived_branches."""
        game = "Test Game"

        # Set up diverged branches
        parent = create_session("parent", "shared", parent_session_id=None)
        create_session_files(
            tmp_backup_path, game, hostname="desktop",
            session_id="desktop-tip", parent_session_id="parent",
            additional_sessions=[parent],
        )
        create_session_files(
            tmp_backup_path, game, hostname="laptop",
            session_id="laptop-tip", parent_session_id="parent",
            additional_sessions=[parent],
        )

        tracker.resolve_conflict(game, chosen_id="desktop-tip", discarded_id="laptop-tip")

        tree = storage.load_session_history(game)
        assert "laptop-tip" in tree.archived_branches

    def test_resolve_updates_current_session(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Current session pointer is set to chosen ID."""
        game = "Test Game"
        parent = create_session("parent", "shared", parent_session_id=None)
        create_session_files(
            tmp_backup_path, game, hostname="desktop",
            session_id="desktop-tip", parent_session_id="parent",
            additional_sessions=[parent],
        )
        create_session_files(
            tmp_backup_path, game, hostname="laptop",
            session_id="laptop-tip", parent_session_id="parent",
            additional_sessions=[parent],
        )

        tracker.resolve_conflict(game, chosen_id="laptop-tip", discarded_id="desktop-tip")

        current = storage.load_current_session_info(game)
        assert current.current_session_id == "laptop-tip"

    def test_resolve_deletes_non_chosen_session_dirs(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """All session dirs except chosen are deleted."""
        game = "Test Game"
        parent = create_session("parent", "shared", parent_session_id=None)
        create_session_files(
            tmp_backup_path, game, hostname="desktop",
            session_id="desktop-tip", parent_session_id="parent",
            additional_sessions=[parent],
        )
        create_session_files(
            tmp_backup_path, game, hostname="laptop",
            session_id="laptop-tip", parent_session_id="parent",
            additional_sessions=[parent],
        )

        sessions_dir = storage.get_sessions_dir(game)
        assert (sessions_dir / "desktop-tip").exists()
        assert (sessions_dir / "laptop-tip").exists()
        assert (sessions_dir / "parent").exists()

        tracker.resolve_conflict(game, chosen_id="desktop-tip", discarded_id="laptop-tip")

        assert (sessions_dir / "desktop-tip").exists()
        assert not (sessions_dir / "laptop-tip").exists()
        assert not (sessions_dir / "parent").exists()
        # The discarded branch's saves are kept aside, not lost
        assert (tmp_backup_path / game / "discarded" / "laptop-tip").is_dir()

    def test_resolve_then_sync_state_shows_synced(
        self, tracker: SessionTracker, storage: SessionStorage, analyzer: SyncAnalyzer,
        tmp_backup_path: Path,
    ):
        """After resolving conflict, sync state is SYNCED (archived branch ignored)."""
        game = "Test Game"
        parent = create_session("parent", "shared", parent_session_id=None)
        create_session_files(
            tmp_backup_path, game, hostname="desktop",
            session_id="desktop-tip", parent_session_id="parent",
            additional_sessions=[parent],
        )
        create_session_files(
            tmp_backup_path, game, hostname="laptop",
            session_id="laptop-tip", parent_session_id="parent",
            additional_sessions=[parent],
        )

        tracker.resolve_conflict(game, chosen_id="desktop-tip", discarded_id="laptop-tip")

        state, conflict = analyzer.get_sync_state(game, has_local_changes=False)
        assert state == SyncState.SYNCED
        assert conflict is None


class TestMigrateExistingBackup:
    """Tests for SessionTracker._migrate_existing_backup()."""

    def test_migrate_creates_root_session(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Legacy backup with save files gets a root session."""
        game = "Test Game"
        _place_save_files(storage.get_game_backup_path(game), "legacy save")

        session = tracker._migrate_existing_backup(game)

        assert session is not None
        assert session.parent_session_id is None
        assert session.is_synced is True

    def test_migrate_moves_files_to_session_dir(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Legacy files are moved (not copied) into session snapshot."""
        game = "Test Game"
        _place_save_files(storage.get_game_backup_path(game), "legacy save")

        session = tracker._migrate_existing_backup(game)

        # Files in session dir
        session_dir = storage.get_session_path(game, session.session_id)
        assert (session_dir / "drive-0" / "save.dat").read_text() == "legacy save"
        # Original location cleaned up
        game_path = storage.get_game_backup_path(game)
        assert not (game_path / "drive-0").exists()

    def test_migrate_no_save_files_returns_none(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Empty game dir (no save files) -> no migration."""
        game = "Test Game"
        storage.get_game_backup_path(game).mkdir(parents=True)

        assert tracker._migrate_existing_backup(game) is None

    def test_migrate_skips_if_session_system_already_exists(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """If session files already exist, migration is skipped."""
        game = "Test Game"
        _place_save_files(storage.get_game_backup_path(game))

        # Create session system files first
        create_session_files(tmp_backup_path, game, hostname="desktop", session_id="existing")

        assert tracker._migrate_existing_backup(game) is None

    def test_migrate_nonexistent_dir_returns_none(
        self, tracker: SessionTracker, tmp_backup_path: Path
    ):
        """Non-existent game dir -> None."""
        assert tracker._migrate_existing_backup("No Such Game") is None


class TestUpdateLocalSessionTo:
    """Tests for SessionTracker.update_local_session_to()."""

    def test_update_sets_current_pointer(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Updates current session to the specified ID."""
        game = "Test Game"

        # Laptop has a session; desktop wants to adopt it
        laptop_session = create_session("laptop-s1", "laptop")
        create_session_files(
            tmp_backup_path, game, hostname="laptop", session_id="laptop-s1",
        )

        tracker.update_local_session_to(game, "laptop-s1")

        current = storage.load_current_session_info(game)
        assert current is not None
        assert current.current_session_id == "laptop-s1"
        assert current.last_synced_session_id == "laptop-s1"

    def test_update_adds_session_to_local_tree(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """If session not in local tree, it gets added."""
        game = "Test Game"

        create_session_files(
            tmp_backup_path, game, hostname="laptop", session_id="laptop-s1",
        )

        tracker.update_local_session_to(game, "laptop-s1")

        local_tree = storage.load_session_history(game)
        assert local_tree is not None
        assert "laptop-s1" in local_tree.sessions

    def test_update_no_merged_tree_is_noop(
        self, tracker: SessionTracker, storage: SessionStorage, tmp_backup_path: Path
    ):
        """If no session history exists at all, update is a no-op."""
        game = "Test Game"
        tracker.update_local_session_to(game, "nonexistent")

        current = storage.load_current_session_info(game)
        assert current is None


# === Analyzer Method Tests ===


class TestGetBackupSessionId:
    """Tests for SyncAnalyzer.get_backup_session_id()."""

    def test_returns_latest_other_machine_session(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        game = "Test Game"
        now = datetime.now()
        hour_ago = now - timedelta(hours=1)

        create_session_files(
            tmp_backup_path, game, hostname="desktop", session_id="d1",
        )
        create_session_files(
            tmp_backup_path, game, hostname="laptop", session_id="l1",
            timestamp=hour_ago,
        )
        create_session_files(
            tmp_backup_path, game, hostname="steamdeck", session_id="sd1",
            timestamp=now,
        )

        result = analyzer.get_backup_session_id(game)
        assert result == "sd1"

    def test_returns_none_when_only_local(self, analyzer: SyncAnalyzer, tmp_backup_path: Path):
        game = "Test Game"
        create_session_files(
            tmp_backup_path, game, hostname="desktop", session_id="d1",
        )
        assert analyzer.get_backup_session_id(game) is None

    def test_returns_none_when_no_backup(self, analyzer: SyncAnalyzer):
        assert analyzer.get_backup_session_id("Nonexistent") is None


class TestCheckForConflict:
    """Tests for SyncAnalyzer.check_for_conflict()."""

    def test_diverged_branches_returns_conflict_info(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        game = "Test Game"
        parent = create_session("parent", "shared", parent_session_id=None)
        create_session_files(
            tmp_backup_path, game, hostname="desktop",
            session_id="d1", parent_session_id="parent",
            additional_sessions=[parent],
        )
        create_session_files(
            tmp_backup_path, game, hostname="laptop",
            session_id="l1", parent_session_id="parent",
            additional_sessions=[parent],
        )

        conflict = analyzer.check_for_conflict(game)

        assert conflict is not None
        assert conflict.local_session.session_id == "d1"
        assert conflict.backup_session.session_id == "l1"
        assert conflict.common_ancestor_id == "parent"

    def test_no_conflict_when_local_is_ancestor(
        self, analyzer: SyncAnalyzer, tmp_backup_path: Path
    ):
        game = "Test Game"
        desktop_session = create_session("d1", "desktop")
        create_session_files(
            tmp_backup_path, game, hostname="desktop", session_id="d1",
        )
        create_session_files(
            tmp_backup_path, game, hostname="laptop",
            session_id="l1", parent_session_id="d1",
            additional_sessions=[desktop_session],
        )

        assert analyzer.check_for_conflict(game) is None

    def test_no_conflict_single_machine(self, analyzer: SyncAnalyzer, tmp_backup_path: Path):
        game = "Test Game"
        create_session_files(
            tmp_backup_path, game, hostname="desktop", session_id="d1",
        )
        assert analyzer.check_for_conflict(game) is None

    def test_no_conflict_no_local_session(self, analyzer: SyncAnalyzer, tmp_backup_path: Path):
        """No local current session -> no conflict (even if backup exists)."""
        game = "Test Game"
        create_session_files(
            tmp_backup_path, game, hostname="laptop", session_id="l1",
        )
        assert analyzer.check_for_conflict(game) is None


class TestMergedSessionHistory:
    """Tests for SessionStorage.load_merged_session_history()."""

    def test_merge_combines_all_machines(self, storage: SessionStorage, tmp_backup_path: Path):
        game = "Test Game"
        create_session_files(
            tmp_backup_path, game, hostname="desktop", session_id="d1",
        )
        create_session_files(
            tmp_backup_path, game, hostname="laptop", session_id="l1",
        )

        merged = storage.load_merged_session_history(game)

        assert merged is not None
        assert "d1" in merged.sessions
        assert "l1" in merged.sessions

    def test_merge_deduplicates_shared_sessions(
        self, storage: SessionStorage, tmp_backup_path: Path
    ):
        """Same session in multiple histories appears once in merge."""
        game = "Test Game"
        shared = create_session("shared", "desktop")
        create_session_files(
            tmp_backup_path, game, hostname="desktop",
            session_id="shared",
        )
        create_session_files(
            tmp_backup_path, game, hostname="laptop",
            session_id="l1",
            additional_sessions=[shared],
        )

        merged = storage.load_merged_session_history(game)

        assert len(merged.sessions) == 2  # shared + l1, not 3

    def test_merge_returns_none_for_nonexistent_game(self, storage: SessionStorage):
        assert storage.load_merged_session_history("Nonexistent") is None

    def test_merge_combines_archived_branches(
        self, storage: SessionStorage, tmp_backup_path: Path
    ):
        game = "Test Game"
        game_folder = tmp_backup_path / sanitize_game_title(game)
        game_folder.mkdir(parents=True)

        # Desktop history with archived branch
        d_tree = SessionTree(game_title=game)
        d_tree.add_session(create_session("d1", "desktop"))
        d_tree.archived_branches = ["old-d"]
        (game_folder / "history_desktop.json").write_text(json.dumps(d_tree.to_dict()))
        (game_folder / "current_desktop.json").write_text(
            json.dumps({"current_session_id": "d1", "last_synced_session_id": None})
        )

        # Laptop history with different archived branch
        l_tree = SessionTree(game_title=game)
        l_tree.add_session(create_session("l1", "laptop"))
        l_tree.archived_branches = ["old-l"]
        (game_folder / "history_laptop.json").write_text(json.dumps(l_tree.to_dict()))
        (game_folder / "current_laptop.json").write_text(
            json.dumps({"current_session_id": "l1", "last_synced_session_id": None})
        )

        merged = storage.load_merged_session_history(game)

        assert "old-d" in merged.archived_branches
        assert "old-l" in merged.archived_branches


class TestStatusHistory:
    """Tests for SessionStorage status history persistence."""

    def test_append_and_load(self, storage: SessionStorage, tmp_backup_path: Path):
        game = "Test Game"
        storage.get_game_backup_path(game).mkdir(parents=True)

        storage.append_status_history(game, "Synced")
        storage.append_status_history(game, "Backing up...")

        history = storage.load_status_history(game)
        assert len(history) == 2
        assert history[0]["status"] == "Synced"
        assert history[1]["status"] == "Backing up..."

    def test_keeps_whole_history(self, storage: SessionStorage, tmp_backup_path: Path):
        game = "Test Game"
        storage.get_game_backup_path(game).mkdir(parents=True)

        for i in range(8):
            storage.append_status_history(game, f"status-{i}")

        history = storage.load_status_history(game)
        assert len(history) == 8
        assert history[0]["status"] == "status-0"
        assert history[-1]["status"] == "status-7"

    def test_load_empty_when_no_file(self, storage: SessionStorage):
        assert storage.load_status_history("Nonexistent") == []


def test_no_session_when_nothing_was_backed_up(tmp_path):
    """A backup that found no saves doesn't become the newest session."""
    storage = SessionStorage(tmp_path, "desktop")
    tracker = SessionTracker(storage)
    game = tmp_path / "Game"
    game.mkdir()
    (game / "mapping.yaml").write_text("x")
    first = tracker.create_session("Game")
    assert first is not None
    assert tracker.create_session("Game") is None  # Its files were moved into the first session
    assert storage.load_current_session_info("Game").current_session_id == first.session_id
