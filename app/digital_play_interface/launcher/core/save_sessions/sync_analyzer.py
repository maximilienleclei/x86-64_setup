"""Sync state analysis and conflict detection."""

import logging

from .models import SyncState, ConflictInfo
from .storage import SessionStorage

log = logging.getLogger("launcher.save_sessions.sync")


class SyncAnalyzer:
    """Analyzes sync state and detects conflicts between machines."""

    def __init__(self, storage: SessionStorage, machine_name: str):
        self._storage = storage
        self._machine_name = machine_name

    def get_backup_session_id(self, game_title: str) -> str | None:
        """Get most recent session ID from other machines."""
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
        """Check if there's a save conflict (diverged branches)."""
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

    def get_sync_state(self, game_title: str, has_local_changes: bool) -> tuple[SyncState, ConflictInfo | None]:
        """Get sync state between local and backup.

        Args:
            game_title: The game to check.
            has_local_changes: Whether there are unsaved local changes (needs_backup flag).

        Returns:
            Tuple of (SyncState, optional ConflictInfo).
        """
        game_backup_path = self._storage.get_game_backup_path(game_title)

        # No backup exists
        if not game_backup_path.exists() or not any(game_backup_path.iterdir()):
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.NO_BACKUP, None

        # Legacy backup (no session tracking)
        if len(self._storage.get_all_hostnames(game_title)) == 0:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        tree = self._storage.load_merged_session_history(game_title)
        if tree is None:
            if has_local_changes:
                return SyncState.LOCAL_AHEAD, None
            return SyncState.SYNCED, None

        current_info = self._storage.load_current_session_info(game_title)
        if current_info is None:
            all_current = self._storage.get_all_current_sessions(game_title)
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
        all_current = self._storage.get_all_current_sessions(game_title)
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
        local_tree = self._storage.load_session_history(game_title)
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
