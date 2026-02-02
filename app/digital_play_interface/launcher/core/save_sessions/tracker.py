"""Session creation and restore operations."""

import logging
import shutil
from pathlib import Path

from .models import SaveSession, SessionTree, CurrentSessionInfo
from .storage import SessionStorage

log = logging.getLogger("launcher.save_sessions.tracker")


class SessionTracker:
    """Handles session creation, migration, and restoration."""

    def __init__(self, storage: SessionStorage):
        self._storage = storage

    def create_session(self, game_title: str) -> SaveSession | None:
        """Create a new session after a backup."""
        game_backup_path = self._storage.get_game_backup_path(game_title)
        if not game_backup_path.exists():
            log.warning(f"No backup exists for {game_title}")
            return None

        tree = self._storage.load_merged_session_history(game_title)
        current_info = self._storage.load_current_session_info(game_title)

        if tree is None:
            return self.migrate_existing_backup(game_title)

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

        log.info(f"Created session {new_session.session_id[:8]}... for {game_title}")
        return new_session

    def migrate_existing_backup(self, game_title: str) -> SaveSession | None:
        """Migrate a legacy backup to session format."""
        game_backup_path = self._storage.get_game_backup_path(game_title)
        if not game_backup_path.exists():
            return None

        if len(self._storage.get_all_hostnames(game_title)) > 0:
            return None  # Already has session tracking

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

        log.info(f"Migrated backup for {game_title} to session {root_session.session_id[:8]}...")
        return root_session

    def restore_session_files(self, game_title: str, session_id: str) -> bool:
        """Copy session files to main backup location for Ludusavi restore."""
        session_path = self._storage.get_session_path(game_title, session_id)
        game_backup_path = self._storage.get_game_backup_path(game_title)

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
        tree = self._storage.load_session_history(game_title)
        if tree is None:
            tree = self._storage.load_merged_session_history(game_title)
        if tree is None:
            return

        tree.archived_branches.append(discarded_id)
        self._storage.save_session_history(game_title, tree)

        new_info = CurrentSessionInfo(
            current_session_id=chosen_id,
            last_synced_session_id=chosen_id,
        )
        self._storage.save_current_session_info(game_title, new_info)
        self._prune_all_except(game_title, chosen_id)

        log.info(f"Resolved conflict: chose {chosen_id[:8]}..., archived {discarded_id[:8]}...")

    def _prune_all_except(self, game_title: str, keep_session_id: str):
        """Remove all sessions except the one to keep."""
        sessions_dir = self._storage.get_sessions_dir(game_title)
        if not sessions_dir.exists():
            return
        for item in sessions_dir.iterdir():
            if item.is_dir() and item.name != keep_session_id:
                shutil.rmtree(item)

    def prune_intermediate_sessions(self, game_title: str):
        """Keep only current and last synced sessions."""
        current_info = self._storage.load_current_session_info(game_title)
        if current_info is None:
            return

        sessions_to_keep = {current_info.current_session_id}
        if current_info.last_synced_session_id:
            sessions_to_keep.add(current_info.last_synced_session_id)

        sessions_dir = self._storage.get_sessions_dir(game_title)
        if not sessions_dir.exists():
            return

        for item in sessions_dir.iterdir():
            if item.is_dir() and item.name not in sessions_to_keep:
                shutil.rmtree(item)

    def update_local_session_to(self, game_title: str, session_id: str):
        """Update local session pointer after restore."""
        tree = self._storage.load_merged_session_history(game_title)
        if tree is None:
            return

        session = tree.get_session(session_id)
        if session is None:
            log.warning(f"Cannot update to non-existent session {session_id}")
            return

        local_tree = self._storage.load_session_history(game_title)
        if local_tree is None:
            local_tree = SessionTree(game_title=game_title)

        if session_id not in local_tree.sessions:
            local_tree.add_session(session)
            self._storage.save_session_history(game_title, local_tree)

        new_info = CurrentSessionInfo(
            current_session_id=session_id,
            last_synced_session_id=session_id,
        )
        self._storage.save_current_session_info(game_title, new_info)
        log.info(f"Updated local session for {game_title} to {session_id[:8]}...")
