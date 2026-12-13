"""qBittorrent: a game's download with it (download()), and notes when a game moves.

Download. A game whose games.tsv Source is a torrent's infohash (Game.torrent_hash) is downloaded
by the qBittorrent of the machine it goes to, which then seeds it. Each torrent is laid out (names,
folders, skipped files) as in the qBittorrent that has it already (the desktop's): on that machine
the torrent is pointed at the place and started; on another, its <hash>.torrent and <hash>.fastresume
are ported into its qBittorrent (paths.QBITTORRENT_STATE/<host>/: read over SSH from the machine that
has them, else from Proton Drive), qBittorrent closed while they go in and started again. Never what
is in zZzZz/ (extras, other games of a pack). A torrent whose files are platform folders ("19711101
Arcade/dkong.zip": the MAME packs) is saved in the folder that holds the platform folders, any other
in the platform folder. Torrents downloaded together: paths.TORRENT_GROUPS (both MAME packs). While
it downloads, qBittorrent keeps the files in a hidden folder there (its download path) and moves them
into place once complete: a half-downloaded game never shows as installed. Blocking: worker threads.

Notes. One JSON file per move ({"src": ..., "dest": ...}) in ~/app/qBittorrent/moves/:
this machine's qBittorrent (each machine has its own torrents) is pointed at the
new place as soon as it runs (x86-64_setup's config/app/qBittorrent/follow_moves.py),
and the note deleted. Every move gets a note: only qBittorrent knows whether a
torrent had files there.
"""

import json
import logging
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import paths
from paths import QBITTORRENT_MOVES
from play import bencode, scan, storage
from play.storage import Cancelled, JobError, Progress, format_size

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
    """A copy of a game was deleted: a torrent that had it takes a copy that is left (the
    first listed), so it never misses its files; a torrent on another copy stays where it is
    (follow_moves.py finds no torrent in the deleted copy). A note like a move's; nothing to
    note when no copy is left."""
    if not remaining:
        return None
    return record_move(path, remaining[0], moves)


# --- Download ---

WEBUI = "http://127.0.0.1:8085"  # x86-64_setup's qBittorrent (this machine only)
START_WAIT = 180  # Its launcher waits for Proton Drive first
POLL_S = 2
EXTRAS = "zZzZz"
# States a torrent is still busy in (finished or not)
_BUSY = ("moving", "checkingUP", "checkingDL", "checkingResumeData", "metaDL", "forcedMetaDL", "allocating")
_FAILED = ("error", "missingFiles")


class Client:
    """qBittorrent's web interface, logged in (once: repeated refused logins get 127.0.0.1 banned)."""

    def __init__(self, password: str):
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        if self.call("auth/login", username="admin", password=password).strip() != "Ok.":
            raise JobError("qBittorrent refused the login")

    def call(self, route: str, **fields) -> str:
        """route: the API's ("torrents/info"); fields: its parameters (some named path)."""
        data = urllib.parse.urlencode(fields).encode() if fields else None
        request = urllib.request.Request(f"{WEBUI}/api/v2/{route}", data, {"Referer": WEBUI})
        with self.opener.open(request, timeout=30) as response:
            return response.read().decode()

    def json(self, route: str, **fields):
        return json.loads(self.call(route, **fields) or "null")

    def torrents(self, hashes: list[str]) -> dict[str, dict]:
        return {t["hash"]: t for t in self.json("torrents/info", hashes="|".join(hashes))}


def connect() -> Client | None:
    """This machine's qBittorrent if it runs (None: it doesn't answer)."""
    try:
        password = paths.QBITTORRENT_PASSWORD.read_text().strip()
    except OSError:
        return None
    try:
        return Client(password)
    except (OSError, urllib.error.URLError):
        return None


def start(on_progress: Progress, cancel: threading.Event) -> Client:
    """Start qBittorrent (its launcher, in the user's session: systemd-run) unless it runs; back once it answers."""
    client = connect()
    if client is not None:
        return client
    on_progress(None, "Starting qBittorrent...")
    try:
        subprocess.run(["systemd-run", "--user", "--collect", "--quiet", paths.QBITTORRENT_LAUNCHER],
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.SubprocessError) as e:
        raise JobError(f"Couldn't start qBittorrent: {e}")
    end = time.monotonic() + START_WAIT
    while time.monotonic() < end:
        if cancel.wait(POLL_S):
            raise Cancelled()
        client = connect()
        if client is not None:
            return client
    raise JobError("qBittorrent didn't start")


def _running() -> bool:
    return subprocess.run(["pgrep", "-x", "qbittorrent"], capture_output=True).returncode == 0


def shutdown(client: Client, on_progress: Progress, cancel: threading.Event):
    """Close qBittorrent (it saves every torrent first); back once it's gone."""
    on_progress(None, "Closing qBittorrent...")
    try:
        client.call("app/shutdown")
    except (OSError, urllib.error.URLError):
        pass  # (It may close before it answers)
    end = time.monotonic() + 60
    while _running():
        if time.monotonic() > end:
            raise JobError("qBittorrent didn't close")
        if cancel.wait(1):
            raise Cancelled()


