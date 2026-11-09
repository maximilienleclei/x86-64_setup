"""SteamGridDB artwork fetching and caching."""

import hashlib
import json
import logging
from pathlib import Path

import requests

from save.session import atomic_write

log = logging.getLogger("art.util")

STEAMGRIDDB_API = "https://www.steamgriddb.com/api/v2"
API_KEY = ""

DATA_DIR = Path(__file__).parent / "data"
COVERS_DIR = DATA_DIR / "cover"
ICONS_DIR = DATA_DIR / "icon"
LOGOS_DIR = DATA_DIR / "logo"
GRIDS_DIR = DATA_DIR / "grid"
# Extra SteamGridDB query parameters per API art type
ART_PARAMS = {"grids": {"dimensions": "600x900"}}  # Vertical (2:3) box art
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
    headers = {"Authorization": f"Bearer {API_KEY}"}
    try:
        resp = requests.get(
            f"{STEAMGRIDDB_API}/{art_type}/game/{sgdb_game_id}",
            headers=headers,
            params={"types": "static", **ART_PARAMS.get(art_type, {})},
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


_ART_CONFIG = {
    "hero":  ("heroes", COVERS_DIR, ".jpg"),
    "icon":  ("icons",  ICONS_DIR,  ".png"),
    "logo":  ("logos",  LOGOS_DIR,  ".png"),
    "grid":  ("grids",  GRIDS_DIR,  ".png"),
}


def _fetch_art(art_type: str, title: str, normalized_title: str) -> bytes | None:
    """Fetch art of the given type. Returns bytes or None. Caches to disk."""
    api_type, cache_dir, ext = _ART_CONFIG[art_type]
    _ensure_dirs()
    cache_path = cache_dir / f"{_get_hash_name(normalized_title)}{ext}"

    if cache_path.exists():
        return cache_path.read_bytes()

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
            return resp.content
    except requests.RequestException as e:
        log.warning(f"SteamGridDB art download failed for {art_type}: {e}")
    return None


def fetch_hero(title: str, normalized_title: str) -> bytes | None:
    return _fetch_art("hero", title, normalized_title)


def fetch_icon(title: str, normalized_title: str) -> bytes | None:
    return _fetch_art("icon", title, normalized_title)


def fetch_logo(title: str, normalized_title: str) -> bytes | None:
    return _fetch_art("logo", title, normalized_title)


def fetch_grid(title: str, normalized_title: str) -> bytes | None:
    return _fetch_art("grid", title, normalized_title)


def get_art_path(art_type: str, normalized_title: str) -> Path | None:
    """Get path to cached art if it exists."""
    _, cache_dir, ext = _ART_CONFIG[art_type]
    path = cache_dir / f"{_get_hash_name(normalized_title)}{ext}"
    return path if path.exists() else None


def get_hero_path(normalized_title: str) -> Path | None:
    return get_art_path("hero", normalized_title)


def get_icon_path(normalized_title: str) -> Path | None:
    return get_art_path("icon", normalized_title)


def get_logo_path(normalized_title: str) -> Path | None:
    return get_art_path("logo", normalized_title)
