"""Every machine's places: what each one has of the game library, and jobs on another one.

On today's layout (paths.HOME_IS_PROTON_DRIVE) the game library is in each machine's home
(paths.CLOUD_CONTENT): the games Proton Drive keeps there, and those the machine added itself, which
stay on it. Some machines have drives too (~/mnt: the desktop's, the USB HDD of whichever has it).
The storage panel shows every machine's places (locations()), in the same order on each machine:
every machine's Home (named after it) by machine name, then the drives, each once, by its own name
(play.scan.STORAGES order), whichever machine it is in.

Each other machine is asked what it has when this interface starts, and every minute after
(refresh_online(): play/remote.py status over SSH, every machine of x86-64_setup's config/hosts.py at
once): its layout, its home's space, the games in its Home and their sizes, and the same for each of
its drives. Nothing of it is kept: a machine that doesn't answer has no rows. One that answers is
online (x86-64_setup's machines reach each other on the tailnet, each knowing the others' keys).
A job there runs this interface's play/remote.py on it (remote()),
or rsync for a copy to or from it (copy_to(), copy_from()). A machine on the layout before (Proton
Drive's folder in ~/cloud) is shown but never used: a game copied into its library would be
uploaded.

Standard library only (no Qt); the blocking calls are for worker threads.
"""

import importlib.util
import json
import logging
import os
import shlex
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import paths
from play import scan, storage
from play.storage import Cancelled, JobError, Progress, format_size

log = logging.getLogger("play.devices")

LAYOUT = 2  # Today's layout: the library in the home (1: in ~/cloud/Proton Drive)
SIZES_FILE = paths.GAME_SIZES  # The sizes of this machine's games as last measured (_size())
STATUS_TIMEOUT_S = 300  # How long a machine may take to say what it has (the first time, it measures its games)
# Where another machine (today's layout, the same user) has the library and this interface
LIBRARY_IN_HOME = paths.CLOUD_CONTENT.relative_to(paths.CLOUD_ROOT)
REMOTE_HOME = Path("/home") / paths.HOME.name
REMOTE_INTERFACE = REMOTE_HOME / "produce/x86-64_setup/config/app/Digital Play Interface"
REMOTE_PYTHON = REMOTE_HOME / "app/Digital Play Interface/venv/bin/python"
SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=4"]
GIB = 1 << 30


def this_host() -> str:
    return storage.this_host()


