"""Proton Drive through its client (x86-64_setup, config/app/Proton Drive/): a plain folder,
paths.CLOUD_ROOT, synced both ways: what is kept on this computer (pinned) is there, the rest is
online-only (not on disk), and what is hidden is left out altogether, as a selective sync leaves a
folder out. x86-64_setup's selection is by inclusion: the game library's platform folders list
their games, and a game is on this machine only while it is among this machine's choices
(paths.PROTON_DRIVE_CHOSEN, which Choose files writes too: set_kept()). The sync status comes from the
daemon's HTTP status (the tray's), the account's space and the commands from the `protondrive` command and the daemon's control socket; what Proton Drive holds and what is kept here, from the
daemon's own index (its database, read only). Blocking: off the UI thread."""

import hashlib
import http.client
import json
import logging
import os
import shutil
import socket
import sqlite3
import subprocess
import threading
import urllib.parse
import urllib.request
from contextlib import closing
from dataclasses import dataclass
from enum import Enum, auto
from pathlib import Path
from typing import Callable

import paths

log = logging.getLogger("save.proton_drive")

STATE_DB = paths.HOME / "app/Proton Drive/data/sync-state.sqlite"  # The client's index (its config.ts)
SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "protondrive/control.sock"
STATUS_URL = "http://127.0.0.1:49152/api/status"  # The daemon's status, as `proton_drive status` asks it
STATUS_STREAM = "/api/status/stream"  # The same, a line each time it changes (StatusPoller, as the tray follows it)
STREAM_RETRY_SECONDS = (1, 2, 4, 8, 15, 30)  # While the daemon can't be reached, tried again ever later
# A daemon older than the stream (a machine not rebuilt since): asked as before, this often. To go once every machine
# has been rebuilt with it.
OLD_DAEMON_POLL_SECONDS = 1.0


class NoStatusStream(OSError):
    """The daemon has no status stream (404): one older than it."""


class SyncStatus(Enum):
    OK = auto()
    SYNC = auto()
    PAUSED = auto()
    ERROR = auto()
    OFFLINE = auto()
    UNKNOWN = auto()


class ProtonDriveError(Exception):
    """The client isn't there, isn't signed in or refused a command."""


def _command() -> str:
    """The client's command: proton_drive, or protondrive on a machine not yet rebuilt with it."""
    return "proton_drive" if shutil.which("proton_drive") or not shutil.which("protondrive") else "protondrive"


def protondrive(*args: str, timeout: float = 60) -> str:
    """One `proton_drive` command's output."""
    try:
        r = subprocess.run([_command(), *args], capture_output=True, text=True, timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ProtonDriveError(f"Proton Drive didn't answer: {e}")
    if r.returncode != 0:
        lines = (r.stderr or r.stdout).strip().splitlines()
        raise ProtonDriveError(lines[-1] if lines else "Proton Drive refused")
    return r.stdout


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: Path, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self._path))


def control(method: str, route: str, body: dict | None = None, timeout: float = 60) -> dict:
    """One request on the daemon's control socket."""
    connection = _UnixConnection(SOCKET, timeout)
    try:
        payload = json.dumps(body) if body is not None else None
        connection.request(method, route, payload, {"Content-Type": "application/json"} if payload else {})
        response = connection.getresponse()
        answer = json.loads(response.read() or b"{}")
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise ProtonDriveError(f"Proton Drive didn't answer: {e}")
    finally:
        connection.close()
    if response.status != 200:
        raise ProtonDriveError(answer.get("error") or f"Proton Drive refused ({response.status})")
    return answer


def is_ready() -> bool:
    """Signed in and synced on this machine at least once (its folder is there)."""
    return STATE_DB.is_file() and (paths.CLOUD_ROOT / "consume").is_dir()


def pending(relative: str) -> bool:
    """Something of this path (a game) still waits to reach Proton Drive (an edit not uploaded yet). Not
    knowing (more waiting than it lists): taken as yes."""
    answer = json.loads(protondrive("status", "--pending", "--json"))
    items = answer.get("items") or []
    if any(i.get("path") == relative or str(i.get("path", "")).startswith(relative + "/") for i in items):
        return True
    return int(answer.get("total") or 0) > len(items)


