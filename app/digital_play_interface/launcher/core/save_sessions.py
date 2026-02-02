"""Save session tracking for cross-machine sync conflict detection."""

import json
import logging
import shutil
import socket
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum, auto
from pathlib import Path

from .config import Config, get_config_dir

log = logging.getLogger("launcher.save_sessions")


def sanitize_game_title(title: str) -> str:
    """Sanitize a game title for use as a folder name.

    Ludusavi replaces characters that are invalid in file names.
    """
    # Characters invalid in file names on various systems
    invalid_chars = [':', '/', '\\', '?', '*', '"', '<', '>', '|']
    result = title
    for char in invalid_chars:
        result = result.replace(char, '_')
    return result


class SyncState(Enum):
    """Sync state between local and backup sessions."""
    NO_BACKUP = auto()    # No backup exists
    SYNCED = auto()       # Local and backup are in sync
    LOCAL_AHEAD = auto()  # Local has unsaved changes (needs backup)
    BACKUP_AHEAD = auto() # Backup is ahead (needs restore)
    CONFLICT = auto()     # Divergence (neither is ancestor of other)


def get_machine_id() -> str:
    """Get a persistent machine identifier.

    Reads from /etc/machine-id if available (Linux standard),
    otherwise generates and persists a UUID.
    """
    # Try /etc/machine-id first (stable across reboots on Linux)
    machine_id_file = Path("/etc/machine-id")
    if machine_id_file.exists():
        try:
            return machine_id_file.read_text().strip()
        except OSError:
            pass

    # Fall back to persisted UUID
    config_dir = get_config_dir()
    local_id_file = config_dir / "machine_id"

    if local_id_file.exists():
        return local_id_file.read_text().strip()

    # Generate new UUID and persist
    new_id = str(uuid.uuid4())
    local_id_file.write_text(new_id)
    return new_id


def get_machine_name() -> str:
    """Get human-readable machine name (hostname)."""
    return socket.gethostname()


@dataclass
class SaveSession:
    """A single save session snapshot."""

    session_id: str
    parent_session_id: str | None
    machine_id: str
    machine_name: str
    timestamp: str  # ISO 8601
    is_synced: bool = False
    playtime_seconds: int | None = None

    def to_dict(self) -> dict:
        """Convert to JSON-serializable dict."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "SaveSession":
        """Create from dict."""
        return cls(**data)

    @classmethod
    def create_new(cls, parent_session_id: str | None = None) -> "SaveSession":
        """Create a new session with current machine info."""
        return cls(
            session_id=str(uuid.uuid4()),
            parent_session_id=parent_session_id,
            machine_id=get_machine_id(),
            machine_name=get_machine_name(),
            timestamp=datetime.now().isoformat(),
            is_synced=False,
        )


@dataclass
class ConflictInfo:
    """Information about a detected save conflict."""

    local_session: SaveSession
    backup_session: SaveSession
    common_ancestor_id: str | None
    common_ancestor: SaveSession | None = None

    def local_is_newer(self) -> bool:
        """Check if local session is newer than backup."""
        return self.local_session.timestamp > self.backup_session.timestamp


@dataclass
class SessionTree:
    """Full session history for a game."""

    game_title: str
    sessions: dict[str, SaveSession] = field(default_factory=dict)
    archived_branches: list[str] = field(default_factory=list)

    def add_session(self, session: SaveSession):
        """Add a session to the tree."""
        self.sessions[session.session_id] = session

    def get_session(self, session_id: str) -> SaveSession | None:
        """Get a session by ID."""
        return self.sessions.get(session_id)

    def get_ancestors(self, session_id: str) -> list[str]:
        """Get all ancestor session IDs (parent chain) for a session."""
        ancestors = []
        current_id = session_id
        while current_id:
            session = self.sessions.get(current_id)
            if not session or not session.parent_session_id:
                break
            ancestors.append(session.parent_session_id)
            current_id = session.parent_session_id
        return ancestors

    def is_ancestor_of(self, potential_ancestor_id: str, session_id: str) -> bool:
        """Check if potential_ancestor_id is an ancestor of session_id."""
        if potential_ancestor_id == session_id:
            return True
        ancestors = self.get_ancestors(session_id)
        return potential_ancestor_id in ancestors

    def find_common_ancestor(self, session_a_id: str, session_b_id: str) -> str | None:
        """Find the common ancestor of two sessions."""
        ancestors_a = set(self.get_ancestors(session_a_id))
        ancestors_a.add(session_a_id)

        # Walk up from session_b to find first common ancestor
        current_id = session_b_id
        while current_id:
            if current_id in ancestors_a:
                return current_id
            session = self.sessions.get(current_id)
            if not session:
                break
            current_id = session.parent_session_id

        return None

    def to_dict(self) -> dict:
        """Convert to JSON-serializable dict."""
        return {
            "game_title": self.game_title,
            "sessions": {k: v.to_dict() for k, v in self.sessions.items()},
            "archived_branches": self.archived_branches,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SessionTree":
        """Create from dict."""
        tree = cls(game_title=data["game_title"])
        tree.sessions = {
            k: SaveSession.from_dict(v)
            for k, v in data.get("sessions", {}).items()
        }
        tree.archived_branches = data.get("archived_branches", [])
        return tree


@dataclass
class CurrentSessionInfo:
    """Points to the active session for a game."""

    current_session_id: str
    last_synced_session_id: str | None = None

    def to_dict(self) -> dict:
        """Convert to JSON-serializable dict."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "CurrentSessionInfo":
        """Create from dict."""
        return cls(
            current_session_id=data["current_session_id"],
            last_synced_session_id=data.get("last_synced_session_id"),
        )


