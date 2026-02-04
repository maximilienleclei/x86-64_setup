"""Per-game external links storage."""

import json
import webbrowser
from pathlib import Path

LINKS_FILE = Path(__file__).parent / "links.json"

# In-memory cache
_links: dict[str, list[str]] = {}
_loaded = False


def _load():
    global _loaded
    if _loaded:
        return
    if LINKS_FILE.exists():
        try:
            _links.update(json.loads(LINKS_FILE.read_text()))
        except json.JSONDecodeError:
            pass
    _loaded = True


def _save():
    data = {k: v for k, v in _links.items() if v}
    LINKS_FILE.write_text(json.dumps(data, indent=2))


def get_links(normalized_title: str) -> list[str]:
    """Get all links for a game."""
    _load()
    return _links.get(normalized_title, []).copy()


def add_link(normalized_title: str, url: str):
    """Add a link to a game."""
    _load()
    if normalized_title not in _links:
        _links[normalized_title] = []
    _links[normalized_title].append(url)
    _save()


def remove_link(normalized_title: str, index: int):
    """Remove a link at the given index."""
    _load()
    if normalized_title in _links and 0 <= index < len(_links[normalized_title]):
        _links[normalized_title].pop(index)
        _save()


def has_links(normalized_title: str) -> bool:
    """Check if a game has any links."""
    _load()
    return bool(_links.get(normalized_title))


def open_link(url: str):
    """Open a link in the default browser."""
    webbrowser.open(url)
