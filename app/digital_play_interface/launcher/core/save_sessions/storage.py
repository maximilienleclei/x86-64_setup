"""File I/O operations for save session tracking."""

import json
import logging
from pathlib import Path

from .models import CurrentSessionInfo, SessionTree
from .utils import sanitize_game_title

log = logging.getLogger("launcher.save_sessions.storage")


class SessionStorage:
    """Handles file I/O for session tracking files."""

    SESSIONS_DIR = "sessions"

    def __init__(self, backup_base_path: Path, machine_name: str):
        self._backup_base_path = backup_base_path
        self._machine_name = machine_name

    # --- Path helpers ---

    def get_game_backup_path(self, game_title: str) -> Path:
        return self._backup_base_path / sanitize_game_title(game_title)

    def get_sessions_dir(self, game_title: str) -> Path:
        return self.get_game_backup_path(game_title) / self.SESSIONS_DIR

    def get_session_path(self, game_title: str, session_id: str) -> Path:
        return self.get_sessions_dir(game_title) / session_id

    def get_needs_backup_flag_path(self, game_title: str) -> Path:
        return self.get_game_backup_path(game_title) / f"needs_backup_{self._machine_name}.flag"

    def _get_current_session_filename(self, hostname: str | None = None) -> str:
        return f"current_{hostname or self._machine_name}.json"

    def _get_history_filename(self, hostname: str | None = None) -> str:
        return f"history_{hostname or self._machine_name}.json"

    def is_session_system_file(self, filename: str) -> bool:
        """Check if a filename is a session system file (not save data)."""
        if filename == self.SESSIONS_DIR:
            return True
        if filename.startswith("current_") and filename.endswith(".json"):
            return True
        if filename.startswith("history_") and filename.endswith(".json"):
            return True
        if filename.startswith("needs_backup_") and filename.endswith(".flag"):
            return True
        return False

    # --- Current session info I/O ---

    def load_current_session_info(self, game_title: str, hostname: str | None = None) -> CurrentSessionInfo | None:
        """Load current session info for a game."""
        filename = self._get_current_session_filename(hostname)
        path = self.get_game_backup_path(game_title) / filename
        if not path.exists():
            return None
        try:
            with open(path) as f:
                return CurrentSessionInfo.from_dict(json.load(f))
        except (json.JSONDecodeError, KeyError, OSError) as e:
            log.warning(f"Failed to load current session info: {e}")
            return None

    def save_current_session_info(self, game_title: str, info: CurrentSessionInfo):
        """Save current session info for a game."""
        filename = self._get_current_session_filename()
        path = self.get_game_backup_path(game_title) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump(info.to_dict(), f, indent=2)

    # --- Session history I/O ---

    def load_session_history(self, game_title: str, hostname: str | None = None) -> SessionTree | None:
        """Load session history for a game."""
        filename = self._get_history_filename(hostname)
        path = self.get_game_backup_path(game_title) / filename
        if not path.exists():
            return None
        try:
            with open(path) as f:
                return SessionTree.from_dict(json.load(f))
        except (json.JSONDecodeError, KeyError, OSError) as e:
            log.warning(f"Failed to load session history: {e}")
            return None

    def save_session_history(self, game_title: str, tree: SessionTree):
        """Save session history for a game."""
        filename = self._get_history_filename()
        path = self.get_game_backup_path(game_title) / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump(tree.to_dict(), f, indent=2)

    # --- Multi-machine helpers ---

    def get_all_hostnames(self, game_title: str) -> list[str]:
        """Get all hostnames that have session data for a game."""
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
        """Load and merge session history from all machines."""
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
        """Get current session info from all machines."""
        result = {}
        for hostname in self.get_all_hostnames(game_title):
            info = self.load_current_session_info(game_title, hostname)
            if info:
                result[hostname] = info
        return result

    def get_game_title_from_backup(self, folder_name: str) -> str | None:
        """Try to get the original game title from backup folder."""
        backup_path = self._backup_base_path / folder_name
        for history_file in backup_path.glob("history_*.json"):
            try:
                with open(history_file) as f:
                    data = json.load(f)
                    if "game_title" in data:
                        return data["game_title"]
            except (json.JSONDecodeError, OSError):
                continue
        return None
