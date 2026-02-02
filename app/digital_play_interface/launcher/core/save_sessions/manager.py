"""Session manager for save sync tracking."""

import logging
from pathlib import Path

from ..data.launcher_config import Config
from .models import SyncState, SaveSession, ConflictInfo
from .storage import SessionStorage
from .tracker import SessionTracker
from .sync_analyzer import SyncAnalyzer
from .utils import get_machine_id, get_machine_name

log = logging.getLogger("launcher.save_sessions")


class SessionManager:
    """Manages save session tracking for conflict detection.

    This is the main facade for the save sessions system. It delegates to:
    - SessionStorage: File I/O operations
    - SessionTracker: Session creation, migration, and restore
    - SyncAnalyzer: Conflict detection and sync state analysis
    """

    def __init__(self, config: Config | None = None):
        self.config = config or Config()
        self._machine_id = get_machine_id()
        self._machine_name = get_machine_name()

        # Initialize subsystems
        backup_path = Path(self.config.ludusavi_backup_path).expanduser()
        self._storage = SessionStorage(backup_path, self._machine_name)
        self._tracker = SessionTracker(self._storage)
        self._analyzer = SyncAnalyzer(self._storage, self._machine_name)

    # --- Dirty flag methods ---

    def set_needs_backup(self, game_title: str) -> None:
        """Mark a game as needing backup."""
        flag_path = self._storage.get_needs_backup_flag_path(game_title)
        flag_path.parent.mkdir(parents=True, exist_ok=True)
        flag_path.touch()
        log.info(f"Created needs_backup flag for {game_title}")

    def needs_backup(self, game_title: str) -> bool:
        """Check if a game needs backup."""
        return self._storage.get_needs_backup_flag_path(game_title).exists()

    def clear_needs_backup(self, game_title: str) -> None:
        """Clear the needs_backup flag for a game."""
        flag_path = self._storage.get_needs_backup_flag_path(game_title)
        if flag_path.exists():
            flag_path.unlink()
            log.info(f"Cleared needs_backup flag for {game_title}")

    # --- Query methods ---

    def has_session_tracking(self, game_title: str) -> bool:
        """Check if a game has session tracking enabled."""
        return len(self._storage.get_all_hostnames(game_title)) > 0

    def get_games_with_backups(self) -> list[str]:
        """Get list of games that have backups."""
        backup_path = Path(self.config.ludusavi_backup_path).expanduser()
        if not backup_path.exists():
            return []

        games = []
        for item in backup_path.iterdir():
            if item.is_dir():
                actual_title = self._storage.get_game_title_from_backup(item.name)
                games.append(actual_title or item.name)
        return games

    # --- Session operations (delegated to tracker) ---

    def create_session(self, game_title: str) -> SaveSession | None:
        """Create a new session after a backup."""
        session = self._tracker.create_session(game_title)
        if session:
            self._tracker.prune_intermediate_sessions(game_title)
        return session

    def migrate_existing_backup(self, game_title: str) -> SaveSession | None:
        """Migrate a legacy backup to session format."""
        return self._tracker.migrate_existing_backup(game_title)

    def restore_session_files(self, game_title: str, session_id: str) -> bool:
        """Copy session files to main backup location for Ludusavi restore."""
        return self._tracker.restore_session_files(game_title, session_id)

    def resolve_conflict(self, game_title: str, chosen_id: str, discarded_id: str):
        """Resolve a conflict by choosing one branch."""
        self._tracker.resolve_conflict(game_title, chosen_id, discarded_id)

    def prune_intermediate_sessions(self, game_title: str):
        """Keep only current and last synced sessions."""
        self._tracker.prune_intermediate_sessions(game_title)

    def update_local_session_to(self, game_title: str, session_id: str):
        """Update local session pointer after restore."""
        self._tracker.update_local_session_to(game_title, session_id)

    # --- Sync analysis (delegated to analyzer) ---

    def get_backup_session_id(self, game_title: str) -> str | None:
        """Get most recent session ID from other machines."""
        return self._analyzer.get_backup_session_id(game_title)

    def check_for_conflict(self, game_title: str) -> ConflictInfo | None:
        """Check if there's a save conflict (diverged branches)."""
        return self._analyzer.check_for_conflict(game_title)

    def get_sync_state(self, game_title: str) -> tuple[SyncState, ConflictInfo | None]:
        """Get sync state between local and backup."""
        has_local_changes = self.needs_backup(game_title)
        return self._analyzer.get_sync_state(game_title, has_local_changes)
