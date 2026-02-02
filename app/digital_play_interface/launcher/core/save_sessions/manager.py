"""Session manager for save sync tracking."""

import json
import logging
import shutil
from pathlib import Path

from ..config import Config
from .models import (
    SyncState,
    SaveSession,
    ConflictInfo,
    SessionTree,
    CurrentSessionInfo,
)
from .utils import sanitize_game_title, get_machine_id, get_machine_name

log = logging.getLogger("launcher.save_sessions")


class SessionManager:
    """Manages save session tracking for conflict detection."""

    SESSIONS_DIR = "sessions"

    def __init__(self, config: Config | None = None):
        self.config = config or Config()
        self._machine_id = get_machine_id()
        self._machine_name = get_machine_name()

    # --- Path helpers ---

    def _get_backup_path(self) -> Path:
        return Path(self.config.ludusavi_backup_path).expanduser()

    def _get_game_backup_path(self, game_title: str) -> Path:
        return self._get_backup_path() / sanitize_game_title(game_title)

    def _get_sessions_dir(self, game_title: str) -> Path:
        return self._get_game_backup_path(game_title) / self.SESSIONS_DIR

    def _get_session_path(self, game_title: str, session_id: str) -> Path:
        return self._get_sessions_dir(game_title) / session_id

    def _get_needs_backup_flag_path(self, game_title: str) -> Path:
        return self._get_game_backup_path(game_title) / f"needs_backup_{self._machine_name}.flag"

    def _get_current_session_filename(self, hostname: str | None = None) -> str:
        return f"current_{hostname or self._machine_name}.json"

    def _get_history_filename(self, hostname: str | None = None) -> str:
        return f"history_{hostname or self._machine_name}.json"

    def _is_session_system_file(self, filename: str) -> bool:
        if filename == self.SESSIONS_DIR:
            return True
        if filename.startswith("current_") and filename.endswith(".json"):
            return True
        if filename.startswith("history_") and filename.endswith(".json"):
            return True
        if filename.startswith("needs_backup_") and filename.endswith(".flag"):
            return True
        return False

    # --- Dirty flag methods ---

    def set_needs_backup(self, game_title: str) -> None:
        flag_path = self._get_needs_backup_flag_path(game_title)
        flag_path.parent.mkdir(parents=True, exist_ok=True)
        flag_path.touch()
        log.info(f"Created needs_backup flag for {game_title}")

    def needs_backup(self, game_title: str) -> bool:
        return self._get_needs_backup_flag_path(game_title).exists()

    def clear_needs_backup(self, game_title: str) -> None:
        flag_path = self._get_needs_backup_flag_path(game_title)
        if flag_path.exists():
            flag_path.unlink()
            log.info(f"Cleared needs_backup flag for {game_title}")

    # --- File I/O ---

    def _load_current_session_info(self, game_title: str, machine_id: str | None = None) -> CurrentSessionInfo | None:
        filename = self._get_current_session_filename(machine_id)
        path = self._get_game_backup_path(game_title) / filename
        if not path.exists():
            return None
        try:
            with open(path) as f:
                return CurrentSessionInfo.from_dict(json.load(f))
        except (json.JSONDecodeError, KeyError, OSError) as e:
            log.warning(f"Failed to load current session info: {e}")
            return None

    def _save_current_session_info(self, game_title: str, info: CurrentSessionInfo):
        filename = self._get_current_session_filename()
        path = self._get_game_backup_path(game_title) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump(info.to_dict(), f, indent=2)

    def _load_session_history(self, game_title: str, machine_id: str | None = None) -> SessionTree | None:
        filename = self._get_history_filename(machine_id)
        path = self._get_game_backup_path(game_title) / filename
        if not path.exists():
            return None
        try:
            with open(path) as f:
                return SessionTree.from_dict(json.load(f))
        except (json.JSONDecodeError, KeyError, OSError) as e:
            log.warning(f"Failed to load session history: {e}")
            return None

    def _save_session_history(self, game_title: str, tree: SessionTree):
        filename = self._get_history_filename()
        path = self._get_game_backup_path(game_title) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump(tree.to_dict(), f, indent=2)

    def _get_all_hostnames(self, game_title: str) -> list[str]:
        game_backup_path = self._get_game_backup_path(game_title)
        if not game_backup_path.exists():
            return []

        hostnames = set()
        for item in game_backup_path.iterdir():
            if item.name.startswith("current_") and item.name.endswith(".json"):
                hostnames.add(item.name[8:-5])
            elif item.name.startswith("history_") and item.name.endswith(".json"):
                hostnames.add(item.name[8:-5])
        return list(hostnames)

    def _load_merged_session_history(self, game_title: str) -> SessionTree | None:
        hostnames = self._get_all_hostnames(game_title)
        if not hostnames:
            return None

        merged_tree = SessionTree(game_title=game_title)
        for hostname in hostnames:
            tree = self._load_session_history(game_title, hostname)
            if tree:
                for session_id, session in tree.sessions.items():
                    if session_id not in merged_tree.sessions:
                        merged_tree.sessions[session_id] = session
                for archived_id in tree.archived_branches:
                    if archived_id not in merged_tree.archived_branches:
                        merged_tree.archived_branches.append(archived_id)

        return merged_tree if merged_tree.sessions else None

    def _get_all_current_sessions(self, game_title: str) -> dict[str, CurrentSessionInfo]:
        result = {}
        for hostname in self._get_all_hostnames(game_title):
            info = self._load_current_session_info(game_title, hostname)
            if info:
                result[hostname] = info
        return result

    # --- Public API ---

    def has_session_tracking(self, game_title: str) -> bool:
        return len(self._get_all_hostnames(game_title)) > 0

    def get_games_with_backups(self) -> list[str]:
        backup_path = self._get_backup_path()
        if not backup_path.exists():
            return []

        games = []
        for item in backup_path.iterdir():
            if item.is_dir():
                actual_title = self._get_game_title_from_backup(item.name)
                games.append(actual_title or item.name)
        return games

    def _get_game_title_from_backup(self, folder_name: str) -> str | None:
        backup_path = self._get_backup_path() / folder_name
        for history_file in backup_path.glob("history_*.json"):
            try:
                with open(history_file) as f:
                    data = json.load(f)
                    if "game_title" in data:
                        return data["game_title"]
            except (json.JSONDecodeError, OSError):
                continue
        return None

    def create_session(self, game_title: str) -> SaveSession | None:
        """Create a new session after a backup."""
        game_backup_path = self._get_game_backup_path(game_title)
        if not game_backup_path.exists():
            log.warning(f"No backup exists for {game_title}")
            return None

        tree = self._load_merged_session_history(game_title)
        current_info = self._load_current_session_info(game_title)

        if tree is None:
            return self.migrate_existing_backup(game_title)

        parent_id = current_info.current_session_id if current_info else None
        new_session = SaveSession.create_new(parent_session_id=parent_id)

        session_path = self._get_session_path(game_title, new_session.session_id)
        session_path.mkdir(parents=True, exist_ok=True)

        # Copy save files to session folder
        for item in game_backup_path.iterdir():
            if self._is_session_system_file(item.name):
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
            if self._is_session_system_file(item.name):
                continue
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()

        tree.add_session(new_session)
        self._save_session_history(game_title, tree)

        new_info = CurrentSessionInfo(
            current_session_id=new_session.session_id,
            last_synced_session_id=current_info.last_synced_session_id if current_info else None,
        )
        self._save_current_session_info(game_title, new_info)
        self.prune_intermediate_sessions(game_title)

        log.info(f"Created session {new_session.session_id[:8]}... for {game_title}")
        return new_session

    def migrate_existing_backup(self, game_title: str) -> SaveSession | None:
        """Migrate a legacy backup to session format."""
        game_backup_path = self._get_game_backup_path(game_title)
        if not game_backup_path.exists():
            return None

        if self.has_session_tracking(game_title):
            return None

        has_save_files = any(
            not self._is_session_system_file(item.name)
            for item in game_backup_path.iterdir()
        )
        if not has_save_files:
            return None

        root_session = SaveSession.create_new(parent_session_id=None)
        root_session.is_synced = True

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

        tree = SessionTree(game_title=game_title)
        tree.add_session(root_session)
        self._save_session_history(game_title, tree)

        current_info = CurrentSessionInfo(
            current_session_id=root_session.session_id,
            last_synced_session_id=root_session.session_id,
        )
        self._save_current_session_info(game_title, current_info)

        log.info(f"Migrated backup for {game_title} to session {root_session.session_id[:8]}...")
        return root_session

    def restore_session_files(self, game_title: str, session_id: str) -> bool:
        """Copy session files to main backup location for Ludusavi restore."""
        session_path = self._get_session_path(game_title, session_id)
        game_backup_path = self._get_game_backup_path(game_title)

        if not session_path.exists():
            log.warning(f"Session folder does not exist: {session_path}")
            return False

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

    def resolve_conflict(self, game_title: str, chosen_id: str, discarded_id: str):
        """Resolve a conflict by choosing one branch."""
        tree = self._load_session_history(game_title)
        if tree is None:
            tree = self._load_merged_session_history(game_title)
        if tree is None:
            return

        tree.archived_branches.append(discarded_id)
        self._save_session_history(game_title, tree)

        new_info = CurrentSessionInfo(
            current_session_id=chosen_id,
            last_synced_session_id=chosen_id,
        )
        self._save_current_session_info(game_title, new_info)
        self._prune_all_except(game_title, chosen_id)

        log.info(f"Resolved conflict: chose {chosen_id[:8]}..., archived {discarded_id[:8]}...")

    def _prune_all_except(self, game_title: str, keep_session_id: str):
        sessions_dir = self._get_sessions_dir(game_title)
        if not sessions_dir.exists():
            return
        for item in sessions_dir.iterdir():
            if item.is_dir() and item.name != keep_session_id:
                shutil.rmtree(item)

    def prune_intermediate_sessions(self, game_title: str):
        """Keep only current and last synced sessions."""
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

    def update_local_session_to(self, game_title: str, session_id: str):
        """Update local session pointer after restore."""
        tree = self._load_merged_session_history(game_title)
        if tree is None:
            return

        session = tree.get_session(session_id)
        if session is None:
            log.warning(f"Cannot update to non-existent session {session_id}")
            return

        local_tree = self._load_session_history(game_title)
        if local_tree is None:
            local_tree = SessionTree(game_title=game_title)

        if session_id not in local_tree.sessions:
            local_tree.add_session(session)
            self._save_session_history(game_title, local_tree)

        new_info = CurrentSessionInfo(
            current_session_id=session_id,
            last_synced_session_id=session_id,
        )
        self._save_current_session_info(game_title, new_info)
        log.info(f"Updated local session for {game_title} to {session_id[:8]}...")

    def get_backup_session_id(self, game_title: str) -> str | None:
        """Get most recent session ID from other machines."""
        tree = self._load_merged_session_history(game_title)
        if tree is None:
            return None

        all_current = self._get_all_current_sessions(game_title)
        other_tip = None

        for hostname, info in all_current.items():
            if hostname == self._machine_name:
                continue
            tip_session = tree.get_session(info.current_session_id)
            if tip_session and (other_tip is None or tip_session.timestamp > other_tip.timestamp):
                other_tip = tip_session

        return other_tip.session_id if other_tip else None

    def check_for_conflict(self, game_title: str) -> ConflictInfo | None:
        """Check if there's a save conflict (diverged branches)."""
        tree = self._load_merged_session_history(game_title)
        if tree is None:
            return None

        current_info = self._load_current_session_info(game_title)
        if current_info is None:
            return None

        local_session = tree.get_session(current_info.current_session_id)
        if local_session is None:
            return None

        all_current = self._get_all_current_sessions(game_title)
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
        common_ancestor_id = tree.find_common_ancestor(
            local_session.session_id,
            backup_session.session_id
        )

        return ConflictInfo(
            local_session=local_session,
            backup_session=backup_session,
            common_ancestor_id=common_ancestor_id,
            common_ancestor=tree.get_session(common_ancestor_id) if common_ancestor_id else None,
        )

    def get_sync_state(self, game_title: str) -> tuple[SyncState, ConflictInfo | None]:
        """Get sync state between local and backup."""
        has_local_changes = self.needs_backup(game_title)
        game_backup_path = self._get_game_backup_path(game_title)

        # No backup exists
        if not game_backup_path.exists() or not any(game_backup_path.iterdir()):
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.NO_BACKUP, None

        # Legacy backup (no session tracking)
        if not self.has_session_tracking(game_title):
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        tree = self._load_merged_session_history(game_title)
        if tree is None:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        current_info = self._load_current_session_info(game_title)
        if current_info is None:
            all_current = self._get_all_current_sessions(game_title)
            if all_current:
                if has_local_changes:
                    return SyncState.CONFLICT, None
                return SyncState.BACKUP_AHEAD, None
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        local_session = tree.get_session(current_info.current_session_id)
        if local_session is None:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Find other machine's most recent session
        all_current = self._get_all_current_sessions(game_title)
        other_tip = None
        for hostname, info in all_current.items():
            if hostname == self._machine_name:
                continue
            tip = tree.get_session(info.current_session_id)
            if tip and (other_tip is None or tip.timestamp > other_tip.timestamp):
                other_tip = tip

        if other_tip is None:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        if local_session.session_id == other_tip.session_id:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Check ancestry
        local_is_ancestor = tree.is_ancestor_of(local_session.session_id, other_tip.session_id)
        other_is_ancestor = tree.is_ancestor_of(other_tip.session_id, local_session.session_id)

        if local_is_ancestor and not other_is_ancestor:
            if has_local_changes:
                return SyncState.CONFLICT, None
            return SyncState.BACKUP_AHEAD, None

        if other_is_ancestor:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Check if already resolved
        local_tree = self._load_session_history(game_title)
        if local_tree and other_tip.session_id in local_tree.archived_branches:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        # Diverged - conflict
        common_ancestor_id = tree.find_common_ancestor(
            local_session.session_id, other_tip.session_id
        )
        conflict_info = ConflictInfo(
            local_session=local_session,
            backup_session=other_tip,
            common_ancestor_id=common_ancestor_id,
            common_ancestor=tree.get_session(common_ancestor_id) if common_ancestor_id else None,
        )
        return SyncState.CONFLICT, conflict_info