def group(torrent_hash: str, groups_file: Path | None = None) -> list[str]:
    """The torrents downloaded with this one (paths.TORRENT_GROUPS), itself first."""
    try:
        groups = json.loads((groups_file or paths.TORRENT_GROUPS).read_text())
    except (OSError, ValueError):
        groups = []
    for hashes in groups:
        hashes = [h.lower() for h in hashes]
        if torrent_hash in hashes:
            return [torrent_hash] + [h for h in hashes if h != torrent_hash]
    return [torrent_hash]


def _is_extra(name: str) -> bool:
    return name.split("/", 1)[0] == EXTRAS or f"/{EXTRAS}/" in name


def is_pack(names: list[str]) -> bool:
    """Its files (but extras) are in platform folders ("19711101 Arcade/dkong.zip"): saved in the folder
    that holds the platform folders."""
    kept = [n for n in names if n and not _is_extra(n)]
    return bool(kept) and all(scan._platform_of(n.split("/", 1)[0]) and "/" in n for n in kept)


def save_path(platform_folder: Path, names: list[str]) -> Path:
    """Where a torrent with these files is saved for a place's platform folder."""
    if not is_pack(names):
        return platform_folder
    if not scan._platform_of(platform_folder.name):
        raise JobError(f"{platform_folder} holds no platform folders: a pack can't go there")
    return platform_folder.parent


def hidden_folder(save: Path, torrent_hash: str) -> Path:
    """Where qBittorrent keeps a torrent's files until they're complete."""
    return storage.partial_path(save / f"qBittorrent {torrent_hash[:8]}")


def ported(resume: dict, save: Path, download: Path, keep_stats: bool = False) -> dict:
    """A fastresume for a download into save: downloaded first in download, started, with nothing of what was
    downloaded before (it downloads, checking what is there), never an extra. keep_stats: this machine's own
    (its upload counts stay; another machine's start from nothing)."""
    d = dict(resume)
    for key in (b"pieces", b"unfinished", b"piece_priority", b"peers", b"peers6", b"banned_peers", b"banned_peers6",
                b"verified"):
        d.pop(key, None)
    d[b"qBt-savePath"] = str(save).encode()
    d[b"qBt-downloadPath"] = str(download).encode()
    d[b"save_path"] = str(download).encode()  # (libtorrent's: where the files are now)
    d[b"paused"], d[b"auto_managed"], d[b"seed_mode"] = 0, 1, 0
    for key in (b"completed_time", b"finished_time", b"seeding_time", b"active_time", b"total_downloaded",
                b"total_uploaded", b"last_download", b"last_upload", b"last_seen_complete"):
        if key in d and not (keep_stats and key in (b"total_downloaded", b"total_uploaded", b"active_time")):
            d[key] = 0
    names = _mapped_names(d)
    priorities = list(d.get(b"file_priority") or [])
    for i, name in enumerate(names):
        if i < len(priorities) and _is_extra(name):
            priorities[i] = 0
    d[b"file_priority"] = priorities
    return d


def _mapped_names(resume: dict) -> list[str]:
    return [n.decode("utf-8", "replace") for n in resume.get(b"mapped_files") or []]


def _holder(torrent_hash: str) -> str | None:
    """A machine whose qBittorrent has the torrent (its folder in paths.QBITTORRENT_STATE), the desktop first."""
    from save import proton_drive
    name = f"{torrent_hash}.fastresume"
    try:
        machines = sorted((e.name for e in os.scandir(paths.QBITTORRENT_STATE) if e.is_dir()),
                          key=lambda m: m != "desktop")
    except OSError:
        machines = []
    for machine in machines:
        if (paths.QBITTORRENT_STATE / machine / name).is_file():
            return machine
    try:  # Online-only here: Proton Drive's index knows it
        state = proton_drive.rel(paths.QBITTORRENT_STATE)
        machines = sorted((m for m, is_dir, _ in proton_drive.children(state) if is_dir), key=lambda m: m != "desktop")
        for machine in machines:
            if any(child == name for child, _, _ in proton_drive.children(f"{state}/{machine}")):
                return machine
    except proton_drive.ProtonDriveError:
        pass
    return None


