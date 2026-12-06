"""Tell qBittorrent where a game went, so a torrent keeps seeding after the interface moves it.

qBittorrent (x86-64_setup's sandbox, desktop) has a web interface on this machine only, with a
new random password at each start in a file that only exists while it runs (written by
x86-64_setup's forwarded_port.py). After a move, each torrent whose files were in the moved
folder is pointed at the same files in the new place: `setLocation` (its files are already there,
so qBittorrent moves nothing), then a recheck, so qBittorrent sees them and doesn't report them
missing. Plain Python, no Qt: called from the storage job's thread.
"""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from paths import QBITTORRENT_PASSWORD, QBITTORRENT_WEBUI

log = logging.getLogger("play.qbittorrent")


class Unreachable(Exception):
    """qBittorrent isn't running here, or refused the login."""


class Client:
    def __init__(self):
        try:
            password = QBITTORRENT_PASSWORD.read_text()
        except OSError:
            raise Unreachable("qBittorrent isn't running")
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        try:
            # One login: repeated bad ones get 127.0.0.1 banned for a while
            self.call("auth/login", username="admin", password=password)
        except (urllib.error.URLError, OSError) as e:
            raise Unreachable(f"qBittorrent's web interface: {e}")

    def call(self, path: str, **fields) -> str:
        data = urllib.parse.urlencode(fields).encode() if fields else None
        request = urllib.request.Request(f"{QBITTORRENT_WEBUI}/api/v2/{path}", data, {"Referer": QBITTORRENT_WEBUI})
        with self._opener.open(request, timeout=30) as response:
            return response.read().decode()

    def torrents(self) -> list[dict]:
        return json.loads(self.call("torrents/info"))


def _inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def new_save_path(torrent: dict, src: Path, dest: Path) -> Path | None:
    """Where a torrent's save path goes when the folder (or file) src moves to dest
    (None: none of its files were in src)."""
    content, save = Path(torrent["content_path"]), Path(torrent["save_path"])
    if not _inside(content, src):
        return None
    depth = len(content.relative_to(save).parts)  # Its top folder or single file under the save path
    return (dest / content.relative_to(src)).parents[depth - 1]


def follow_move(src: Path, dest: Path, client_factory=Client, wait: float = 60) -> str | None:
    """Point qBittorrent's torrents from src to dest. Returns a note for the user, or None
    when no torrent was concerned."""
    try:
        client = client_factory()
        torrents = client.torrents()
    except Unreachable as e:
        log.info(f"Not told to qBittorrent ({e}): {src} -> {dest}")
        return None
    moved, partial = [], []
    for t in torrents:
        save = new_save_path(t, Path(src), Path(dest))
        if save is not None:
            client.call("torrents/setLocation", hashes=t["hash"], location=str(save))
            moved.append(t)
        elif _inside(Path(src), Path(t["content_path"])):
            partial.append(t["name"])  # The game was only part of a bigger torrent
    deadline = time.monotonic() + wait
    for t in moved:
        while time.monotonic() < deadline:
            state = next((x["state"] for x in client.torrents() if x["hash"] == t["hash"]), "")
            if state != "moving":
                break
            time.sleep(0.5)
        client.call("torrents/recheck", hashes=t["hash"])
        log.info(f"qBittorrent follows {t['name']} to {dest}")
    if partial:
        names = ", ".join(partial)
        log.warning(f"Moved out of a bigger torrent, which now misses those files: {names}")
        return f"qBittorrent's {names} now misses its files"
    return "qBittorrent follows it" if moved else None
