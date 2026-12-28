#!/usr/bin/python
"""Point qBittorrent's torrents at games the Digital Play Interface moved.

Each machine has its own qBittorrent and torrents. The interface leaves a note
per move in ~/app/qBittorrent/moves/ (a JSON file: {"src": ..., "dest": ...});
x86-64-setup-qbittorrent-moves.path runs this when a note arrives and when
qBittorrent starts. Once qBittorrent's web interface answers,
each torrent whose files were in a moved folder is pointed at the new place
(setLocation: its files are already there, so qBittorrent moves nothing), then
rechecked, so it keeps seeding instead of reporting missing files. Notes are
applied oldest first and deleted once applied; while qBittorrent is closed they
wait for its next start.
"""

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

WEBUI = "http://127.0.0.1:8085"
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000"))
PASSWORD_FILE = RUNTIME / "x86-64-setup-qbittorrent"  # forwarded_port.py writes it at each start
MOVES = Path("/home/max/app/qBittorrent/moves")
STARTUP_WAIT = 120  # qBittorrent starts after its launcher writes the password
MOVING_WAIT = 600
CHECK_START = 10  # A recheck shows as "checking" a moment after it is asked for


class Client:
    """One login: repeated bad ones get 127.0.0.1 banned for a while. qBittorrent keeps only its newest
    logins (15): one unused while a torrent moves may be gone, so a refused request (403) logs in once
    more and is sent again."""

    def __init__(self, password: str):
        self.password = password
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        self._request("auth/login", username="admin", password=password)

    def _request(self, path: str, **fields) -> str:
        data = urllib.parse.urlencode(fields).encode() if fields else None
        request = urllib.request.Request(f"{WEBUI}/api/v2/{path}", data, {"Referer": WEBUI})
        with self.opener.open(request, timeout=30) as response:
            return response.read().decode()

    def call(self, path: str, **fields) -> str:
        try:
            return self._request(path, **fields)
        except urllib.error.HTTPError as error:
            if error.code != 403:
                raise
            self._request("auth/login", username="admin", password=self.password)
            return self._request(path, **fields)

    def torrents(self) -> list[dict]:
        return json.loads(self.call("torrents/info"))


def inside(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


# What the Digital Play Interface moves along with a game (its play/scan.py and play/storage.py
# `companions`): its extras in zZzZz/<game> beside it, and the update files of a one-file game
# ("Pikmin 4.update.nsp" beside "Pikmin 4.nsp").
EXTRAS = "zZzZz"
UPDATE = re.compile(r"^(.+)\.update$")


def with_game(path: Path, game: Path, title: str) -> bool:
    """Whether a file moves with the game (the game itself or one of its companions)."""
    if inside(path, game) or inside(path, game.parent / EXTRAS / title):
        return True
    m = UPDATE.match(path.stem)
    return path.parent == game.parent and bool(m) and m.group(1) == title


def title_of(src: Path, dest: Path) -> str:
    """The moved game's name: its folder's, or its file's without the extension."""
    return dest.name if dest.is_dir() else dest.stem


def new_save_path(torrent: dict, src: Path, dest: Path) -> Path | None:
    """Where a torrent's save path goes when the folder (or file) src moved to dest
    (None: none of its files were in src)."""
    content, save = Path(torrent["content_path"]), Path(torrent["save_path"])
    if not inside(content, src):
        return None
    depth = len(content.relative_to(save).parts)  # Its top folder or single file under the save path
    return (dest / content.relative_to(src)).parents[depth - 1]


def _wait(client, torrent_hash: str, done, deadline: float) -> None:
    while time.monotonic() < deadline:
        t = next((x for x in client.torrents() if x["hash"] == torrent_hash), None)
        if t is None or done(t):
            return
        time.sleep(1)


def follow(client, src: Path, dest: Path, wait: float = MOVING_WAIT) -> list[str]:
    """Point every torrent in src at dest. Returns the names of bigger torrents that src
    was only part of: those now miss its files.

    Each torrent is stopped first, then moved, then rechecked once the move is done,
    and started again only if it was running: a recheck right after the move can stay
    stuck at 0 %, and a recheck of a stopped torrent can start it.
    """
    partial = []
    title = title_of(src, dest)
    for t in client.torrents():
        save = new_save_path(t, src, dest)
        if save is None and inside(src, Path(t["content_path"])):
            # A torrent holding more than the game: it follows if the rest is the game's
            # companions, which moved with it (its files beside the game, from its save path)
            base = Path(t["save_path"])
            files = [base / f["name"] for f in json.loads(client.call("torrents/files", hash=t["hash"]))]
            if base == src.parent and all(with_game(f, src, title) for f in files):
                save = dest.parent
            else:
                partial.append(t["name"])
        if save is None:
            continue
        deadline = time.monotonic() + wait
        h = t["hash"]
        was_stopped = t["state"].startswith("stopped")
        client.call("torrents/stop", hashes=h)
        client.call("torrents/setLocation", hashes=h, location=str(save))
        _wait(client, h, lambda x: Path(x["save_path"]) == save and x["state"] != "moving", deadline)
        client.call("torrents/recheck", hashes=h)
        # The check starts a moment later: wait for it to start, then to end
        _wait(client, h, lambda x: x["state"].startswith("checking"), min(deadline, time.monotonic() + CHECK_START))
        _wait(client, h, lambda x: not x["state"].startswith("checking"), deadline)
        if not was_stopped:
            client.call("torrents/start", hashes=h)
        now = next((x for x in client.torrents() if x["hash"] == h), {})
        if now.get("progress", 1) < 1:
            print(f"{t['name']}: at {save}, but its files aren't all there ({now.get('progress', 0):.0%})", file=sys.stderr)
        else:
            print(f"{t['name']}: now at {save}")
    return partial


def notes() -> list[Path]:
    return sorted(MOVES.glob("*.json")) if MOVES.is_dir() else []


def connect() -> Client | None:
    """qBittorrent's web interface, once it answers (None: qBittorrent isn't running)."""
    deadline = time.monotonic() + STARTUP_WAIT
    while time.monotonic() < deadline:
        try:
            return Client(PASSWORD_FILE.read_text())
        except OSError:  # No password file: closed. Refused connection: still starting.
            if not PASSWORD_FILE.exists():
                return None
            time.sleep(2)
        except urllib.error.HTTPError as error:
            print(f"qBittorrent refused the login ({error.code}): notes kept", file=sys.stderr)
            return None
    return None


def main() -> None:
    pending = notes()
    if not pending:
        return
    client = connect()
    if client is None:
        print(f"{len(pending)} move(s) wait for qBittorrent")
        return
    for note in pending:
        try:
            move = json.loads(note.read_text())
            partial = follow(client, Path(move["src"]), Path(move["dest"]))
        except (OSError, ValueError, KeyError) as error:
            print(f"{note.name}: unreadable ({error}): set aside", file=sys.stderr)
            note.rename(note.with_suffix(".bad"))
            continue
        if partial:
            names = ", ".join(partial)
            subprocess.run(["notify-send", "qBittorrent",
                            f"{Path(move['src']).name} was moved out of a bigger torrent, which now misses those files: {names}"])
        note.unlink()


if __name__ == "__main__":
    main()