def rel(path: Path) -> str:
    """A path in paths.CLOUD_ROOT as Proton Drive names it ('' for the root)."""
    try:
        relative = path.relative_to(paths.CLOUD_ROOT).as_posix()
    except ValueError:
        raise ProtonDriveError(f"Not in Proton Drive: {path}")
    return "" if relative == "." else relative


# --- What Proton Drive holds: the daemon's index (every node, kept here or online-only) ---

def _index() -> sqlite3.Connection:
    try:
        return sqlite3.connect(f"{STATE_DB.as_uri()}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error as e:
        raise ProtonDriveError(f"Proton Drive's index can't be read: {e}")


def children(folder: str) -> list[tuple[str, bool, int]]:
    """(name, is a folder, size) of what a folder of Proton Drive holds."""
    try:
        with closing(_index()) as db:
            parent = db.execute("SELECT uid FROM remote_nodes WHERE relPath = ?", (folder,)).fetchone()
            if parent is None:
                return []
            return [(name, kind == "folder", size) for name, kind, size in db.execute(
                "SELECT name, type, size FROM remote_nodes WHERE parentUid = ?", (parent[0],))]
    except sqlite3.Error as e:
        raise ProtonDriveError(f"Proton Drive's index can't be read: {e}")


def in_cloud(path: str) -> bool:
    """Whether Proton Drive has this path (the client's index): a game of the library a machine added
    itself (never uploaded: x86-64_setup's proton_drive_frozen) isn't."""
    try:
        with closing(_index()) as db:
            return db.execute("SELECT 1 FROM remote_nodes WHERE relPath = ?", (path,)).fetchone() is not None
    except sqlite3.Error as e:
        raise ProtonDriveError(f"Proton Drive's index can't be read: {e}")


def files(path: str) -> list[tuple[str, int]]:
    """(path, size) of a file, or of every file below a folder, as Proton Drive has them."""
    pattern = path.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
    try:
        with closing(_index()) as db:
            return list(db.execute(
                "SELECT relPath, size FROM remote_nodes WHERE type != 'folder' "
                "AND (relPath = ? OR relPath LIKE ? ESCAPE '\\')", (path, pattern)))
    except sqlite3.Error as e:
        raise ProtonDriveError(f"Proton Drive's index can't be read: {e}")


def pin_flags() -> dict[str, bool]:
    """The client's own marks, by path: kept on this computer (True) or online-only (False).
    The nearest mark at or above a path decides (kept()); the first sync keeps the whole drive."""
    try:
        with closing(_index()) as db:
            return {path: pin == "pinned" for path, pin in db.execute(
                "SELECT remote_nodes.relPath, availability.pin FROM availability "
                "JOIN remote_nodes ON remote_nodes.uid = availability.nodeUid "
                "WHERE availability.pin IS NOT NULL")}
    except sqlite3.Error as e:
        raise ProtonDriveError(f"Proton Drive's index can't be read: {e}")


def kept(path: str, flags: dict[str, bool]) -> bool:
    """Whether a path is kept on this computer (downloaded), by the nearest mark."""
    while True:
        if path in flags:
            return flags[path]
        if not path:
            return True  # The whole drive, kept by the first sync
        path = path.rpartition("/")[0]


def hidden() -> set[str]:
    """What is hidden from this computer (left out, as a selective sync leaves a folder out), by its path."""
    return {item["path"] for item in control("GET", "/availability/hidden")["items"]}


def is_hidden(path: str, hidden_paths: set[str]) -> bool:
    """Hidden by itself or by a folder above it."""
    while path:
        if path in hidden_paths:
            return True
        path = path.rpartition("/")[0]
    return False


def kept_list() -> list[str]:
    """This machine's own choices (the games kept here among them): x86-64_setup's selection includes them."""
    try:
        return [line.strip() for line in paths.PROTON_DRIVE_CHOSEN.read_text().splitlines() if line.strip()]
    except FileNotFoundError:
        return []


def set_kept(path: str, keep: bool):
    """Add a game to this machine's choices, or take it out (the selection follows: hourly, it hides what isn't
    included and brings back what is). What Choose files chose stays."""
    chosen = [entry for entry in kept_list() if entry != path] + ([path] if keep else [])
    paths.PROTON_DRIVE_CHOSEN.parent.mkdir(parents=True, exist_ok=True)
    staged = paths.PROTON_DRIVE_CHOSEN.with_name(paths.PROTON_DRIVE_CHOSEN.name + ".new")
    staged.write_text("".join(f"{entry}\n" for entry in chosen))
    staged.replace(paths.PROTON_DRIVE_CHOSEN)


# A change (hide, unhide, pin, free) has no time limit: the client answers once it is done (a pin once all of it is
# downloaded), which takes as long as that takes. Given up on, it went on all the same while it was called failed.


def hide(path: str):
    """Leave out of this computer: its copy here goes, the client stops even listing it."""
    protondrive("hide", f"/my-files/{path}", timeout=None)


def unhide(path: str):
    """Bring back what was left out: the client lists it again (online-only until it is kept, pin())."""
    protondrive("unhide", f"/my-files/{path}", timeout=None)


def pin(path: str):
    """Keep on this computer: it downloads (in a plain folder, the folders above it are made to hold it)."""
    protondrive("pin", f"/my-files/{path}", timeout=None)


def free(path: str):
    """Online-only: its copy here goes, it stays in Proton Drive."""
    protondrive("free", f"/my-files/{path}", timeout=None)


# --- Status ---

def _parse_status(answer: dict | None) -> SyncStatus:
    if not answer:
        return SyncStatus.OFFLINE
    state = answer.get("state")
    if not answer.get("loggedIn") or state == "error" or answer.get("accountMismatch") or answer.get("diskFull"):
        return SyncStatus.ERROR
    if state == "paused":
        return SyncStatus.PAUSED
    if state == "syncing" or answer.get("activeTransfers") or answer.get("pendingUploads"):
        return SyncStatus.SYNC
    return SyncStatus.OK


def _status_answer() -> dict:
    """The daemon's status, asked once: a request, not a process."""
    try:
        with urllib.request.urlopen(STATUS_URL, timeout=10) as response:
            return json.loads(response.read())
    except (OSError, ValueError) as e:
        raise ProtonDriveError(f"Proton Drive didn't answer: {e}")


@dataclass(frozen=True)
class Busy:
    """What Proton Drive is transferring or syncing now: paths as rel() names them."""
    paths: frozenset[str] = frozenset()      # All of it: files transferred, folders syncing
    uploads: frozenset[str] = frozenset()    # Files being sent
    downloads: frozenset[str] = frozenset()  # Files being brought


def _busy(answer: dict | None) -> Busy:
    if not answer:
        return Busy()
    transfers = {"upload": set(), "download": set()}
    for t in answer.get("activeTransfers") or []:
        if isinstance(t, dict) and (t.get("relPath") or "").strip("/"):
            transfers.setdefault(t.get("direction"), set()).add(t["relPath"].strip("/"))
    folders = {p.strip("/") for p in answer.get("syncingFolders") or [] if isinstance(p, str) and p.strip("/")}
    return Busy(frozenset(folders.union(*transfers.values())),
                frozenset(transfers["upload"]), frozenset(transfers["download"]))


def touches(folder: str, busy: Busy) -> bool:
    """Whether something busy is folder, in it, or a folder holding it (rel() paths)."""
    return any(p == folder or p.startswith(folder + "/") or folder.startswith(p + "/") for p in busy.paths)


_hashes: dict[tuple[str, int, int], str] = {}  # (path, size, mtime_ns) -> SHA-1: each content read once


def sha1(path: Path) -> str:
    """A file's SHA-1 (as Proton Drive's index records them)."""
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _hashes:
        digest = hashlib.sha1()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
        _hashes[key] = digest.hexdigest()
    return _hashes[key]


def uploaded(local_files: list[Path]) -> bool:
    """Whether Proton Drive holds each of these files (in paths.CLOUD_ROOT) as they are
    here: the same content in its index of the cloud."""
    try:
        with closing(_index()) as db:
            for path in local_files:
                row = db.execute("SELECT sha1, size FROM remote_nodes WHERE relPath = ?", (rel(path),)).fetchone()
                if row is None or (row[0] != sha1(path) if row[0] else row[1] != path.stat().st_size):
                    return False
    except (sqlite3.Error, ProtonDriveError, OSError):
        return False
    return True


def remote_size(path: str) -> int:
    """How many bytes a file, or every file below a folder, takes in Proton Drive, hidden or not:
    the daemon lists it afresh and only adds up (nothing is synced or recorded)."""
    return int(control("GET", "/remote/size?path=" + urllib.parse.quote(path), timeout=300)["size"])


def space() -> tuple[int, int] | None:
    """(used, total) bytes of the Proton account, None if unknown."""
    known = control("GET", "/vfs/space", timeout=20).get("space")
    return (known["usedSpace"], known["maxSpace"]) if known else None


def _status_stream(poller: "StatusPoller"):
    """The daemon's status stream: its lines as they come (one whole status each). Connecting may take a few
    seconds; then it waits for the next line however long. poller.stop() closes it (the read then ends)."""
    url = urllib.parse.urlsplit(STATUS_URL)
    conn = http.client.HTTPConnection(url.hostname, url.port or 80, timeout=10)
    poller._conn = conn
    try:
        conn.request("GET", STATUS_STREAM)
        response = conn.getresponse()
        if response.status == 404:
            raise NoStatusStream("the status stream answered 404")
        if response.status != 200:
            raise OSError(f"the status stream answered {response.status}")
        conn.sock.settimeout(None)
        while line := response.readline():
            yield line.decode("utf-8")
    finally:
        poller._conn = None
        conn.close()


class StatusPoller:
    """Proton Drive's status in the background, as the daemon sends it (GET /api/status/stream): reported each time it
    changes, nothing asked on a timer. While the stream is lost the status is OFFLINE, and the daemon is tried again
    after STREAM_RETRY_SECONDS, ever longer, starting over once connected."""

    def __init__(self, on_status_change: Callable[[SyncStatus], None],
                 on_busy_change: Callable[[Busy], None] | None = None):
        """on_busy_change: what is being transferred or synced (Busy), when it changes."""
        self._on_status_change = on_status_change
        self._on_busy_change = on_busy_change
        self._busy = Busy()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._conn: http.client.HTTPConnection | None = None
        self._current_status: SyncStatus | None = None  # None: not known yet (the first answer is always reported)

    @property
    def current_status(self) -> SyncStatus:
        return self._current_status or SyncStatus.UNKNOWN

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._follow, daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        conn = self._conn
        if conn is not None:
            try:
                conn.sock and conn.sock.shutdown(socket.SHUT_RDWR)  # The read waiting on it ends
            except OSError:
                pass
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _follow(self):
        attempt = 0
        while not self._stop.is_set():
            try:
                for line in _status_stream(self):
                    attempt = 0
                    if line.strip():
                        self._report(json.loads(line))
            except NoStatusStream:
                self._ask_old_daemon()
                continue
            except (OSError, ValueError, http.client.HTTPException, ProtonDriveError):
                pass
            if self._stop.is_set():
                return
            self._report(None)  # Lost or refused: offline until it answers again
            self._stop.wait(STREAM_RETRY_SECONDS[min(attempt, len(STREAM_RETRY_SECONDS) - 1)])
            attempt += 1

    def _ask_old_daemon(self):
        """A daemon older than the stream: asked once, then again OLD_DAEMON_POLL_SECONDS later (the stream tried
        first each time, so a daemon restarted newer is followed at once)."""
        try:
            answer = _status_answer()
        except ProtonDriveError:
            answer = None
        self._report(answer)
        self._stop.wait(OLD_DAEMON_POLL_SECONDS)

    def _report(self, answer: dict | None):
        status = _parse_status(answer)
        busy = _busy(answer)
        if busy != self._busy:
            self._busy = busy
            if self._on_busy_change:
                try:
                    self._on_busy_change(busy)
                except Exception as e:
                    log.warning(f"Busy paths callback failed: {e}")
        if status != self._current_status:
            log.info(f"Proton Drive status: {self.current_status.name} -> {status.name}")
            self._current_status = status
            try:
                self._on_status_change(status)
            except Exception as e:
                log.warning(f"Status change callback failed: {e}")
