"""SteamGridDB artwork fetching and caching.

Art types: "hero" (wide banner), "icon", "logo" (see _ART_CONFIG). Each game's
art is cached in art/data/<cover|icon|logo>/<md5 of its normalized title>.<ext>.

`requests` is imported where it's used: importing it takes a noticeable part
of the interface's startup, and it's only needed for art that isn't cached.
"""

import hashlib
import json
import logging
from pathlib import Path

from save.session import atomic_write

log = logging.getLogger("art.util")

STEAMGRIDDB_API = "https://www.steamgriddb.com/api/v2"
API_KEY = ""

DATA_DIR = Path(__file__).parent / "data"
COVERS_DIR = DATA_DIR / "cover"
ICONS_DIR = DATA_DIR / "icon"
LOGOS_DIR = DATA_DIR / "logo"
ALIASES_FILE = Path(__file__).parent / "alias.json"
LOGO_POSITIONS_FILE = Path(__file__).parent / "logo_position.json"


def _get_hash_name(normalized_title: str) -> str:
    return hashlib.md5(normalized_title.encode()).hexdigest()


def _load_aliases() -> dict[str, str]:
    """Load aliases from JSON file."""
    if ALIASES_FILE.exists():
        try:
            return json.loads(ALIASES_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    return {}


def _save_aliases(aliases: dict[str, str]):
    """Save aliases to JSON file."""
    atomic_write(ALIASES_FILE, json.dumps(aliases, indent=2, sort_keys=True))


def get_alias(normalized_title: str) -> str | None:
    """Get search alias for a game, if one exists."""
    aliases = _load_aliases()
    return aliases.get(normalized_title)


def set_alias(normalized_title: str, search_title: str):
    """Set a search alias for a game."""
    aliases = _load_aliases()
    aliases[normalized_title] = search_title
    _save_aliases(aliases)


def get_logo_position(normalized_title: str) -> dict | None:
    """User-chosen logo placement, as fractions of the hero image:
    x/y = logo centre (x of hero width, y of hero height), h = logo height
    (of hero height). None means the default centred placement."""
    try:
        positions = json.loads(LOGO_POSITIONS_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return None
    return positions.get(normalized_title)


def set_logo_position(normalized_title: str, position: dict):
    try:
        positions = json.loads(LOGO_POSITIONS_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        positions = {}
    positions[normalized_title] = {k: round(v, 4) for k, v in position.items()}
    atomic_write(LOGO_POSITIONS_FILE, json.dumps(positions, indent=2, sort_keys=True))


def _get_search_title(title: str, normalized_title: str) -> str:
    """Get the title to use for searching (alias if set, otherwise original)."""
    alias = get_alias(normalized_title)
    return alias if alias else title


def _ensure_dirs():
    for d in (COVERS_DIR, ICONS_DIR, LOGOS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def search_game(title: str) -> int | None:
    """Search for a game on SteamGridDB. Returns SGDB game ID or None."""
    import requests
    headers = {"Authorization": f"Bearer {API_KEY}"}
    try:
        resp = requests.get(
            f"{STEAMGRIDDB_API}/search/autocomplete/{title}",
            headers=headers,
            timeout=10,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        if data.get("success") and data.get("data"):
            return data["data"][0]["id"]
    except requests.RequestException as e:
        log.warning(f"SteamGridDB search failed for '{title}': {e}")
    return None


def _fetch_art_url(sgdb_game_id: int, art_type: str) -> str | None:
    import requests
    headers = {"Authorization": f"Bearer {API_KEY}"}
    try:
        resp = requests.get(
            f"{STEAMGRIDDB_API}/{art_type}/game/{sgdb_game_id}",
            headers=headers,
            params={"types": "static"},
            timeout=10,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        if data.get("success") and data.get("data"):
            return data["data"][0]["url"]
    except requests.RequestException as e:
        log.warning(f"SteamGridDB art URL fetch failed: {e}")
    return None


# art type -> (SteamGridDB API name, cache folder, cache file extension)
_ART_CONFIG = {
    "hero":  ("heroes", COVERS_DIR, ".jpg"),
    "icon":  ("icons",  ICONS_DIR,  ".png"),
    "logo":  ("logos",  LOGOS_DIR,  ".png"),
}
ART_TYPES = tuple(_ART_CONFIG)


def _cache_path(art_type: str, normalized_title: str) -> Path:
    _, cache_dir, ext = _ART_CONFIG[art_type]
    return cache_dir / f"{_get_hash_name(normalized_title)}{ext}"


def get_art_path(art_type: str, normalized_title: str) -> Path | None:
    """Get path to cached art if it exists."""
    path = _cache_path(art_type, normalized_title)
    return path if path.exists() else None


def fetch_art(art_type: str, title: str, normalized_title: str) -> Path | None:
    """The file of a game's art: the cached one, else downloaded from SteamGridDB
    (and cached). None if there is none. Slow: not for the UI thread."""
    api_type = _ART_CONFIG[art_type][0]
    _ensure_dirs()
    cache_path = _cache_path(art_type, normalized_title)

    if cache_path.exists():
        return cache_path

    import requests

    sgdb_id = search_game(_get_search_title(title, normalized_title))
    if not sgdb_id:
        return None

    url = _fetch_art_url(sgdb_id, api_type)
    if not url:
        return None

    try:
        resp = requests.get(url, timeout=15)
        if resp.status_code == 200:
            atomic_write(cache_path, resp.content)
            return cache_path
    except requests.RequestException as e:
        log.warning(f"SteamGridDB art download failed for {art_type}: {e}")
    return None
