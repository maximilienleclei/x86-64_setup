"""Online or offline, per game: the wifi button under Play. Offline by default:
only the games set online are listed, in paths.ONLINE_GAMES (a JSON list of
normalized titles). An offline game starts without network (play/config.py),
and the before_launch hook (play/hooks.py) is told which it is.

Only some games can go online (can_go_online): Windows games, but not those
that don't run here (sources.tsv "Windows Steam") nor those whose
sources.tsv Source is a 40-hex-digit ID. The others always play offline."""

import json
import logging
import os
import re
import threading
import urllib.request
from pathlib import Path

from library.registry import Game
from paths import ONLINE_GAMES, STEAM_ACCOUNT_NOTICES, STEAMWORKS_FILES
from play.emulator import NATIVE_APPS, uses_setup

_ID_SOURCE = re.compile(r"[0-9a-f]{40}")

log = logging.getLogger("play.online")

_online: set[str] | None = None
_lock = threading.Lock()


def _load() -> set[str]:
    global _online
    if _online is None:
        try:
            _online = set(json.loads(ONLINE_GAMES.read_text(encoding="utf-8")))
        except (OSError, ValueError, TypeError):
            _online = set()
    return _online


def is_online(normalized_title: str) -> bool:
    with _lock:
        return normalized_title in _load()


def set_online(normalized_title: str, online: bool):
    with _lock:
        games = _load()
        if (normalized_title in games) == online:
            return
        (games.add if online else games.discard)(normalized_title)
        try:
            ONLINE_GAMES.parent.mkdir(parents=True, exist_ok=True)
            tmp = ONLINE_GAMES.with_suffix(".tmp")
            tmp.write_text(json.dumps(sorted(games), ensure_ascii=False, indent=1), encoding="utf-8")
            tmp.replace(ONLINE_GAMES)
        except OSError as e:
            log.warning(f"Failed to save {ONLINE_GAMES}: {e}")


def can_go_online(game: Game) -> bool:
    return (uses_setup(game.system) and not game.windows_only
            and not _ID_SOURCE.fullmatch(game.source.strip()))


def plays_online(game: Game) -> bool:
    """Whether the game starts online: it can, and it's set to; a game played through its publisher's
    launcher (play/launchers.py) or an app of its own (NATIVE_APPS) always is."""
    from play import launchers
    if game.system in NATIVE_APPS:
        return True
    return can_go_online(game) and (is_online(game.normalized_title) or launchers.of(game.source) is not None)


# --- Online through Steam, or not ---
#
# A game that plays online through Steam (its multiplayer, ownership, ... go
# through Steam's API) needs the Steam client running; one with its own account
# (Warframe, LOTRO, ...) or not using Steam's API at all doesn't, and then Steam
# stays closed. Decided when Play is pressed, off the UI thread (it looks at the
# game's folders and may ask Steam's store once).

SEARCH_DEPTH = 6
STORE_URL = "https://store.steampowered.com/api/appdetails?appids={appid}&filters=basic&l=english"


def _steamworks_files() -> set[str]:
    """The file names of Steam's API in a game (paths.STEAMWORKS_FILES, one per line, lowercase)."""
    try:
        return {line.strip().lower() for line in STEAMWORKS_FILES.read_text().splitlines() if line.strip()}
    except OSError:
        return set()


def uses_steamworks(folders: list[str]) -> bool:
    """Whether the game ships Steam's API (one of the files of paths.STEAMWORKS_FILES)."""
    names = _steamworks_files()
    if not names:
        return False
    for folder in folders:
        for root, dirs, files in os.walk(folder):
            level = len(Path(root).relative_to(folder).parts)
            dirs[:] = [d for d in dirs if not d.startswith(".")] if level < SEARCH_DEPTH else []
            if any(f.lower() in names for f in files):
                return True
    return False


def account_notice(app_id: int) -> str:
    """What Steam's store says about a third-party account the game needs ("": none);
    asked once per game, anonymously, then kept (paths.STEAM_ACCOUNT_NOTICES)."""
    try:
        known = json.loads(STEAM_ACCOUNT_NOTICES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        known = {}
    if str(app_id) in known:
        return known[str(app_id)]
    request = urllib.request.Request(STORE_URL.format(appid=app_id), headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            data = json.load(response).get(str(app_id), {}).get("data", {})
    except (OSError, ValueError, AttributeError):
        return ""  # Not kept: asked again next time
    notice = re.sub(r"<[^>]+>", " ", data.get("ext_user_account_notice") or "").strip()
    known[str(app_id)] = notice
    try:
        STEAM_ACCOUNT_NOTICES.parent.mkdir(parents=True, exist_ok=True)
        STEAM_ACCOUNT_NOTICES.write_text(json.dumps(known, indent=1), encoding="utf-8")
    except OSError:
        pass
    return notice


def through_steam(app_id: int | None, folders: list[str]) -> bool:
    """Whether an online game needs the Steam client: it comes from Steam, uses
    Steam's API, and its store page names no account of its own."""
    return bool(app_id) and uses_steamworks(folders) and not account_notice(app_id)
