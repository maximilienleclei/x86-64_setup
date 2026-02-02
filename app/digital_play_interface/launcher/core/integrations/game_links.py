"""Per-game links management."""

import json
import logging
import webbrowser
from dataclasses import dataclass, asdict
from pathlib import Path

from ..data.launcher_config import get_config_dir

log = logging.getLogger("launcher.game_links")


@dataclass
class GameLink:
    """A link associated with a game."""
    url: str
    title: str = ""  # Optional, defaults to empty

    def to_dict(self) -> dict:
        """Convert to dictionary for JSON serialization."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "GameLink":
        """Create from dictionary."""
        # Handle old format with title first
        if "title" in data and "url" in data:
            return cls(url=data["url"], title=data.get("title", ""))
        return cls(**data)

    def open(self):
        """Open the link in the default browser."""
        webbrowser.open(self.url)

    @property
    def display_text(self) -> str:
        """Get display text - title if set, otherwise URL."""
        return self.title if self.title else self.url


class GameLinksManager:
    """Manages per-game links."""

    def __init__(self):
        self._links_file = get_config_dir() / "game_links.json"
        self._links: dict[str, list[GameLink]] = {}
        self._load()

    def _load(self):
        """Load links from disk."""
        if self._links_file.exists():
            try:
                with open(self._links_file) as f:
                    data = json.load(f)
                for normalized_title, links_data in data.items():
                    try:
                        self._links[normalized_title] = [
                            GameLink.from_dict(link) for link in links_data
                        ]
                    except (KeyError, ValueError, TypeError) as e:
                        log.warning(f"Invalid links for {normalized_title}: {e}")
            except json.JSONDecodeError as e:
                log.error(f"Failed to load game links: {e}")

    def _save(self):
        """Save links to disk."""
        data = {
            title: [link.to_dict() for link in links]
            for title, links in self._links.items()
            if links  # Don't save empty lists
        }
        with open(self._links_file, "w") as f:
            json.dump(data, f, indent=2)

    def get_links(self, normalized_title: str) -> list[GameLink]:
        """Get all links for a game by its normalized title."""
        return self._links.get(normalized_title, []).copy()

    def add_link(self, normalized_title: str, link: GameLink):
        """Add a link to a game."""
        if normalized_title not in self._links:
            self._links[normalized_title] = []
        self._links[normalized_title].append(link)
        self._save()
        log.info(f"Added link '{link.title}' for: {normalized_title}")

    def update_link(self, normalized_title: str, index: int, link: GameLink):
        """Update a link at the given index."""
        if normalized_title in self._links and 0 <= index < len(self._links[normalized_title]):
            self._links[normalized_title][index] = link
            self._save()
            log.info(f"Updated link '{link.title}' for: {normalized_title}")

    def remove_link(self, normalized_title: str, index: int):
        """Remove a link at the given index."""
        if normalized_title in self._links and 0 <= index < len(self._links[normalized_title]):
            removed = self._links[normalized_title].pop(index)
            self._save()
            log.info(f"Removed link '{removed.title}' from: {normalized_title}")

    def has_links(self, normalized_title: str) -> bool:
        """Check if a game has any links."""
        return bool(self._links.get(normalized_title))

    def get_link_count(self, normalized_title: str) -> int:
        """Get the number of links for a game."""
        return len(self._links.get(normalized_title, []))
