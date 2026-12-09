"""The other machines' Homes: what each one has of the game library, and jobs on it.

On today's layout (paths.HOME_IS_PROTON_DRIVE) the game library is in each machine's home
(paths.CLOUD_CONTENT): the games Proton Drive keeps there, and those the machine added itself, which
stay on it. The storage panel shows a row for each machine's Home.

Each machine publishes what it has (publish()): consume/play/digital/devices/<host>.json in Proton
Drive, which every machine keeps (x86-64_setup's proton_drive_always): its layout, its home's space,
the games in its Home and their sizes. Another machine's row shows what it had when it last
published, even while it is off; publish() runs when this interface starts, after each job and
after each rescan of the drives, and on a machine where a job runs (play/remote.py).

One answering SSH is online (reachable(); x86-64_setup's machines reach each other on the tailnet,
each knowing the others' keys). A job there runs this interface's play/remote.py on it (remote()),
or rsync for a copy to or from it (copy_to(), copy_from()). A machine on the layout before (Proton
Drive's folder in ~/cloud) is shown but never used: a game copied into its library would be
uploaded.

Standard library only (no Qt); the blocking calls are for worker threads.
"""

import json
import logging
import os
import shlex
import shutil
import socket
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import paths
from play import storage
from play.storage import Cancelled, JobError, Progress, format_size

log = logging.getLogger("play.devices")

LAYOUT = 2  # Today's layout: the library in the home (1: in ~/cloud/Proton Drive)
STATUS_DIR = paths.DIGITAL / "devices"
# Where another machine (today's layout, the same user) has the library and this interface
LIBRARY_IN_HOME = paths.CLOUD_CONTENT.relative_to(paths.CLOUD_ROOT)
REMOTE_HOME = Path("/home") / paths.HOME.name
REMOTE_INTERFACE = REMOTE_HOME / "produce/x86-64_setup/config/app/Digital Play Interface"
REMOTE_PYTHON = REMOTE_HOME / "app/Digital Play Interface/venv/bin/python"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4"]
GIB = 1 << 30


def this_host() -> str:
    return socket.gethostname()


@dataclass(frozen=True)
class Device:
    host: str
    layout: int
    updated: str  # ISO time of its last publish()
    total: int  # Its home's disk
    free: int
    games: dict[str, int] = field(default_factory=dict)  # "<platform>/<name>" -> bytes

    @property
    def usable(self) -> bool:
        """On today's layout: a game can be put in its library."""
        return self.layout >= LAYOUT

    def library(self, platform: str) -> Path:
        """Its platform folder (its path there)."""
        return REMOTE_HOME / LIBRARY_IN_HOME / platform

    def size(self, platform: str, name: str) -> int | None:
        return self.games.get(f"{platform}/{name}")


# --- What this machine has ---

def _home_games(previous: dict[str, int]) -> dict[str, int]:
    """The games in this machine's library ("<platform>/<name>" -> bytes): what is here of it, a
    game not being written (no hidden .partial). A size known from the last publish is kept."""
    games = {}
    try:
        platforms = [e for e in os.scandir(paths.CLOUD_CONTENT) if e.is_dir() and not e.name.startswith(".")]
    except OSError:
        return {}
    for platform in platforms:
        try:
            entries = [e for e in os.scandir(platform.path) if not e.name.startswith(".")]
        except OSError:
            continue
        for entry in entries:
            key = f"{platform.name}/{entry.name}"
            games[key] = previous[key] if key in previous else storage.folder_size(entry.path)
    return games


def _status_file(host: str) -> Path:
    return STATUS_DIR / f"{host}.json"


def _device(data: dict) -> Device:
    return Device(data["host"], int(data.get("layout", 1)), data.get("updated", ""), int(data.get("total", 0)),
                  int(data.get("free", 0)), {str(k): int(v) for k, v in (data.get("games") or {}).items()})


def _as_dict(device: Device) -> dict:
    return {"host": device.host, "layout": device.layout, "updated": device.updated, "total": device.total,
            "free": device.free, "games": dict(sorted(device.games.items()))}


def read(host: str) -> Device | None:
    try:
        return _device(json.loads(_status_file(host).read_text()))
    except (OSError, ValueError, KeyError, TypeError):
        return None


