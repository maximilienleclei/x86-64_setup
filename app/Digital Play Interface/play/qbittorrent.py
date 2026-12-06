"""Leave qBittorrent a note when a game moves, so its torrent keeps seeding from the new place.

One JSON file per move ({"src": ..., "dest": ...}) in ~/app/qBittorrent/moves/:
this machine's qBittorrent (each machine has its own torrents) is pointed at the
new place as soon as it runs (x86-64_setup's config/qbittorrent/follow_moves.py),
and the note deleted. Every move gets a note: only qBittorrent knows whether a
torrent had files there.
"""

import json
import logging
import os
import socket
import time
from pathlib import Path

from paths import QBITTORRENT_MOVES

log = logging.getLogger("play.qbittorrent")


def record_move(src: Path, dest: Path, moves: Path = QBITTORRENT_MOVES) -> Path | None:
    """Write the note (None if it couldn't be: the move itself is done all the same)."""
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**9:09d}-{socket.gethostname()}.json"
    try:
        moves.mkdir(parents=True, exist_ok=True)
        hidden = moves / f".{name}"  # Complete before it shows: follow_moves.py reads *.json
        hidden.write_text(json.dumps({"src": str(src), "dest": str(dest)}, ensure_ascii=False))
        note = moves / name
        os.rename(hidden, note)
        return note
    except OSError as e:
        log.warning(f"No note for qBittorrent of the move {src} -> {dest}: {e}")
        return None


def record_delete(path: Path, remaining: list[Path], moves: Path = QBITTORRENT_MOVES) -> Path | None:
    """A copy of a game was deleted: when exactly one copy is left, a torrent that had the
    deleted one takes it (a note like a move's, from the deleted copy to that one). With
    several copies left, or none, nothing is noted: the torrent stays where it is."""
    if len(remaining) != 1:
        return None
    return record_move(path, remaining[0], moves)
