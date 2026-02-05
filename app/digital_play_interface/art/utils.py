"""SteamGridDB artwork fetching and caching."""

import hashlib
import json
from pathlib import Path

import requests

STEAMGRIDDB_API = "https://www.steamgriddb.com/api/v2"
API_KEY = ""

DATA_DIR = Path(__file__).parent / "data"
COVERS_DIR = DATA_DIR / "covers"
ICONS_DIR = DATA_DIR / "icons"
LOGOS_DIR = DATA_DIR / "logos"
ALIASES_FILE = Path(__file__).parent / "aliases.json"


def _get_hash_name(normalized_title: str) -> str:
    return hashlib.md5(normalized_title.encode()).hexdigest()


def _load_aliases() -> dict[str, str]:
    """Load aliases from JSON file."""
    if ALIASES_FILE.exists():
        try:
            return json.loads(ALIASES_FILE.read_text())
        except Exception:
            pass
    return {}


def _save_aliases(aliases: dict[str, str]):
    """Save aliases to JSON file."""
    ALIASES_FILE.write_text(json.dumps(aliases, indent=2, sort_keys=True))


def get_alias(normalized_title: str) -> str | None:
    """Get search alias for a game, if one exists."""
    aliases = _load_aliases()
    return aliases.get(normalized_title)


def set_alias(normalized_title: str, search_title: str):
    """Set a search alias for a game."""
    aliases = _load_aliases()
    aliases[normalized_title] = search_title
    _save_aliases(aliases)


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
    except Exception:
        pass
    return None


def _fetch_art_url(sgdb_game_id: int, art_type: str) -> str | None:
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
    except Exception:
        pass
    return None


def fetch_hero(title: str, normalized_title: str) -> bytes | None:
    """Fetch hero image. Returns bytes or None. Caches to disk."""
    _ensure_dirs()
    cache_path = COVERS_DIR / f"{_get_hash_name(normalized_title)}.jpg"

    if cache_path.exists():
        return cache_path.read_bytes()

    sgdb_id = search_game(_get_search_title(title, normalized_title))
    if not sgdb_id:
        return None

    url = _fetch_art_url(sgdb_id, "heroes")
    if not url:
        return None

    try:
        resp = requests.get(url, timeout=15)
        if resp.status_code == 200:
            cache_path.write_bytes(resp.content)
            return resp.content
    except Exception:
        pass
    return None


def fetch_icon(title: str, normalized_title: str) -> bytes | None:
    """Fetch icon. Returns bytes or None. Caches to disk."""
    _ensure_dirs()
    cache_path = ICONS_DIR / f"{_get_hash_name(normalized_title)}.png"

    if cache_path.exists():
        return cache_path.read_bytes()

    sgdb_id = search_game(_get_search_title(title, normalized_title))
    if not sgdb_id:
        return None

    url = _fetch_art_url(sgdb_id, "icons")
    if not url:
        return None

    try:
        resp = requests.get(url, timeout=15)
        if resp.status_code == 200:
            cache_path.write_bytes(resp.content)
            return resp.content
    except Exception:
        pass
    return None


def fetch_logo(title: str, normalized_title: str) -> bytes | None:
    """Fetch logo. Returns bytes or None. Caches to disk."""
    _ensure_dirs()
    cache_path = LOGOS_DIR / f"{_get_hash_name(normalized_title)}.png"

    if cache_path.exists():
        return cache_path.read_bytes()

    sgdb_id = search_game(_get_search_title(title, normalized_title))
    if not sgdb_id:
        return None

    url = _fetch_art_url(sgdb_id, "logos")
    if not url:
        return None

    try:
        resp = requests.get(url, timeout=15)
        if resp.status_code == 200:
            cache_path.write_bytes(resp.content)
            return resp.content
    except Exception:
        pass
    return None


def get_hero_path(normalized_title: str) -> Path | None:
    """Get path to cached hero if it exists."""
    path = COVERS_DIR / f"{_get_hash_name(normalized_title)}.jpg"
    return path if path.exists() else None


def get_icon_path(normalized_title: str) -> Path | None:
    """Get path to cached icon if it exists."""
    path = ICONS_DIR / f"{_get_hash_name(normalized_title)}.png"
    return path if path.exists() else None


def get_logo_path(normalized_title: str) -> Path | None:
    """Get path to cached logo if it exists."""
    path = LOGOS_DIR / f"{_get_hash_name(normalized_title)}.png"
    return path if path.exists() else None
