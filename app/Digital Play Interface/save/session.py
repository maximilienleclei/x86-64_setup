"""Cross-machine save session tracking and conflict detection."""

import json
import os
import shutil
import socket
import tempfile
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum, auto
from pathlib import Path

from .ludusavi import sanitize_game_title


def atomic_write(path: Path, data: str | bytes):
    """Write data to a file atomically using a temp file + rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, mode) as f:
            f.write(data)
        os.rename(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


# === Models ===

class SyncState(Enum):
    NO_BACKUP = auto()
    SYNCED = auto()
    LOCAL_AHEAD = auto()
    BACKUP_AHEAD = auto()
    CONFLICT = auto()


@dataclass
class SaveSession:
    session_id: str
    parent_session_id: str | None
    machine_id: str
    machine_name: str
    timestamp: str
    is_synced: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "SaveSession":
        return cls(**data)

    @classmethod
    def create_new(cls, parent_session_id: str | None = None) -> "SaveSession":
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
    local_session: SaveSession
    backup_session: SaveSession
    common_ancestor_id: str | None
    common_ancestor: SaveSession | None = None

    def local_is_newer(self) -> bool:
        return self.local_session.timestamp > self.backup_session.timestamp


@dataclass
class CurrentSessionInfo:
    current_session_id: str
    last_synced_session_id: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "CurrentSessionInfo":
        return cls(
            current_session_id=data["current_session_id"],
            last_synced_session_id=data.get("last_synced_session_id"),
        )


@dataclass
class SessionTree:
    game_title: str
    sessions: dict[str, SaveSession] = field(default_factory=dict)
    archived_branches: list[str] = field(default_factory=list)

    def add_session(self, session: SaveSession):
        self.sessions[session.session_id] = session

    def get_session(self, session_id: str) -> SaveSession | None:
        return self.sessions.get(session_id)

    def get_ancestors(self, session_id: str) -> list[str]:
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
        if potential_ancestor_id == session_id:
            return True
        return potential_ancestor_id in self.get_ancestors(session_id)

    def find_common_ancestor(self, session_a_id: str, session_b_id: str) -> str | None:
        ancestors_a = set(self.get_ancestors(session_a_id))
        ancestors_a.add(session_a_id)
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
        return {
            "game_title": self.game_title,
            "sessions": {k: v.to_dict() for k, v in self.sessions.items()},
            "archived_branches": self.archived_branches,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "SessionTree":
        tree = cls(game_title=data["game_title"])
        tree.sessions = {k: SaveSession.from_dict(v) for k, v in data.get("sessions", {}).items()}
        tree.archived_branches = data.get("archived_branches", [])
        return tree


# === Utilities ===

def get_machine_id() -> str:
    machine_id_file = Path("/etc/machine-id")
    if machine_id_file.exists():
        try:
            return machine_id_file.read_text().strip()
        except OSError:
            pass
    # Fallback: generate and store locally
    config_dir = Path.home() / ".config" / "digital_play_interface"
    local_id_file = config_dir / "machine_id"
    if local_id_file.exists():
        return local_id_file.read_text().strip()
    config_dir.mkdir(parents=True, exist_ok=True)
    new_id = str(uuid.uuid4())
    local_id_file.write_text(new_id)
    return new_id


def get_machine_name() -> str:
    return socket.gethostname()


# === Storage ===

class SessionStorage:
    SESSIONS_DIR = "session"
    DISCARDED_DIR = "discarded"  # The branch last given up in a conflict (see resolve_conflict)

    def __init__(self, backup_base_path: Path, machine_name: str):
        self._backup_base_path = backup_base_path
        self._machine_name = machine_name

    def get_game_backup_path(self, game_title: str) -> Path:
        return self._backup_base_path / sanitize_game_title(game_title)

    def get_sessions_dir(self, game_title: str) -> Path:
        return self.get_game_backup_path(game_title) / self.SESSIONS_DIR

    def get_session_path(self, game_title: str, session_id: str) -> Path:
        return self.get_sessions_dir(game_title) / session_id

    def _get_current_filename(self, hostname: str | None = None) -> str:
        return f"current_{hostname or self._machine_name}.json"

    def _get_history_filename(self, hostname: str | None = None) -> str:
        return f"history_{hostname or self._machine_name}.json"

    def is_session_system_file(self, filename: str) -> bool:
        if filename in (self.SESSIONS_DIR, self.DISCARDED_DIR):
            return True
        if filename.startswith("current_") and filename.endswith(".json"):
            return True
        if filename.startswith("history_") and filename.endswith(".json"):
            return True
        if filename.startswith("needs_backup_") and filename.endswith(".flag"):
            return True
        if filename.startswith("status_history_") and filename.endswith(".json"):
            return True
        return False

    def load_current_session_info(self, game_title: str, hostname: str | None = None) -> CurrentSessionInfo | None:
        path = self.get_game_backup_path(game_title) / self._get_current_filename(hostname)
        if not path.exists():
            return None
        try:
            return CurrentSessionInfo.from_dict(json.loads(path.read_text()))
        except (json.JSONDecodeError, KeyError, OSError):
            return None

    def save_current_session_info(self, game_title: str, info: CurrentSessionInfo):
        path = self.get_game_backup_path(game_title) / self._get_current_filename()
        atomic_write(path, json.dumps(info.to_dict(), indent=2))

    def load_session_history(self, game_title: str, hostname: str | None = None) -> SessionTree | None:
        path = self.get_game_backup_path(game_title) / self._get_history_filename(hostname)
        if not path.exists():
            return None
        try:
            return SessionTree.from_dict(json.loads(path.read_text()))
        except (json.JSONDecodeError, KeyError, OSError):
            return None

    def save_session_history(self, game_title: str, tree: SessionTree):
        path = self.get_game_backup_path(game_title) / self._get_history_filename()
        atomic_write(path, json.dumps(tree.to_dict(), indent=2))

    def get_all_hostnames(self, game_title: str) -> list[str]:
        game_backup_path = self.get_game_backup_path(game_title)
        if not game_backup_path.exists():
            return []
        hostnames = set()
        for item in game_backup_path.iterdir():
            if item.name.startswith("current_") and item.name.endswith(".json"):
                hostnames.add(item.name[8:-5])
            elif item.name.startswith("history_") and item.name.endswith(".json"):
                hostnames.add(item.name[8:-5])
        return list(hostnames)

    def load_merged_session_history(self, game_title: str) -> SessionTree | None:
        hostnames = self.get_all_hostnames(game_title)
        if not hostnames:
            return None
        merged_tree = SessionTree(game_title=game_title)
        for hostname in hostnames:
            tree = self.load_session_history(game_title, hostname)
            if tree:
                for session_id, session in tree.sessions.items():
                    if session_id not in merged_tree.sessions:
                        merged_tree.sessions[session_id] = session
                for archived_id in tree.archived_branches:
                    if archived_id not in merged_tree.archived_branches:
                        merged_tree.archived_branches.append(archived_id)
        return merged_tree if merged_tree.sessions else None

    def get_all_current_sessions(self, game_title: str) -> dict[str, CurrentSessionInfo]:
        result = {}
        for hostname in self.get_all_hostnames(game_title):
            info = self.load_current_session_info(game_title, hostname)
            if info:
                result[hostname] = info
        return result

    # --- Dirty flag (needs_backup) ---

    def _get_dirty_flag_path(self, game_title: str) -> Path:
        return self.get_game_backup_path(game_title) / f"needs_backup_{self._machine_name}.flag"

    def needs_backup(self, game_title: str) -> bool:
        """Check if game has unsaved local changes (dirty flag exists)."""
        return self._get_dirty_flag_path(game_title).exists()

    def set_needs_backup(self, game_title: str):
        """Mark game as having unsaved local changes (create dirty flag)."""
        flag_path = self._get_dirty_flag_path(game_title)
        flag_path.parent.mkdir(parents=True, exist_ok=True)
        flag_path.touch()

    def clear_needs_backup(self, game_title: str):
        """Clear the dirty flag after successful backup."""
        flag_path = self._get_dirty_flag_path(game_title)
        if flag_path.exists():
            flag_path.unlink()

    # --- Status history ---

    def _get_status_history_path(self, game_title: str) -> Path:
        return self.get_game_backup_path(game_title) / f"status_history_{self._machine_name}.json"

    def load_status_history(self, game_title: str) -> list[dict]:
        """Load persisted status history entries for a game."""
        path = self._get_status_history_path(game_title)
        if not path.exists():
            return []
        try:
            return json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return []

    def append_status_history(self, game_title: str, status_text: str):
        """Append a status entry (the whole history is kept)."""
        history = self.load_status_history(game_title)
        history.append({
            "timestamp": datetime.now().isoformat(),
            "status": status_text,
        })
        path = self._get_status_history_path(game_title)
        atomic_write(path, json.dumps(history))


# === Tracker ===

class SessionTracker:
    def __init__(self, storage: SessionStorage):
        self._storage = storage

    def create_session(self, game_title: str) -> SaveSession | None:
        game_backup_path = self._storage.get_game_backup_path(game_title)
        if not game_backup_path.exists():
            return None

        tree = self._storage.load_merged_session_history(game_title)
        current_info = self._storage.load_current_session_info(game_title)

        if tree is None:
            return self._migrate_existing_backup(game_title)

        # Nothing was backed up (Ludusavi found no saves): no session. An empty
        # one would become the newest and be "restored" by the other machines.
        if all(self._storage.is_session_system_file(item.name) for item in game_backup_path.iterdir()):
            return None

        parent_id = current_info.current_session_id if current_info else None
        new_session = SaveSession.create_new(parent_session_id=parent_id)

        session_path = self._storage.get_session_path(game_title, new_session.session_id)
        session_path.mkdir(parents=True, exist_ok=True)

        # Copy save files to session folder
        for item in game_backup_path.iterdir():
            if self._storage.is_session_system_file(item.name):
                continue
            dest = session_path / item.name
            if item.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(item, dest)
            else:
                shutil.copy2(item, dest)

        # Clean up main backup location
        for item in game_backup_path.iterdir():
            if self._storage.is_session_system_file(item.name):
                continue
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()

        tree.add_session(new_session)
        self._storage.save_session_history(game_title, tree)

        new_info = CurrentSessionInfo(
            current_session_id=new_session.session_id,
            last_synced_session_id=current_info.last_synced_session_id if current_info else None,
        )
        self._storage.save_current_session_info(game_title, new_info)
        self._prune_old_sessions(game_title)
        return new_session

    def _prune_old_sessions(self, game_title: str):
        """Delete session snapshots that all devices have moved past.

        Finds sessions that are ancestors of every device's current tip
        and removes their on-disk snapshots (the tree metadata is kept).
        """
        tree = self._storage.load_merged_session_history(game_title)
        if tree is None:
            return

        all_current = self._storage.get_all_current_sessions(game_title)
        if not all_current:
            return

        tip_ids = {info.current_session_id for info in all_current.values()}

        # Ancestor sets for each tip — intersect to find common ancestors
        ancestor_sets = [set(tree.get_ancestors(tip_id)) for tip_id in tip_ids]
        safe_to_delete = ancestor_sets[0]
        for ancestors in ancestor_sets[1:]:
            safe_to_delete &= ancestors

        # Never delete a session a device is currently on
        safe_to_delete -= tip_ids

        if not safe_to_delete:
            return

        sessions_dir = self._storage.get_sessions_dir(game_title)
        if not sessions_dir.exists():
            return

        for item in sessions_dir.iterdir():
            if item.is_dir() and item.name in safe_to_delete:
                shutil.rmtree(item)

    def _migrate_existing_backup(self, game_title: str) -> SaveSession | None:
        game_backup_path = self._storage.get_game_backup_path(game_title)
        if not game_backup_path.exists():
            return None
        if len(self._storage.get_all_hostnames(game_title)) > 0:
            return None

        has_save_files = any(
            not self._storage.is_session_system_file(item.name)
            for item in game_backup_path.iterdir()
        )
        if not has_save_files:
            return None

        root_session = SaveSession.create_new(parent_session_id=None)
        root_session.is_synced = True

        session_path = self._storage.get_session_path(game_title, root_session.session_id)
        session_path.mkdir(parents=True, exist_ok=True)

        for item in game_backup_path.iterdir():
            if self._storage.is_session_system_file(item.name):
                continue
            if item.is_dir():
                shutil.copytree(item, session_path / item.name)
                shutil.rmtree(item)
            else:
                shutil.copy2(item, session_path / item.name)
                item.unlink()

        tree = SessionTree(game_title=game_title)
        tree.add_session(root_session)
        self._storage.save_session_history(game_title, tree)

        current_info = CurrentSessionInfo(
            current_session_id=root_session.session_id,
            last_synced_session_id=root_session.session_id,
        )
        self._storage.save_current_session_info(game_title, current_info)
        return root_session

    def restore_session_files(self, game_title: str, session_id: str) -> bool:
        session_path = self._storage.get_session_path(game_title, session_id)
        game_backup_path = self._storage.get_game_backup_path(game_title)

        if not session_path.exists():
            return False

        for item in session_path.iterdir():
            dest = game_backup_path / item.name
            if item.is_dir():
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(item, dest)
            else:
                shutil.copy2(item, dest)
        return True

    def resolve_conflict(self, game_title: str, chosen_id: str, discarded_id: str):
        tree = self._storage.load_session_history(game_title)
        if tree is None:
            tree = self._storage.load_merged_session_history(game_title)
        if tree is None:
            return

        tree.archived_branches.append(discarded_id)
        self._storage.save_session_history(game_title, tree)

        new_info = CurrentSessionInfo(current_session_id=chosen_id, last_synced_session_id=chosen_id)
        self._storage.save_current_session_info(game_title, new_info)

        # Prune all sessions except the chosen one. The discarded branch's saves
        # are kept aside (discarded/<id>, only the last one), in case the wrong
        # side was picked.
        sessions_dir = self._storage.get_sessions_dir(game_title)
        if sessions_dir.exists():
            discarded = sessions_dir / discarded_id
            if discarded.is_dir() and discarded_id != chosen_id:
                keep = self._storage.get_game_backup_path(game_title) / self._storage.DISCARDED_DIR
                shutil.rmtree(keep, ignore_errors=True)
                keep.mkdir(parents=True)
                discarded.rename(keep / discarded_id)
            for item in sessions_dir.iterdir():
                if item.is_dir() and item.name != chosen_id:
                    shutil.rmtree(item)

    def update_local_session_to(self, game_title: str, session_id: str):
        tree = self._storage.load_merged_session_history(game_title)
        if tree is None:
            return

        session = tree.get_session(session_id)
        if session is None:
            return

        local_tree = self._storage.load_session_history(game_title)
        if local_tree is None:
            local_tree = SessionTree(game_title=game_title)

        if session_id not in local_tree.sessions:
            local_tree.add_session(session)
            self._storage.save_session_history(game_title, local_tree)

        new_info = CurrentSessionInfo(current_session_id=session_id, last_synced_session_id=session_id)
        self._storage.save_current_session_info(game_title, new_info)


# === Analyzer ===

class SyncAnalyzer:
    def __init__(self, storage: SessionStorage, machine_name: str):
        self._storage = storage
        self._machine_name = machine_name

    def get_backup_session_id(self, game_title: str) -> str | None:
        tree = self._storage.load_merged_session_history(game_title)
        if tree is None:
            return None

        all_current = self._storage.get_all_current_sessions(game_title)
        other_tip = None

        for hostname, info in all_current.items():
            if hostname == self._machine_name:
                continue
            tip_session = tree.get_session(info.current_session_id)
            if tip_session and (other_tip is None or tip_session.timestamp > other_tip.timestamp):
                other_tip = tip_session

        return other_tip.session_id if other_tip else None

    def check_for_conflict(self, game_title: str) -> ConflictInfo | None:
        tree = self._storage.load_merged_session_history(game_title)
        if tree is None:
            return None

        current_info = self._storage.load_current_session_info(game_title)
        if current_info is None:
            return None

        local_session = tree.get_session(current_info.current_session_id)
        if local_session is None:
            return None

        all_current = self._storage.get_all_current_sessions(game_title)
        other_tips = []

        for hostname, info in all_current.items():
            if hostname == self._machine_name:
                continue
            tip_session = tree.get_session(info.current_session_id)
            if tip_session is None:
                continue
            if tree.is_ancestor_of(local_session.session_id, tip_session.session_id):
                continue
            if tree.is_ancestor_of(tip_session.session_id, local_session.session_id):
                continue
            other_tips.append(tip_session)

        if not other_tips:
            return None

        backup_session = max(other_tips, key=lambda s: s.timestamp)
        common_ancestor_id = tree.find_common_ancestor(local_session.session_id, backup_session.session_id)

        return ConflictInfo(
            local_session=local_session,
            backup_session=backup_session,
            common_ancestor_id=common_ancestor_id,
            common_ancestor=tree.get_session(common_ancestor_id) if common_ancestor_id else None,
        )

    def get_sync_state(self, game_title: str, has_local_changes: bool) -> tuple[SyncState, ConflictInfo | None]:
        game_backup_path = self._storage.get_game_backup_path(game_title)

        if not game_backup_path.exists() or not any(game_backup_path.iterdir()):
            return (SyncState.LOCAL_AHEAD if has_local_changes else SyncState.NO_BACKUP), None

        if len(self._storage.get_all_hostnames(game_title)) == 0:
            return (SyncState.LOCAL_AHEAD if has_local_changes else SyncState.SYNCED), None

        tree = self._storage.load_merged_session_history(game_title)
        if tree is None:
            return (SyncState.LOCAL_AHEAD if has_local_changes else SyncState.SYNCED), None

        current_info = self._storage.load_current_session_info(game_title)
        if current_info is None:
            all_current = self._storage.get_all_current_sessions(game_title)
            if all_current:
                return (SyncState.CONFLICT if has_local_changes else SyncState.BACKUP_AHEAD), None
            return (SyncState.LOCAL_AHEAD if has_local_changes else SyncState.SYNCED), None

        local_session = tree.get_session(current_info.current_session_id)
        if local_session is None:
            return (SyncState.LOCAL_AHEAD if has_local_changes else SyncState.SYNCED), None

        all_current = self._storage.get_all_current_sessions(game_title)
        other_tip = None
        for hostname, info in all_current.items():
            if hostname == self._machine_name:
                continue
            tip = tree.get_session(info.current_session_id)
            if tip and (other_tip is None or tip.timestamp > other_tip.timestamp):
                other_tip = tip

        if other_tip is None:
            return (SyncState.LOCAL_AHEAD if has_local_changes else SyncState.SYNCED), None

        if local_session.session_id == other_tip.session_id:
            return (SyncState.LOCAL_AHEAD if has_local_changes else SyncState.SYNCED), None

        local_is_ancestor = tree.is_ancestor_of(local_session.session_id, other_tip.session_id)
        other_is_ancestor = tree.is_ancestor_of(other_tip.session_id, local_session.session_id)

        if local_is_ancestor and not other_is_ancestor:
            return (SyncState.CONFLICT if has_local_changes else SyncState.BACKUP_AHEAD), None

        if other_is_ancestor:
            return (SyncState.LOCAL_AHEAD if has_local_changes else SyncState.SYNCED), None

        local_tree = self._storage.load_session_history(game_title)
        if local_tree and other_tip.session_id in local_tree.archived_branches:
            return (SyncState.LOCAL_AHEAD if has_local_changes else SyncState.SYNCED), None

        common_ancestor_id = tree.find_common_ancestor(local_session.session_id, other_tip.session_id)
        conflict_info = ConflictInfo(
            local_session=local_session,
            backup_session=other_tip,
            common_ancestor_id=common_ancestor_id,
            common_ancestor=tree.get_session(common_ancestor_id) if common_ancestor_id else None,
        )
        return SyncState.CONFLICT, conflict_info
