"""Data models for save sessions."""

import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime
from enum import Enum, auto

from .utils import get_machine_id, get_machine_name


class SyncState(Enum):
    """Sync state between local and backup sessions."""
    NO_BACKUP = auto()
    SYNCED = auto()
    LOCAL_AHEAD = auto()
    BACKUP_AHEAD = auto()
    CONFLICT = auto()


@dataclass
class SaveSession:
    """A single save session snapshot."""

    session_id: str
    parent_session_id: str | None
    machine_id: str
    machine_name: str
    timestamp: str
    is_synced: bool = False
    playtime_seconds: int | None = None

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
    """Information about a detected save conflict."""

    local_session: SaveSession
    backup_session: SaveSession
    common_ancestor_id: str | None
    common_ancestor: SaveSession | None = None

    def local_is_newer(self) -> bool:
        return self.local_session.timestamp > self.backup_session.timestamp


@dataclass
class CurrentSessionInfo:
    """Points to the active session for a game."""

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
    """Full session history for a game."""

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
        tree.sessions = {
            k: SaveSession.from_dict(v)
            for k, v in data.get("sessions", {}).items()
        }
        tree.archived_branches = data.get("archived_branches", [])
        return tree