def _fetch(machine: str, name: str) -> bytes:
    """One of a machine's qBittorrent files: here if Proton Drive keeps it, else over SSH from that machine,
    else from Proton Drive (kept here while it's read)."""
    from play import devices, proton_sync
    path = paths.QBITTORRENT_STATE / machine / name
    if path.is_file():
        return path.read_bytes()
    there = devices.REMOTE_HOME / path.relative_to(paths.CLOUD_ROOT)
    try:
        r = subprocess.run([*devices.SSH, machine, "cat", str(there)], capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        if r.returncode == 0 and r.stdout:
            return r.stdout
    except (OSError, subprocess.TimeoutExpired):
        pass
    proton_sync.download(path, lambda f, t: None, threading.Event())
    try:
        return path.read_bytes()
    except OSError as e:
        raise JobError(f"Couldn't read {name}: {e}")
    finally:
        proton_sync._keep(path, False)


def _prepare(hashes: list[str], platform_folder: Path, on_progress: Progress, cancel: threading.Event
             ) -> tuple[dict[str, Path], list[str]]:
    """The torrents into this machine's qBittorrent, ready to download into the place: its own rewritten,
    another machine's ported (qBittorrent closed meanwhile: it reads them when it starts). Their save paths,
    and those that were another machine's."""
    own = paths.QBITTORRENT_STATE / storage.this_host()
    foreign = {}  # Hash -> (its .torrent, its fastresume), from the machine that has it
    for h in hashes:
        if (own / f"{h}.fastresume").is_file():
            continue
        holder = _holder(h)
        if holder is None:
            raise JobError(f"No qBittorrent has the torrent {h[:8]}: add it on the desktop first")
        on_progress(None, f"Getting the torrent from {storage.host_title(holder)}...")
        foreign[h] = (_fetch(holder, f"{h}.torrent"), _fetch(holder, f"{h}.fastresume"))
    client = connect()
    if client is not None:
        shutdown(client, on_progress, cancel)  # (It saves its own fastresumes as it closes: read after)
    own.mkdir(parents=True, exist_ok=True)
    saves = {}
    for h in hashes:
        if h in foreign:
            torrent, raw = foreign[h]
            _write(own / f"{h}.torrent", torrent)
        else:
            raw = (own / f"{h}.fastresume").read_bytes()
        resume = bencode.decode(raw)
        save = save_path(platform_folder, _mapped_names(resume))
        saves[h] = save
        _write(own / f"{h}.fastresume",
               bencode.encode(ported(resume, save, hidden_folder(save, h), keep_stats=h not in foreign)))
    return saves, list(foreign)


def _write(path: Path, data: bytes):
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _finish(client: Client, hashes: list[str], saves: dict[str, Path]):
    """Complete: no download path any more, the hidden folders gone if empty."""
    for h in hashes:
        client.call("torrents/setDownloadPath", id=h, path="")
        _remove_empty(hidden_folder(saves[h], h))


def _remove_empty(folder: Path):
    for root, _, _ in sorted(os.walk(folder), key=lambda w: -len(w[0])):
        try:
            os.rmdir(root)
        except OSError:
            pass


def download(hashes: list[str], platform_folder: Path, on_progress: Progress, cancel: threading.Event):
    """Download torrents into a place (its platform folder) with this machine's qBittorrent; back once
    their files are in place. Cancelled: stopped, what was downloaded deleted (a ported torrent removed)."""
    saves, foreign = _prepare(hashes, platform_folder, on_progress, cancel)
    client = start(on_progress, cancel)
    try:
        _follow(client, hashes, saves, on_progress, cancel)
    except Cancelled:
        on_progress(None, "Removing what was downloaded...")
        _cancel(client, foreign, [h for h in hashes if h not in foreign], saves)
        raise
    _finish(client, hashes, saves)


def _follow(client: Client, hashes: list[str], saves: dict[str, Path], on_progress: Progress, cancel: threading.Event):
    """qBittorrent's progress until every torrent is complete and its files moved into place."""
    while True:
        torrents = client.torrents(hashes)
        if len(torrents) < len(hashes):
            raise JobError("qBittorrent lost the torrent")
        failed = [t for t in torrents.values() if t["state"] in _FAILED]
        if failed:
            raise JobError(f"qBittorrent: {failed[0]['name']}: {failed[0]['state']}")
        done = sum(t.get("completed", 0) for t in torrents.values())
        total = sum(t.get("size", 0) for t in torrents.values())
        moved = all(not Path(t["content_path"]).is_relative_to(hidden_folder(saves[h], h))
                    for h, t in torrents.items())
        if all(t["progress"] >= 1 and t["state"] not in _BUSY for t in torrents.values()) and moved:
            return
        speed = sum(t.get("dlspeed", 0) for t in torrents.values())
        if any(t["state"] == "moving" for t in torrents.values()):
            on_progress(None, "Moving into place...")
        else:
            on_progress(done / total if total else None,
                        f"qBittorrent: {format_size(done)} / {format_size(total)} ({format_size(speed)}/s)")
        if cancel.wait(POLL_S):
            raise Cancelled()


def _cancel(client: Client, ported_hashes: list[str], present: list[str], saves: dict[str, Path]):
    try:
        if ported_hashes:
            client.call("torrents/delete", hashes="|".join(ported_hashes), deleteFiles="true")
        if present:
            client.call("torrents/stop", hashes="|".join(present))
            for h in present:
                shutil.rmtree(hidden_folder(saves[h], h), ignore_errors=True)
                client.call("torrents/setDownloadPath", id=h, path="")
    except (OSError, urllib.error.URLError) as e:
        log.warning(f"Couldn't undo the download in qBittorrent: {e}")