# What a job there said it has now (remote() reads its status, published there), until Proton
# Drive brings the same here: the newer of the two counts
_fresh: dict[str, Device] = {}


def others() -> list[Device]:
    """The other machines that published, by name."""
    try:
        hosts = {f.stem for f in STATUS_DIR.glob("*.json")} | set(_fresh)
    except OSError:
        hosts = set(_fresh)
    found = []
    for host in sorted(hosts - {this_host()}):
        candidates = [d for d in (read(host), _fresh.get(host)) if d is not None]
        if candidates:
            found.append(max(candidates, key=lambda d: d.updated))
    return found


# The other machines answering SSH now (refresh_online(), in a worker thread)
ONLINE: set[str] = set()


def refresh_online() -> bool:
    """Ask each other machine (blocking: a few seconds each, at most). Whether ONLINE changed."""
    now = {d.host for d in others() if reachable(d.host)}
    changed = now != ONLINE
    ONLINE.clear()
    ONLINE.update(now)
    return changed


@dataclass(frozen=True)
class RemoteLocation(storage.Location):
    """Another machine's Home, as a row of the storage panel (play.storage.Location's fields: its
    platform folder there for path and root)."""
    device: Device | None = None

    @property
    def available(self) -> bool:
        return self.device is not None and self.device.usable and self.device.host in ONLINE

    def space(self) -> "storage.Space | None":
        """Its home's, as it last said."""
        return storage.Space(self.device.total, self.device.free) if self.device and self.device.total else None


def locations(platform: str) -> list[RemoteLocation]:
    """Each other machine's Home, for a platform's games."""
    return [RemoteLocation(d.host, "remote", d.library(platform), d.library(platform), True, d) for d in others()]


_publishing = threading.Lock()


def publish() -> Device | None:
    """Write this machine's status if it changed (its space only counts by the GiB: Proton Drive
    uploads each write). Blocking (measures new games): off the UI thread. None: couldn't."""
    with _publishing:
        host = this_host()
        before = read(host)
        layout = LAYOUT if paths.HOME_IS_PROTON_DRIVE else 1
        try:
            usage = shutil.disk_usage(paths.HOME)
        except OSError:
            return before
        games = _home_games(before.games if before else {}) if layout >= LAYOUT else {}
        if (before and before.layout == layout and before.games == games and before.total // GIB == usage.total // GIB
                and before.free // GIB == usage.free // GIB):
            return before
        device = Device(host, layout, datetime.now().isoformat(timespec="seconds"), usage.total, usage.free, games)
        try:
            STATUS_DIR.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=STATUS_DIR, prefix=f".{host}.", suffix=".tmp")
            with os.fdopen(fd, "w") as f:
                json.dump({"host": device.host, "layout": device.layout, "updated": device.updated,
                           "total": device.total, "free": device.free, "games": dict(sorted(games.items()))}, f,
                          indent=1, ensure_ascii=False)
            os.replace(tmp, _status_file(host))
        except OSError as e:
            log.warning(f"Couldn't publish this machine's games: {e}")
            return before
        return device


# --- The others ---

