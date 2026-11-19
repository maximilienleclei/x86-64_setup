"""Online or offline, per game: the wifi button under Play. Offline by default:
only the games set online are listed, in paths.ONLINE_GAMES (a JSON list of
normalized titles). An offline game starts without network (play/config.py),
and the before_launch hook (play/hooks.py) is told which it is.

Only some games can go online (can_go_online): Windows games, but not those
that don't run here (games.tsv "Windows Steam", "Battle.net") nor those whose
games.tsv Source is a 40-hex-digit ID. The others always play offline."""

import json
import logging
import re
import threading

from library.registry import Game
from paths import ONLINE_GAMES
from play.emulator import uses_setup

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
    """Whether the game starts online: it can, and it's set to."""
    return can_go_online(game) and is_online(game.normalized_title)