class SessionManager:
    """Manages save session tracking for conflict detection.

    Uses machine-specific files to avoid Nextcloud sync conflicts:
    - current_<hostname>.json - Each machine's current session pointer
    - history_<hostname>.json - Each machine's session history

    On startup, all machines' files are read and merged in memory to detect conflicts.
    """

    SESSIONS_DIR = "sessions"

    def __init__(self, config: Config | None = None):
        self.config = config or Config()
        self._machine_id = get_machine_id()
        self._machine_name = get_machine_name()

    def _get_current_session_filename(self, hostname: str | None = None) -> str:
        """Get the current session filename for a machine."""
        name = hostname or self._machine_name
        return f"current_{name}.json"

    def _get_history_filename(self, hostname: str | None = None) -> str:
        """Get the history filename for a machine."""
        name = hostname or self._machine_name
        return f"history_{name}.json"

    def _is_session_system_file(self, filename: str) -> bool:
        """Check if a filename is a session system file (not actual save data)."""
        if filename == self.SESSIONS_DIR:
            return True
        if filename.startswith("current_") and filename.endswith(".json"):
            return True
        if filename.startswith("history_") and filename.endswith(".json"):
            return True
        if filename.startswith("needs_backup_") and filename.endswith(".flag"):
            return True
        return False

    def _get_needs_backup_flag_path(self, game_title: str) -> Path:
        """Get the path to the needs_backup flag file for this machine."""
        return self._get_game_backup_path(game_title) / f"needs_backup_{self._machine_name}.flag"

    def set_needs_backup(self, game_title: str) -> None:
        """Mark a game as needing backup (called when game launches)."""
        flag_path = self._get_needs_backup_flag_path(game_title)
        flag_path.parent.mkdir(parents=True, exist_ok=True)
        flag_path.touch()
        log.info(f"Created needs_backup flag for {game_title}")

    def needs_backup(self, game_title: str) -> bool:
        """Check if a game needs backup (flag file exists for this machine)."""
        return self._get_needs_backup_flag_path(game_title).exists()

    def clear_needs_backup(self, game_title: str) -> None:
        """Clear the needs_backup flag (called after successful backup)."""
        flag_path = self._get_needs_backup_flag_path(game_title)
        if flag_path.exists():
            flag_path.unlink()
            log.info(f"Cleared needs_backup flag for {game_title}")

    def _get_backup_path(self) -> Path:
        """Get the configured backup path."""
        return Path(self.config.ludusavi_backup_path).expanduser()

    def _get_game_backup_path(self, game_title: str) -> Path:
        """Get the backup path for a specific game."""
        return self._get_backup_path() / sanitize_game_title(game_title)

    def _get_sessions_dir(self, game_title: str) -> Path:
        """Get the sessions directory for a game."""
        return self._get_game_backup_path(game_title) / self.SESSIONS_DIR

    def _get_session_path(self, game_title: str, session_id: str) -> Path:
        """Get the path for a specific session's save files."""
        return self._get_sessions_dir(game_title) / session_id

    def _load_current_session_info(self, game_title: str, machine_id: str | None = None) -> CurrentSessionInfo | None:
        """Load current session info for a game from a specific machine."""
        filename = self._get_current_session_filename(machine_id)
        path = self._get_game_backup_path(game_title) / filename
        if not path.exists():
            return None
        try:
            with open(path) as f:
                return CurrentSessionInfo.from_dict(json.load(f))
        except (json.JSONDecodeError, KeyError, OSError) as e:
            log.warning(f"Failed to load current session info for {game_title}: {e}")
            return None

    def _save_current_session_info(self, game_title: str, info: CurrentSessionInfo):
        """Save current session info for this machine."""
        filename = self._get_current_session_filename()
        path = self._get_game_backup_path(game_title) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump(info.to_dict(), f, indent=2)

    def _load_session_history(self, game_title: str, machine_id: str | None = None) -> SessionTree | None:
        """Load session history for a game from a specific machine."""
        filename = self._get_history_filename(machine_id)
        path = self._get_game_backup_path(game_title) / filename
        if not path.exists():
            return None
        try:
            with open(path) as f:
                return SessionTree.from_dict(json.load(f))
        except (json.JSONDecodeError, KeyError, OSError) as e:
            log.warning(f"Failed to load session history for {game_title}: {e}")
            return None

    def _save_session_history(self, game_title: str, tree: SessionTree):
        """Save session history for this machine."""
        filename = self._get_history_filename()
        path = self._get_game_backup_path(game_title) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump(tree.to_dict(), f, indent=2)

    def _get_all_hostnames(self, game_title: str) -> list[str]:
        """Get all hostnames that have session data for a game."""
        game_backup_path = self._get_game_backup_path(game_title)
        if not game_backup_path.exists():
            return []

        hostnames = set()
        for item in game_backup_path.iterdir():
            if item.name.startswith("current_") and item.name.endswith(".json"):
                # Extract hostname from current_<hostname>.json
                hostname = item.name[8:-5]  # Remove "current_" and ".json"
                hostnames.add(hostname)
            elif item.name.startswith("history_") and item.name.endswith(".json"):
                # Extract hostname from history_<hostname>.json
                hostname = item.name[8:-5]  # Remove "history_" and ".json"
                hostnames.add(hostname)

        return list(hostnames)

    def _load_merged_session_history(self, game_title: str) -> SessionTree | None:
        """Load and merge session histories from all machines."""
        hostnames = self._get_all_hostnames(game_title)
        if not hostnames:
            return None

        merged_tree = SessionTree(game_title=game_title)

        for hostname in hostnames:
            tree = self._load_session_history(game_title, hostname)
            if tree:
                # Merge sessions (union)
                for session_id, session in tree.sessions.items():
                    if session_id not in merged_tree.sessions:
                        merged_tree.sessions[session_id] = session
                # Merge archived branches (union)
                for archived_id in tree.archived_branches:
                    if archived_id not in merged_tree.archived_branches:
                        merged_tree.archived_branches.append(archived_id)

        return merged_tree if merged_tree.sessions else None

    def _get_all_current_sessions(self, game_title: str) -> dict[str, CurrentSessionInfo]:
        """Get current session info from all machines."""
        hostnames = self._get_all_hostnames(game_title)
        result = {}

        for hostname in hostnames:
            info = self._load_current_session_info(game_title, hostname)
            if info:
                result[hostname] = info

        return result

    def has_session_tracking(self, game_title: str) -> bool:
        """Check if a game has session tracking set up (from any machine)."""
        hostnames = self._get_all_hostnames(game_title)
        return len(hostnames) > 0

    def create_session(self, game_title: str) -> SaveSession | None:
        """Create a new session after a backup.

        This should be called after Ludusavi successfully backs up a game.
        It will move the backup files to a session folder and update tracking.

        Returns the new session, or None if the backup folder doesn't exist.
        """
        game_backup_path = self._get_game_backup_path(game_title)

        # Check if there's a backup to snapshot
        # Ludusavi backs up to game_title/drive-0/ etc.
        if not game_backup_path.exists():
            log.warning(f"No backup exists for {game_title}")
            return None

        # Load merged history from all machines, or this machine's history
        tree = self._load_merged_session_history(game_title)
        current_info = self._load_current_session_info(game_title)  # This machine's current

        if tree is None:
            # First session - need to migrate existing backup
            return self.migrate_existing_backup(game_title)

        # Get parent session (this machine's current session becomes parent of new one)
        parent_id = current_info.current_session_id if current_info else None

        # Create new session
        new_session = SaveSession.create_new(parent_session_id=parent_id)

        # Create session directory
        session_path = self._get_session_path(game_title, new_session.session_id)
        session_path.mkdir(parents=True, exist_ok=True)

        # Move save files from main backup location to session folder
        # Ludusavi structure: Game Name/drive-0/...
        for item in game_backup_path.iterdir():
            if self._is_session_system_file(item.name):
                continue
            if item.is_dir():
                dest = session_path / item.name
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(item, dest)
            else:
                shutil.copy2(item, session_path / item.name)

        # Clean up the main backup location (keep only session system files)
        for item in game_backup_path.iterdir():
            if self._is_session_system_file(item.name):
                continue
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()

        # Update session tree
        tree.add_session(new_session)
        self._save_session_history(game_title, tree)

        # Update current session pointer
        new_info = CurrentSessionInfo(
            current_session_id=new_session.session_id,
            last_synced_session_id=current_info.last_synced_session_id if current_info else None,
        )
        self._save_current_session_info(game_title, new_info)

        # Prune intermediate sessions
        self.prune_intermediate_sessions(game_title)

        log.info(f"Created session {new_session.session_id[:8]}... for {game_title}")
        return new_session

    def migrate_existing_backup(self, game_title: str) -> SaveSession | None:
        """Migrate an existing backup (without session tracking) to session format.

        Creates a root session from existing backup files.
        Returns the new session, or None if no backup exists.
        """
        game_backup_path = self._get_game_backup_path(game_title)

        if not game_backup_path.exists():
            return None

        # Check if already migrated
        if self.has_session_tracking(game_title):
            log.debug(f"Game {game_title} already has session tracking")
            return None

        # Check if there are actual save files (not just session system files)
        has_save_files = False
        for item in game_backup_path.iterdir():
            if not self._is_session_system_file(item.name):
                has_save_files = True
                break

        if not has_save_files:
            return None

        # Create root session (no parent)
        root_session = SaveSession.create_new(parent_session_id=None)
        root_session.is_synced = True  # Assume existing backup is synced

        # Create sessions directory
        sessions_dir = self._get_sessions_dir(game_title)
        sessions_dir.mkdir(parents=True, exist_ok=True)

        # Move save files to session folder
        session_path = self._get_session_path(game_title, root_session.session_id)
        session_path.mkdir(parents=True, exist_ok=True)

        for item in game_backup_path.iterdir():
            if self._is_session_system_file(item.name):
                continue
            if item.is_dir():
                shutil.copytree(item, session_path / item.name)
                shutil.rmtree(item)
            else:
                shutil.copy2(item, session_path / item.name)
                item.unlink()

        # Create session history
        tree = SessionTree(game_title=game_title)
        tree.add_session(root_session)
        self._save_session_history(game_title, tree)

        # Create current session pointer
        current_info = CurrentSessionInfo(
            current_session_id=root_session.session_id,
            last_synced_session_id=root_session.session_id,
        )
        self._save_current_session_info(game_title, current_info)

        log.info(f"Migrated existing backup for {game_title} to session {root_session.session_id[:8]}...")
        return root_session

    def check_for_conflict(self, game_title: str) -> ConflictInfo | None:
        """Check if there's a save conflict for a game.

        Should be called before restoring saves at startup or launching a game.
        Merges session histories from all machines to detect diverged branches.

        Returns ConflictInfo if there's a conflict, None otherwise.
        """
        # Load merged history from all machines
        tree = self._load_merged_session_history(game_title)
        if tree is None:
            return None

        # Get this machine's current session
        current_info = self._load_current_session_info(game_title)  # This machine only
        if current_info is None:
            return None

        local_session = tree.get_session(current_info.current_session_id)
        if local_session is None:
            return None

        # Get all machines' current sessions to find other branch tips
        all_current = self._get_all_current_sessions(game_title)

        # Find all branch tips (current sessions from all machines)
        other_tips = []
        for hostname, info in all_current.items():
            if hostname == self._machine_name:
                continue  # Skip our own
            tip_session = tree.get_session(info.current_session_id)
            if tip_session is None:
                continue
            # Check if local is ancestor of this tip (fast-forward possible)
            if tree.is_ancestor_of(local_session.session_id, tip_session.session_id):
                continue
            # Check if this tip is ancestor of local (we're ahead, no conflict)
            if tree.is_ancestor_of(tip_session.session_id, local_session.session_id):
                continue
            # Divergence detected
            other_tips.append(tip_session)

        if not other_tips:
            return None

        # Pick the most recent other tip as the backup session
        backup_session = max(other_tips, key=lambda s: s.timestamp)

        # Find common ancestor
        common_ancestor_id = tree.find_common_ancestor(
            local_session.session_id,
            backup_session.session_id
        )
        common_ancestor = tree.get_session(common_ancestor_id) if common_ancestor_id else None

        return ConflictInfo(
            local_session=local_session,
            backup_session=backup_session,
            common_ancestor_id=common_ancestor_id,
            common_ancestor=common_ancestor,
        )

    def resolve_conflict(self, game_title: str, chosen_id: str, discarded_id: str):
        """Resolve a conflict by choosing one branch.

        Args:
            game_title: The game title
            chosen_id: Session ID to keep and continue from
            discarded_id: Session ID to archive
        """
        # Load this machine's history (or create from merged if we don't have one)
        tree = self._load_session_history(game_title)
        if tree is None:
            tree = self._load_merged_session_history(game_title)
        if tree is None:
            return

        # Archive the discarded branch
        tree.archived_branches.append(discarded_id)
        self._save_session_history(game_title, tree)

        # Update current session to chosen branch
        current_info = self._load_current_session_info(game_title)
        new_info = CurrentSessionInfo(
            current_session_id=chosen_id,
            last_synced_session_id=chosen_id,  # Reset sync point
        )
        self._save_current_session_info(game_title, new_info)

        # Prune all sessions except the chosen one
        self._prune_all_except(game_title, chosen_id)

        log.info(f"Resolved conflict for {game_title}: chose {chosen_id[:8]}..., archived {discarded_id[:8]}...")

    def _prune_all_except(self, game_title: str, keep_session_id: str):
        """Remove all session folders except the specified one."""
        sessions_dir = self._get_sessions_dir(game_title)
        if not sessions_dir.exists():
            return

        for item in sessions_dir.iterdir():
            if item.is_dir() and item.name != keep_session_id:
                shutil.rmtree(item)
                log.debug(f"Pruned session folder {item.name[:8]}...")

    def mark_session_synced(self, game_title: str, session_id: str):
        """Mark a session as synced (Nextcloud sync confirmed)."""
        tree = self._load_session_history(game_title)
        if tree is None:
            return

        session = tree.get_session(session_id)
        if session:
            session.is_synced = True
            self._save_session_history(game_title, tree)

        # Update last synced pointer
        current_info = self._load_current_session_info(game_title)
        if current_info:
            current_info.last_synced_session_id = session_id
            self._save_current_session_info(game_title, current_info)

    def prune_intermediate_sessions(self, game_title: str):
        """Prune intermediate sessions, keeping only current and last synced.

        This implements the pruning heuristic:
        - Keep current session (branch tip)
        - Keep last synced session (potential common ancestor for conflicts)
        - Remove everything in between
        """
        current_info = self._load_current_session_info(game_title)
        if current_info is None:
            return

        sessions_to_keep = {current_info.current_session_id}
        if current_info.last_synced_session_id:
            sessions_to_keep.add(current_info.last_synced_session_id)

        sessions_dir = self._get_sessions_dir(game_title)
        if not sessions_dir.exists():
            return

        for item in sessions_dir.iterdir():
            if item.is_dir() and item.name not in sessions_to_keep:
                shutil.rmtree(item)
                log.debug(f"Pruned intermediate session {item.name[:8]}... for {game_title}")

    def restore_session_files(self, game_title: str, session_id: str) -> bool:
        """Restore save files from a session to the main backup location.

        This copies files from sessions/<session_id>/ to the game backup root
        so Ludusavi can restore them.

        Returns True if successful, False otherwise.
        """
        session_path = self._get_session_path(game_title, session_id)
        game_backup_path = self._get_game_backup_path(game_title)

        if not session_path.exists():
            log.warning(f"Session folder does not exist: {session_path}")
            return False

        # Copy session files to main backup location
        for item in session_path.iterdir():
            dest = game_backup_path / item.name
            if item.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(item, dest)
            else:
                shutil.copy2(item, dest)

        log.info(f"Restored session files for {game_title} from {session_id[:8]}...")
        return True

    def get_games_with_backups(self) -> list[str]:
        """Get list of games that have backups (returns actual game titles)."""
        backup_path = self._get_backup_path()
        if not backup_path.exists():
            return []

        games = []
        for item in backup_path.iterdir():
            if item.is_dir():
                # Try to get actual title from history file
                actual_title = self._get_game_title_from_backup(item.name)
                games.append(actual_title or item.name)
        return games

    def _get_game_title_from_backup(self, folder_name: str) -> str | None:
        """Get the actual game title from a backup folder's history file."""
        backup_path = self._get_backup_path() / folder_name

        # Look for any history file to get the real title
        for history_file in backup_path.glob("history_*.json"):
            try:
                with open(history_file) as f:
                    data = json.load(f)
                    if "game_title" in data:
                        return data["game_title"]
            except (json.JSONDecodeError, OSError):
                continue
        return None

    def get_sync_state(self, game_title: str) -> tuple[SyncState, ConflictInfo | None]:
        """Get the sync state between local and backup for a game.

        Returns a tuple of (SyncState, ConflictInfo or None).
        ConflictInfo is only populated when state is CONFLICT.
        """
        # Check if this machine has unsaved local changes (game was launched)
        has_local_changes = self.needs_backup(game_title)

        # Check if backup exists at all
        game_backup_path = self._get_game_backup_path(game_title)
        if not game_backup_path.exists():
            # No backup - if we have local changes, need backup
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.NO_BACKUP, None

        # Check if backup directory is empty (no actual backup)
        if not any(game_backup_path.iterdir()):
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.NO_BACKUP, None

        # Check if session tracking exists
        if not self.has_session_tracking(game_title):
            # Backup exists but no session tracking - legacy backup
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Load merged history from all machines
        tree = self._load_merged_session_history(game_title)
        if tree is None:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Get this machine's current session
        current_info = self._load_current_session_info(game_title)
        if current_info is None:
            # No local session info - we need to sync from backup
            # Find the most recent session from other machines
            all_current = self._get_all_current_sessions(game_title)
            if all_current:
                if has_local_changes:
                    return SyncState.CONFLICT, None  # Local played but backup ahead
                return SyncState.BACKUP_AHEAD, None
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        local_session = tree.get_session(current_info.current_session_id)
        if local_session is None:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Get all machines' current sessions to find other branch tips
        all_current = self._get_all_current_sessions(game_title)

        # Find the most recent session from other machines
        other_tip: SaveSession | None = None
        other_tip_info: CurrentSessionInfo | None = None

        for hostname, info in all_current.items():
            if hostname == self._machine_name:
                continue
            tip_session = tree.get_session(info.current_session_id)
            if tip_session is None:
                continue
            if other_tip is None or tip_session.timestamp > other_tip.timestamp:
                other_tip = tip_session
                other_tip_info = info

        # No other machines have sessions
        if other_tip is None:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Same session - in sync
        if local_session.session_id == other_tip.session_id:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Check ancestry relationships
        local_is_ancestor = tree.is_ancestor_of(local_session.session_id, other_tip.session_id)
        other_is_ancestor = tree.is_ancestor_of(other_tip.session_id, local_session.session_id)

        if local_is_ancestor and not other_is_ancestor:
            # Local is ancestor of backup - backup is ahead (fast-forward)
            if has_local_changes:
                return SyncState.CONFLICT, None  # Local played but backup ahead
            return SyncState.BACKUP_AHEAD, None

        if other_is_ancestor and not local_is_ancestor:
            # Backup is ancestor of local - local is ahead
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        if local_is_ancestor and other_is_ancestor:
            # Both are ancestors of each other - same branch
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Check if the other session was already resolved (archived)
        local_tree = self._load_session_history(game_title)
        if local_tree and other_tip.session_id in local_tree.archived_branches:
            # Other session was archived during conflict resolution
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Neither is ancestor - divergence/conflict
        common_ancestor_id = tree.find_common_ancestor(
            local_session.session_id,
            other_tip.session_id
        )
        common_ancestor = tree.get_session(common_ancestor_id) if common_ancestor_id else None

        conflict_info = ConflictInfo(
            local_session=local_session,
            backup_session=other_tip,
            common_ancestor_id=common_ancestor_id,
            common_ancestor=common_ancestor,
        )

        return SyncState.CONFLICT, conflict_info

    def get_backup_session_id(self, game_title: str) -> str | None:
        """Get the most recent session ID from other machines (for restore)."""
        tree = self._load_merged_session_history(game_title)
        if tree is None:
            return None

        all_current = self._get_all_current_sessions(game_title)
        other_tip: SaveSession | None = None

        for hostname, info in all_current.items():
            if hostname == self._machine_name:
                continue
            tip_session = tree.get_session(info.current_session_id)
            if tip_session is None:
                continue
            if other_tip is None or tip_session.timestamp > other_tip.timestamp:
                other_tip = tip_session

        return other_tip.session_id if other_tip else None

    def update_local_session_to(self, game_title: str, session_id: str):
        """Update this machine's current session pointer to a specific session.

        Used after restoring from backup to sync the local pointer.
        """
        tree = self._load_merged_session_history(game_title)
        if tree is None:
            return

        session = tree.get_session(session_id)
        if session is None:
            log.warning(f"Cannot update to non-existent session {session_id}")
            return

        # Ensure we have a local history file
        local_tree = self._load_session_history(game_title)
        if local_tree is None:
            local_tree = SessionTree(game_title=game_title)

        # Add the session to our local tree if not present
        if session_id not in local_tree.sessions:
            local_tree.add_session(session)
            self._save_session_history(game_title, local_tree)

        # Update current session pointer
        current_info = self._load_current_session_info(game_title)
        new_info = CurrentSessionInfo(
            current_session_id=session_id,
            last_synced_session_id=session_id,
        )
        self._save_current_session_info(game_title, new_info)

        log.info(f"Updated local session for {game_title} to {session_id[:8]}...")