def reachable(host: str) -> bool:
    """It answers SSH (a few seconds at most): blocking."""
    try:
        return subprocess.run([*SSH, host, "true"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=8).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


class NotLoggedIn(storage.NotLoggedIn):
    """steamcmd on that machine has no login of the account."""


def remote_command(*args: str) -> str:
    """The shell command that runs play/remote.py there (its interface, its venv)."""
    return (f"cd {shlex.quote(str(REMOTE_INTERFACE))} && "
            f"exec {shlex.quote(str(REMOTE_PYTHON))} -m play.remote {' '.join(shlex.quote(a) for a in args)}")


def remote(host: str, args: list[str], on_progress: Progress, cancel: threading.Event) -> str:
    """Run play/remote.py there with args; its progress comes to on_progress. Returns what it says it
    did; raises JobError (NotLoggedIn: steamcmd has no login of the account there)."""
    result = {"done": None, "error": None, "login": False}

    def on_line(line: str):
        try:
            message = json.loads(line)
        except ValueError:
            log.debug(f"{host}: {line}")
            return
        if "progress" in message:
            on_progress(message["progress"], message.get("text", ""))
        elif "done" in message:
            result["done"] = str(message["done"])
        elif "error" in message:
            result["error"] = str(message["error"])
            result["login"] = bool(message.get("login"))
        elif "status" in message:
            try:
                _fresh[host] = _device(message["status"])
            except (KeyError, TypeError, ValueError):
                pass

    code = storage._run([*SSH, host, remote_command(*args)], on_line, cancel)
    if cancel.is_set():
        raise Cancelled()
    if result["login"]:
        raise NotLoggedIn(result["error"] or "Not logged in")
    if code != 0 or result["error"]:
        raise JobError(f"On {host}: {result['error'] or f'it stopped (exit code {code})'}")
    return result["done"] or ""


def login_command(host: str, account: str) -> list[str]:
    """A terminal here running steamcmd's login there (password and Steam Guard, once)."""
    inner = storage.login_inner(account)
    return ["konsole", "--separate", "-e", "ssh", "-t", host, inner]


def login(host: str, account: str, on_progress: Progress, cancel: threading.Event):
    """Open the terminal and wait until it's closed."""
    storage.wait_for_terminal(login_command(host, account), f"Log in to {account} on {host} in the terminal...",
                              on_progress, cancel)


_RSYNC = ["rsync", "-a", "--partial", "--no-inc-recursive", "--info=progress2"]


def _rsync(source: str, target: str, size: int, on_progress: Progress, cancel: threading.Event):
    def on_line(line: str):
        m = storage._RSYNC_PROGRESS.match(line)
        if m:
            done = int(m.group(1).replace(",", ""))
            on_progress(done / size if size else None, f"Copying: {format_size(done)} / {format_size(size)} ({m.group(3)})")

    code = storage._run([*_RSYNC, "-e", " ".join(SSH), source, target], on_line, cancel)
    if cancel.is_set():
        raise Cancelled()
    if code != 0:
        raise JobError(f"rsync failed (exit code {code})")


def copy_to(host: str, src: Path, device: Device, platform: str, on_progress: Progress,
            cancel: threading.Event) -> Path:
    """Copy a game (folder or file) of this machine into that machine's library: written under a
    hidden name, which it gets once complete (play/remote.py finish). Returns its path there."""
    if not device.usable:
        raise JobError(f"{host} is on the layout before: not yet")
    dest = device.library(platform) / src.name
    if device.size(platform, src.name) is not None:
        raise JobError(f"Already on {host}")
    size = storage.folder_size(src)
    if size > device.free:
        raise JobError(f"Not enough space on {host}: needs {format_size(size)}, {format_size(device.free)} free")
    container = storage.partial_path(dest)  # The game goes in it, then out of it under its name once complete
    on_progress(None, f"Copying to {host}...")
    remote(host, ["prepare", str(container)], on_progress, cancel)
    _rsync(str(src), f"{host}:{container}/", size, on_progress, cancel)  # (rsync protects a remote path's spaces itself)
    remote(host, ["finish", str(container / src.name), str(dest)], on_progress, cancel)
    return dest


def copy_from(host: str, device: Device, platform: str, name: str, dest_loc: "storage.Location",
              on_progress: Progress, cancel: threading.Event) -> Path:
    """Copy a game of that machine into a location here (hidden name until complete)."""
    src = device.library(platform) / name
    dest = dest_loc.path / name
    if dest.exists():
        raise JobError(f"Already there: {dest}")
    size = device.size(platform, name) or 0
    dest_loc.path.mkdir(parents=True, exist_ok=True)
    if size > shutil.disk_usage(dest_loc.path).free:
        raise JobError("Not enough space here")
    container = storage.partial_path(dest)  # The game goes in it (a folder or a file: rsync copies it whole)
    try:
        container.mkdir(exist_ok=True)
        _rsync(f"{host}:{src}", f"{container}/", size, on_progress, cancel)
        os.rename(container / name, dest)
        container.rmdir()
    except (JobError, OSError) as e:
        storage._remove(container)
        raise e if isinstance(e, JobError) else JobError(f"Copy failed: {e}")
    return dest
