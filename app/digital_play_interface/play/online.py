"""Online or offline, per game: the wifi button at the left of Play (Windows
games). Offline by default: only the games ticked online are listed, in
paths.ONLINE_GAMES (a JSON list of normalized titles). An offline game starts
without network (play/config.py), and the before_launch hook (play/hooks.py)
is told which it is."""

import json
import logging
import threading

from paths import ONLINE_GAMES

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