def hosts() -> tuple[str, ...]:
    """Every machine: x86-64_setup's one list of them (config/hosts.py, import-free)."""
    spec = importlib.util.spec_from_file_location("x86_64_setup_hosts", Path(__file__).resolve().parents[3] / "hosts.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(module.HOSTS)


@dataclass(frozen=True)
class Drive:
    """One of a machine's drives (its ~/mnt mount point), as it said."""
    name: str  # Its mount point's name ("NVMe_SSD_1000GB")
    storage: str  # play.scan.STORAGES label (colour)
    mounted: bool = False  # Plugged in (else nothing else is known)
    total: int = 0
    free: int = 0
    root: str = ""  # Its play.scan root there
    folders: dict[str, str] = field(default_factory=dict)  # Platform -> its folder there
    makes: bool = False  # A missing platform folder can be made in it (play.storage.can_make_platform_folders)
    games: dict[str, int] = field(default_factory=dict)  # "<platform>/<name>" -> bytes

    def folder(self, platform: str) -> Path | None:
        """Its folder of a platform (None: it can't hold that platform's games)."""
        if platform in self.folders:
            return Path(self.folders[platform])
        return Path(self.root) / platform if self.makes and self.root else None


@dataclass(frozen=True)
class Device:
    host: str
    layout: int
    updated: str  # ISO time it said it
    total: int  # Its home's disk
    free: int
    games: dict[str, int] = field(default_factory=dict)  # "<platform>/<name>" -> bytes
    drives: tuple[Drive, ...] = ()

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

def _size(path: str, known: dict[str, int], measured: dict[str, int]) -> int:
    """A game's size: a file's, always read (a ROM patched in place keeps its name); a folder's, the
    one known (SIZES_FILE) if any: walking it again would wake a sleeping HDD. Kept in measured."""
    size = known.get(path)
    if size is None or os.path.isfile(path):
        size = storage.folder_size(path)
    measured[path] = size
    return size


def _home_games(known: dict[str, int], measured: dict[str, int]) -> dict[str, int]:
    """The games in this machine's library ("<platform>/<name>" -> bytes): what is here of it, a
    game not being written (no hidden .partial), with its size (_size())."""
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
            games[key] = _size(entry.path, known, measured)
    return games


def _drives(known: dict[str, int], measured: dict[str, int]) -> tuple[Drive, ...]:
    """This machine's drives (those it has a mount point for), in play.scan.STORAGES order: each one's
    space and games, with their sizes (_size())."""
    drives = []
    platforms = None
    for root in scan.ROOTS:
        if not root.is_relative_to(scan.MNT):
            continue
        name = storage._location_name(root)
        if not (scan.MNT / name).is_dir():
            continue  # Not this machine's
        label = scan.storage_of(root) or ""
        try:
            usage = shutil.disk_usage(root) if storage._mounted(root) and root.is_dir() else None
        except OSError:
            usage = None
        if usage is None:
            drives.append(Drive(name, label))
            continue
        platforms = storage.platforms() if platforms is None else platforms
        folders = {}
        for platform in platforms:
            folder = storage._platform_folder(root, platform)
            if folder is not None and folder.is_dir():
                folders[platform] = str(folder)
        games = {}
        for platform, _, path in scan.scan_root(root):
            key = f"{platform}/{Path(path).name}"
            games[key] = _size(str(path), known, measured)
        drives.append(Drive(name, label, True, usage.total, usage.free, str(root), folders,
                            storage.can_make_platform_folders(root), games))
    order = list(scan.STORAGES)
    drives.sort(key=lambda d: order.index(d.storage) if d.storage in order else len(order))
    return tuple(drives)


def _drive(data: dict) -> Drive:
    return Drive(str(data["name"]), str(data.get("storage", "")), bool(data.get("mounted")), int(data.get("total", 0)),
                 int(data.get("free", 0)), str(data.get("root", "")),
                 {str(k): str(v) for k, v in (data.get("folders") or {}).items()}, bool(data.get("makes")),
                 {str(k): int(v) for k, v in (data.get("games") or {}).items()})


def _device(data: dict) -> Device:
    return Device(data["host"], int(data.get("layout", 1)), data.get("updated", ""), int(data.get("total", 0)),
                  int(data.get("free", 0)), {str(k): int(v) for k, v in (data.get("games") or {}).items()},
                  tuple(_drive(d) for d in data.get("drives") or ()))


def _drive_dict(drive: Drive) -> dict:
    return {"name": drive.name, "storage": drive.storage, "mounted": drive.mounted, "total": drive.total,
            "free": drive.free, "root": drive.root, "folders": dict(sorted(drive.folders.items())),
            "makes": drive.makes, "games": dict(sorted(drive.games.items()))}


def _as_dict(device: Device) -> dict:
    return {"host": device.host, "layout": device.layout, "updated": device.updated, "total": device.total,
            "free": device.free, "games": dict(sorted(device.games.items())),
            "drives": [_drive_dict(d) for d in device.drives]}


# What each other machine answering said it has (refresh_online(), and after a job there: remote())
_live: dict[str, Device] = {}


def others() -> list[Device]:
    """The other machines answering, by name, with what they said they have."""
    me = this_host()
    return [_live[host] for host in sorted(_live) if host != me]


# The other machines answering SSH now (refresh_online(), in a worker thread)
ONLINE: set[str] = set()


# How fast each other machine sends to this one (MB/s), measured once a session when it first answers
LINK_MBPS: dict[str, float] = {}
LINK_SAMPLE = 32_000_000  # Bytes streamed to measure it (a second or less)
DEFAULT_LINK_MBPS = 50.0  # A link not measured (between two other machines)


def measure_link(host: str) -> float | None:
    """MB/s from that machine to this one: a stream of zeros over SSH, timed. Blocking."""
    start = time.monotonic()
    try:
        r = subprocess.run([*SSH, host, f"head -c {LINK_SAMPLE} /dev/zero"], capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    elapsed = time.monotonic() - start
    if r.returncode != 0 or len(r.stdout) != LINK_SAMPLE or elapsed <= 0:
        return None
    return LINK_SAMPLE / 1e6 / elapsed


def link_speed(a: str, b: str) -> float | None:
    """MB/s between two machines (None: the same one, no network)."""
    if a == b:
        return None
    me = this_host()
    if me in (a, b):
        return LINK_MBPS.get(b if a == me else a, DEFAULT_LINK_MBPS)
    return min(LINK_MBPS.get(a, DEFAULT_LINK_MBPS), LINK_MBPS.get(b, DEFAULT_LINK_MBPS))


def ask(host: str) -> Device | None:
    """What that machine says it has (play/remote.py status there; blocking). None: it didn't answer."""
    try:
        r = subprocess.run([*SSH, host, remote_command("status")], stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=STATUS_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in r.stdout.splitlines():
        device = _status_of(host, line)
        if device is not None:
            return device
    return None


def _status_of(host: str, line: str) -> Device | None:
    """The status in one of play/remote.py's lines, if it is that machine's (never another's, under its name)."""
    try:
        device = _device(json.loads(line)["status"])
    except (ValueError, KeyError, TypeError):
        return None
    return device if device.host == host else None


def refresh_online() -> bool:
    """Ask every other machine at once what it has (blocking: as long as the slowest, STATUS_TIMEOUT_S at
    most); measure the link to one answering for the first time. Whether one came or went, or what one has
    changed."""
    me = this_host()
    others_ = [h for h in hosts() if h != me]
    with ThreadPoolExecutor(max_workers=max(1, len(others_))) as pool:
        answers = dict(zip(others_, pool.map(ask, others_)))
    now = {h: d for h, d in answers.items() if d is not None}
    for host in set(now) - set(LINK_MBPS):
        speed = measure_link(host)
        if speed is not None:
            LINK_MBPS[host] = speed
            log.info(f"{host} sends at {speed:.0f} MB/s")
    changed = set(now) != ONLINE or any(host not in _live or not _same(_live[host], d) for host, d in now.items())
    _live.clear()
    _live.update(now)
    ONLINE.clear()
    ONLINE.update(now)
    return changed


# The library's games, to tell which game each of the other machines' entries is (set_games())
_games: list = []
_matched: tuple[tuple, dict, dict, dict] = ((), {}, {}, {})  # (The statuses read, matched_names(), places(), entries_in()'s)


def set_games(games: list):
    global _games, _matched
    _games, _matched = list(games), ((), {}, {}, {})


def games_by_title() -> dict:
    """The library's games by normalized title (set_games())."""
    return {g.normalized_title: g for g in _games}


def _match() -> tuple[dict[str, set[str]], dict[str, set[str]], dict[tuple[str, str], dict[str, list[str]]]]:
    """The other machines' entries (ROM files, MAME romsets, folders) by the game they are, matched the
    way this machine's scan does (play.scan.Matcher: by platform folder and name), as they last said:
    (a game's normalized title -> its entries' names, -> its places; (host, drive's name or "": its Home) ->
    its entries that are games -> their normalized titles)."""
    global _matched
    found = others()
    key = tuple((d.host, d.updated) for d in found)
    if key == _matched[0] and _matched[1]:
        return _matched[1:]
    matcher = scan.Matcher(_games)
    names: dict[str, set[str]] = {}
    where: dict[str, set[str]] = {}
    held: dict[tuple[str, str], dict[str, list[str]]] = {}
    for device in found:
        entries = [(k, f"home:{device.host}", "") for k in device.games]
        entries += [(k, drive.storage if drive.mounted else None, drive.name) for drive in device.drives for k in drive.games]
        for entry, place, drive_name_ in entries:
            platform, _, name = entry.partition("/")
            stem = os.path.splitext(name)[0]  # A ROM file, a romset ("sf2.zip"), else a folder
            titles = matcher.match_many(platform, name) or (stem != name and matcher.match_many(platform, stem))
            if titles:
                held.setdefault((device.host, drive_name_), {})[entry] = titles
            for title in titles or ():
                names.setdefault(title, set()).add(name)
                if place is not None:
                    where.setdefault(title, set()).add(place)
    _matched = (key, names, where, held)
    return names, where, held


def matched_names() -> dict[str, set[str]]:
    """A game's normalized title -> the names of its entries on the other machines (_match())."""
    return _match()[0]


def places() -> dict[str, set[str]]:
    """Where games are on the other machines (_match()): a game's normalized title -> its places there:
    "home:<host>" (a Home), or a plugged-in drive's storage label (the sidebar's ovals, ui/theme.py)."""
    return _match()[1]


def _part_of(name: str, beside: set[str]) -> str | None:
    """The entry of the same folder this one belongs with (play.storage.companions()): an update file its
    game's, a romset's disc images the romset's; None: a game of its own."""
    game = scan.update_of(name)
    if game is not None:
        return next((n for n in sorted(beside) if n != name and os.path.splitext(n)[0] == game), None)
    return f"{name}.zip" if f"{name}.zip" in beside else None


def entries_in(loc: "RemoteLocation") -> list[tuple[list[str], Path, int]]:
    """The library's games another machine's Home or drive has, on every platform, as it last said: their
    normalized titles (several: a bundle), their path there, their size (with what goes with them)."""
    if loc.device is None:
        return []
    games = loc.drive.games if loc.drive is not None else loc.device.games
    titles = _match()[2].get((loc.device.host, loc.drive.name if loc.drive is not None else ""), {})
    folders: dict[str, set[str]] = {}
    for entry in games:
        platform, _, name = entry.partition("/")
        folders.setdefault(platform, set()).add(name)
    sizes: dict[str, int] = {}
    for entry, size in games.items():
        platform, _, name = entry.partition("/")
        whole = f"{platform}/{_part_of(name, folders[platform]) or name}"
        sizes[whole] = sizes.get(whole, 0) + size
    found = []
    for entry, size in sizes.items():
        platform, _, name = entry.partition("/")
        folder = loc.drive.folder(platform) if loc.drive is not None else loc.device.library(platform)
        if entry in titles and folder is not None:
            found.append((titles[entry], folder / name, size))
    return found


@dataclass(frozen=True)
class RemoteLocation(storage.Location):
    """Another machine's Home or drive, as a row of the storage panel (play.storage.Location's fields:
    its platform folder there for path, its host's name for host)."""
    device: Device | None = None
    drive: Drive | None = None  # None: its Home
    platform: str = ""

    @property
    def available(self) -> bool:
        return (self.device is not None and self.device.usable and self.device.host in ONLINE
                and (self.drive is None or self.drive.mounted))

    def space(self) -> "storage.Space | None":
        """Its disk's, as it last said."""
        if self.drive is not None:
            return storage.Space(self.drive.total, self.drive.free) if self.drive.mounted and self.drive.total else None
        return storage.Space(self.device.total, self.device.free) if self.device and self.device.total else None

    def size(self, name: str) -> int | None:
        """The size of its copy of a game (None: it has none), as it last said."""
        if self.device is None:
            return None  # A place not heard from (locations())
        games = self.drive.games if self.drive is not None else self.device.games
        return games.get(f"{self.platform}/{name}")


def _remote_locations(device: Device, platform: str) -> list[tuple[RemoteLocation, bool]]:
    """Another machine's Home and drives for a platform's games, each with whether it is plugged in."""
    title = storage.host_title(device.host)
    home = device.library(platform)
    result = [(RemoteLocation(title, "remote", home, home, True, device.host, device, None, platform), True)]
    for drive in device.drives:
        folder = drive.folder(platform)
        root = Path(drive.root) if drive.root else scan.MNT / drive.name
        loc = RemoteLocation(drive.name, drive.storage, folder or root, root, folder is not None or not drive.mounted,
                             device.host, device, drive, platform)
        result.append((loc, drive.mounted))
    return result


def drive_name(loc: storage.Location) -> str | None:
    """The drive a location is (its mount point's name; None: a machine's Home, or Proton Drive)."""
    if isinstance(loc, RemoteLocation):
        return loc.drive.name if loc.drive is not None else None
    return storage._location_name(loc.root) if loc.root.is_relative_to(scan.MNT) else None


def locations(platform: str, here: list[storage.Location]) -> list[storage.Location]:
    """Every machine's places for a platform's games, the same order on each machine: every machine's
    Home by machine name (this one's from here: play.storage.locations()), then the drives in
    play.scan.STORAGES order, each once whichever machine it is in: where it is plugged in (the USB
    HDD), or if plugged in nowhere, here if this machine has a mount point for it, else in the first
    machine that has one.

    Every machine's Home and every drive (play.scan.STORAGES) has its row whether it is heard from or not: a
    machine not answering (or not yet: the first answers take a while), a drive no machine has a mount point
    for, is a row greyed out in its place (no device: never available), so the rows never move nor change size."""
    me = this_host()
    rows: dict[str, list[tuple[storage.Location, bool]]] = {
        me: [(loc, not loc.root.is_relative_to(scan.MNT) or storage._mounted(loc.root)) for loc in here]}
    for device in others():
        rows[device.host] = _remote_locations(device, platform)
    for host in hosts():
        if host not in rows:
            home = REMOTE_HOME / LIBRARY_IN_HOME / platform
            rows[host] = [(RemoteLocation(storage.host_title(host), "remote", home, home, True, host, None, None,
                                          platform), True)]
    drive_of = drive_name

    machines = sorted(rows)
    plugged: dict[str, set[str]] = {}
    has_point: dict[str, list[str]] = {}
    for host in machines:
        for loc, mounted in rows[host]:
            name = drive_of(loc)
            if name is not None:
                has_point.setdefault(name, []).append(host)
                if mounted:
                    plugged.setdefault(name, set()).add(host)

    def shown(host: str, loc: storage.Location, mounted: bool) -> bool:
        name = drive_of(loc)
        if name is None or mounted:
            return True
        if name in plugged:
            return False  # Plugged in on another machine: shown there
        holders = has_point[name]
        return host == (me if me in holders else holders[0])

    homes = [loc for host in machines for loc, _ in rows[host] if drive_of(loc) is None]
    order = list(scan.STORAGES)
    drives = [loc for host in machines for loc, mounted in rows[host]
              if drive_of(loc) is not None and shown(host, loc, mounted)]
    for label, roots in scan.STORAGES.items():
        for root in roots:
            if root.parent == scan.MNT and root.name not in has_point:
                drives.append(RemoteLocation(root.name, label, root, root, False, "", None, Drive(root.name, label),
                                             platform))
    drives.sort(key=lambda loc: order.index(loc.storage) if loc.storage in order else len(order))  # (Stable)
    return homes + drives


_measuring = threading.Lock()


def _same(a: Device, b: Device) -> bool:
    """The same but for when it was said (spaces by the GiB)."""
    def key(d: Device):
        return (d.layout, d.games, d.total // GIB, d.free // GIB,
                [(x.name, x.storage, x.mounted, x.total // GIB, x.free // GIB, x.root, x.folders, x.makes, x.games)
                 for x in d.drives])
    return key(a) == key(b)


def _known_sizes() -> dict[str, int]:
    try:
        return {str(k): int(v) for k, v in json.loads(SIZES_FILE.read_text()).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _keep_sizes(sizes: dict[str, int]):
    try:
        SIZES_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=SIZES_FILE.parent, prefix=f".{SIZES_FILE.name}.", suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(dict(sorted(sizes.items())), f, indent=1, ensure_ascii=False)
        os.replace(tmp, SIZES_FILE)
    except OSError as e:
        log.warning(f"Couldn't keep this machine's game sizes: {e}")


def sizes_here(root: Path, games: list[Path], again: set[Path] = frozenset()) -> dict[Path, int]:
    """The sizes of games of this machine under root: those known, a new one's measured and kept (_size();
    blocking, off the UI thread), and those of again; the ones gone from root are forgotten."""
    with _measuring:
        known = _known_sizes()
        measured: dict[str, int] = {}
        for path in games:
            _size(str(path), {} if path in again else known, measured)
        sizes = {k: v for k, v in known.items() if not k.startswith(f"{root}/") or os.path.lexists(k)} | measured
        if sizes != known:
            _keep_sizes(sizes)
        return {path: measured[str(path)] for path in games}


def status() -> Device | None:
    """What this machine has now (its sizes known from SIZES_FILE, a new game's measured: blocking, off the
    UI thread). None: its home can't be read."""
    with _measuring:
        layout = LAYOUT if paths.HOME_IS_PROTON_DRIVE else 1
        try:
            usage = shutil.disk_usage(paths.HOME)
        except OSError:
            return None
        known = _known_sizes()
        measured: dict[str, int] = {}
        games = _home_games(known, measured) if layout >= LAYOUT else {}
        drives = _drives(known, measured)
        # A game gone from what was looked at is forgotten; an unplugged drive's are kept for when it comes back
        looked_at = ([str(paths.CLOUD_CONTENT)] if layout >= LAYOUT else []) + [d.root for d in drives if d.mounted]
        sizes = {k: v for k, v in known.items() if not any(k.startswith(f"{r}/") for r in looked_at)} | measured
        if sizes != known:
            _keep_sizes(sizes)
        return Device(this_host(), layout, datetime.now().isoformat(timespec="seconds"), usage.total, usage.free,
                      games, drives)


# --- The others ---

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
            device = _status_of(host, line)
            if device is not None:
                _live[host] = device

    code = storage._run([*SSH, host, remote_command(*args)], on_line, cancel)
    if cancel.is_set():
        raise Cancelled()
    if result["login"]:
        raise NotLoggedIn(result["error"] or "Not logged in")
    if code != 0 or result["error"]:
        raise JobError(f"On {storage.host_title(host)}: {result['error'] or f'it stopped (exit code {code})'}")
    return result["done"] or ""


def login_command(host: str, account: str) -> list[str]:
    """A terminal here running steamcmd's login there (password and Steam Guard, once)."""
    inner = storage.login_inner(account)
    return ["konsole", "--separate", "-e", "ssh", "-t", host, inner]


def login(host: str, account: str, on_progress: Progress, cancel: threading.Event):
    """Open the terminal (asking the password: its saved login there is forgotten first) and wait until it's
    closed."""
    remote(host, ["forget-login", account], on_progress, cancel)
    storage.wait_for_terminal(login_command(host, account), f"Log in to {account} on {storage.host_title(host)} in the terminal...",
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


def copy_to(src: Path, loc: RemoteLocation, on_progress: Progress, cancel: threading.Event) -> Path:
    """Copy a game (folder or file) of this machine to another machine's place (its Home or a drive):
    written under a hidden name, which it gets once complete (play/remote.py finish). Returns its path
    there."""
    host, device = loc.host, loc.device
    if not device.usable:
        raise JobError(f"{loc.name} is on the layout before: not yet")
    if not loc.holds:
        raise JobError(f"{loc.name} can't hold these games")
    dest = loc.path / src.name
    if loc.size(src.name) is not None:
        raise JobError(f"Already on {loc.name}")
    size = storage.folder_size(src)
    space = loc.space()
    if space is not None and size > space.free:
        raise JobError(f"Not enough space on {loc.name}: needs {format_size(size)}, {format_size(space.free)} free")
    container = storage.partial_path(dest)  # The game goes in it, then out of it under its name once complete
    on_progress(None, f"Copying to {loc.name}...")
    remote(host, ["prepare", str(container)], on_progress, cancel)
    _rsync(str(src), f"{host}:{container}/", size, on_progress, cancel)  # (rsync protects a remote path's spaces itself)
    remote(host, ["finish", str(container / src.name), str(dest)], on_progress, cancel)
    return dest


def copy_from(src_loc: RemoteLocation, name: str, dest_loc: "storage.Location",
              on_progress: Progress, cancel: threading.Event) -> Path:
    """Copy a game of another machine's place into a location here (hidden name until complete)."""
    return fetch(src_loc.host, src_loc.path / name, src_loc.size(name) or 0, dest_loc, on_progress, cancel)


def fetch(host: str, src: Path, size: int, dest_loc: "storage.Location", on_progress: Progress,
          cancel: threading.Event) -> Path:
    """Copy a game (src, its path on that machine; size: its bytes) of another machine into a location here
    (hidden name until complete). Returns its path here."""
    name = src.name
    dest = dest_loc.path / name
    if dest.exists():
        raise JobError(f"Already there: {dest}")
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
