"""Where games live: install (steamcmd, Windows games), copy, move and delete them, free space.

Locations are the platform folders (e.g. "19851120 Windows", "19941203 PlayStation")
of play.scan.ROOTS, one per drive / content folder. A game is a folder (or a ROM
file) named after it inside one of them, which is what play.scan looks for.

All long operations run as subprocesses (steamcmd, rsync) and take:
  on_progress(fraction 0..1 or None, text)   called from the worker thread
  cancel: threading.Event                     set to stop (the subprocess is killed)
and raise JobError on failure. A copy or install is written under a hidden name
(".<game>.partial", which play.scan doesn't list) and only gets the game's name
once it's complete: whatever interrupts it, a half-written game never shows up
as installed. A cancelled/failed copy removes what it wrote; so does a cancelled
install, while one that failed half-way is kept and resumed by the next Install.
A move only deletes the original once the copy is verified (same size and file
count).
"""

import fcntl
import logging
import os
import pty
import re
import select
import shlex
import shutil
import signal
import socket
import subprocess
import json
import threading
import time
import zlib
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable

import paths
from play import hooks, scan
from save import proton_drive

log = logging.getLogger("play.storage")


Progress = Callable[[float | None, str], None]


class JobError(Exception):
    pass


class Cancelled(JobError):
    def __init__(self):
        super().__init__("Cancelled")


class Control(threading.Event):
    """A job's cancel (set: cancelled), which can also pause it (the interface's, while a game runs): what it runs
    in _run() is stopped (SIGSTOP) until resume() (SIGCONT), or, restart=True (steamcmd: Steam drops a connection
    left silent long), ended and started again then; qBittorrent's torrents are stopped meanwhile
    (play.qbittorrent). A plain threading.Event works wherever a Control does: it never pauses."""

    def __init__(self):
        super().__init__()
        self._pause = threading.Condition()
        self._paused = False
        self._procs: set[subprocess.Popen] = set()

    @property
    def paused(self) -> bool:
        return self._paused

    def pause(self):
        with self._pause:
            if not self._paused:
                self._paused = True
                for proc in self._procs:
                    _signal_group(proc, signal.SIGSTOP)

    def resume(self):
        with self._pause:
            if self._paused:
                self._paused = False
                for proc in self._procs:
                    _signal_group(proc, signal.SIGCONT)
                self._pause.notify_all()

    def set(self):
        super().set()
        with self._pause:
            self._pause.notify_all()  # (A paused job wakes up to be cancelled)

    def wait_resumed(self) -> bool:
        """Back once not paused (True) or cancelled (False)."""
        with self._pause:
            self._pause.wait_for(lambda: not self._paused or self.is_set())
        return not self.is_set()

    def track(self, proc: subprocess.Popen):
        """A process of the job (its own process group): stopped with it, at once if it is paused now."""
        with self._pause:
            self._procs.add(proc)
            if self._paused:
                _signal_group(proc, signal.SIGSTOP)

    def untrack(self, proc: subprocess.Popen):
        with self._pause:
            self._procs.discard(proc)


def paused(cancel: threading.Event) -> bool:
    return isinstance(cancel, Control) and cancel.paused


def wait_resumed(cancel: threading.Event):
    """Back once the job isn't paused; Cancelled if it is cancelled meanwhile."""
    if isinstance(cancel, Control) and not cancel.wait_resumed():
        raise Cancelled()


def _signal_group(proc: subprocess.Popen, sig: int):
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        pass


# --- Locations ---

def this_host() -> str:
    return socket.gethostname()


def host_title(host: str) -> str:
    """A machine's name as shown ("Desktop")."""
    return host.capitalize()


@dataclass(frozen=True)
class Location:
    name: str      # Shown in the UI: its machine's name (its Home: "Desktop"), a drive's ("NVMe_SSD_1000GB"), or "Proton Drive"
    storage: str   # play.scan.STORAGES label (colour)
    path: Path     # The platform folder (may not exist yet: created on first use)
    root: Path     # play.scan root it belongs to
    holds: bool = True  # Can hold the platform's games (else listed for its space only; path = root)
    host: str = ""  # The machine it is on ("": none, Proton Drive of the layout before)

    @property
    def available(self) -> bool:
        """Plugged in (drive mounted / folder there)."""
        if not _mounted(self.root):
            return False
        if not self.holds:
            return self.root.is_dir()
        return self.path.is_dir() or (self.path != self.root and self.root.is_dir()
                                      and (_has_marker(self.root) or _makes_platform_folders(self.root)))

    @property
    def usable(self) -> bool:
        """A game can be put here (plugged in, holds the platform)."""
        return self.holds and self.available


def _mounted(root: Path) -> bool:
    """A ~/mnt drive is plugged in (its mount point, there even when it isn't, is a mount);
    other roots always are."""
    return not root.is_relative_to(scan.MNT) or os.path.ismount(scan.MNT / _location_name(root))


def _has_marker(root: Path) -> bool:
    try:
        return any(n.startswith(scan._CONTENT_MARKER) for n in os.listdir(root))
    except OSError:
        return False


def _makes_platform_folders(root: Path) -> bool:
    """A folder of platform folders by its name (Proton Drive's content/, the home and HDD
    game folders): a missing platform folder can be made in it."""
    return root.name in ("content", scan._CONTENT_MARKER, "play#digital#content")


def can_make_platform_folders(root: Path) -> bool:
    """A root that holds platform folders, any of which can be made in it (not a platform folder itself)."""
    if scan._platform_of(root.name):
        return False
    entries = scan._list(root)
    if any(e.name.startswith(scan._CONTENT_MARKER + "#") for e in entries):
        return False
    return any(e.name == scan._CONTENT_MARKER for e in entries) or _makes_platform_folders(root)


def _platform_folder(root: Path, platform: str = scan.WINDOWS) -> Path | None:
    """The folder of a platform ("19851120 Windows") in a scan root (None: the root
    can't hold that platform's games)."""
    own = scan._platform_of(root.name)
    if own:
        return root if own == platform else None
    entries = scan._list(root)
    for e in entries:  # Drive root that is itself a platform folder (marker file)
        if e.name.startswith(scan._CONTENT_MARKER + "#"):
            return root if scan._platform_of(e.name) == platform else None
    for e in entries:  # Folder of platform folders
        if scan._platform_of(e.name) == platform and e.is_dir():
            return Path(e.path)
    if any(e.name == scan._CONTENT_MARKER for e in entries) or _makes_platform_folders(root):
        return root / platform  # Holds platform folders: this one can be made
    return None


def _windows_folder(root: Path) -> Path | None:
    return _platform_folder(root, scan.WINDOWS)


def platforms() -> list[str]:
    """Every platform folder name ("19941203 PlayStation") found in the roots."""
    found = set()
    for root in scan.ROOTS:
        own = scan._platform_of(root.name)
        if own:
            found.add(own)
            continue
        for e in scan._list(root):
            name = e.name[len(scan._CONTENT_MARKER) + 1:] if e.name.startswith(scan._CONTENT_MARKER + "#") else e.name
            platform = scan._platform_of(name)
            if platform and (e.is_dir() or e.name != name):
                found.add(platform)
    return sorted(found)


def game_platform(system: str, copies: list[tuple[str, str]], known: list[str] | None = None) -> str | None:
    """The platform folder a game goes in: where its copies are, else the first
    (oldest) existing one its games.tsv System plays (None: no such folder).
    known: platforms() if already listed."""
    if copies:
        return copies[0][0]
    if system == "Windows":
        return scan.WINDOWS
    names = scan.SYSTEM_PLATFORMS.get(system, set())
    return next((p for p in (platforms() if known is None else known) if p.split(" ", 1)[-1] in names), None)


def _location_name(root: Path) -> str:
    if root.is_relative_to(scan.MNT):
        return root.relative_to(scan.MNT).parts[0]
    if root == paths.CLOUD_CONTENT and not paths.HOME_IS_PROTON_DRIVE:
        return "Proton Drive"
    return "Home"  # This disk: the library in the home (today's layout), or its own games folder (before)


def _shown_name(root: Path) -> str:
    """A location's name in the UI: this machine's name for its Home ("Legion"), a drive's own ("USB_HDD_2000GB")."""
    name = _location_name(root)
    return host_title(this_host()) if name == "Home" else name


def _host_of(root: Path) -> str:
    return "" if _location_name(root) == "Proton Drive" else this_host()


def locations(platform: str = scan.WINDOWS) -> list[Location]:
    """Every scan root, in play.scan.STORAGES order (as the sidebar's squares), as a place for a platform's games:
    its folder of that platform, or (holds False) the root itself, listed for its
    disk space only, when it can't hold that platform (e.g. a Windows-only drive
    for an emulated game). Unplugged drives included (greyed out), but only this host's:
    x86-64_setup makes a mount point in ~/mnt for each drive of the host (config/host/<host>/<host>.toml),
    so another machine's (the desktop's internal ones on legion) has none and isn't listed."""
    result = []
    for root in scan.ROOTS:
        if root.is_relative_to(scan.MNT) and not (scan.MNT / _location_name(root)).is_dir():
            continue  # Another host's drive
        if not root.is_relative_to(scan.MNT) and root != paths.CLOUD_CONTENT and not root.is_dir():
            continue  # The home's games folder of the layout before, on a machine with today's
        if not _mounted(root):  # Unplugged drive: can't tell what it holds
            result.append(Location(_shown_name(root), scan.storage_of(root) or "", root, root, True, _host_of(root)))
            continue
        folder = _platform_folder(root, platform)
        holds = folder is not None
        result.append(Location(_shown_name(root), scan.storage_of(root) or "", folder or root, root, holds,
                               _host_of(root)))
    order = list(scan.STORAGES)  # The sidebar's squares' order
    result.sort(key=lambda loc: order.index(loc.storage) if loc.storage in order else len(order))
    return result


def location_of(path: str | Path) -> Location | None:
    path = Path(path)
    for loc in locations(scan._platform_of(path.parent.name) or scan.WINDOWS):
        if loc.holds and path.parent == loc.path:
            return loc
    return None


@dataclass(frozen=True)
class Space:
    total: int
    free: int

    @property
    def used(self) -> int:
        return self.total - self.free


_proton_space: Space | None = None  # The account's space, from the last fetch


def fetch_proton_space() -> Space | None:
    """The Proton account's space, from its client: call it off the UI thread. None if it
    doesn't answer (the last known value stays)."""
    global _proton_space
    try:
        known = proton_drive.space()
        if known:
            used, total = known
            _proton_space = Space(total, max(total - used, 0))
    except proton_drive.ProtonDriveError as e:
        log.warning(f"Proton Drive space unavailable: {e}")
    return _proton_space


def space(loc: Location) -> Space | None:
    """Disk space of a location's drive (None if unplugged); Proton Drive's own: its account's
    space as last fetched (None until then; see fetch_proton_space)."""
    if not loc.available:
        return None
    if loc.storage == "proton" and not paths.HOME_IS_PROTON_DRIVE:
        return _proton_space  # (Today's layout: the library is on this disk, its space is the home's)
    try:
        usage = shutil.disk_usage(loc.path if loc.path.is_dir() else loc.root)
    except OSError:
        return None
    return Space(usage.total, usage.free)


# What a hard drive keeps free (scan.HARD_DRIVES): below it, its free space is small gaps only and what is written
# comes out in small pieces (the 8 TB one, Dec 2026: below 250-400 GB free, 1-20 MB pieces instead of 170-575 MB)
KEEP_FREE = 0.05


def left_too_little(space: Space, size: int | None) -> int | None:
    """What a drive would have left once size more is written to it, if that's under KEEP_FREE of it; else None."""
    left = space.free - (size or 0)
    return max(0, left) if left < KEEP_FREE * space.total else None


def format_size(n: int | float | None) -> str:
    if n is None:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if abs(n) < 1000:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.2f} TB"


def tree_stats(path: str | Path) -> tuple[int, int]:
    """(total bytes, file count) of a folder or file (symlinks counted, not followed).

    os.scandir, not os.walk + os.lstat: several times less Python work per file.
    This runs in a worker thread while the UI thread wants the interpreter too,
    on folders of up to hundreds of thousands of files.
    """
    if not os.path.isdir(path) or os.path.islink(path):
        try:
            return os.lstat(path).st_size, 1
        except OSError:
            return 0, 0
    total = count = 0
    folders = [path]
    while folders:
        try:
            with os.scandir(folders.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            folders.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                            count += 1
                    except OSError:
                        pass
        except OSError:
            pass
    return total, count


def folder_size(path: str | Path) -> int:
    return tree_stats(path)[0]


def partial_path(dest: Path) -> Path:
    """Where a game is written until it's complete (hidden from play.scan)."""
    return dest.parent / f".{dest.name}.partial"


def _remove(path: Path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


# --- Subprocess plumbing ---

_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _run(cmd: list[str], on_line: Callable[[str], None], cancel: threading.Event, use_pty: bool = False,
         env: dict | None = None, restart: bool = False) -> int:
    """Run cmd, feeding each output line (\\n or \\r separated) to on_line.
    use_pty: through a pseudo-terminal (steamcmd only prints progress unbuffered to one).
    cancel a Control that pauses: the process is stopped meanwhile; restart: ended, then started again once resumed."""
    while True:
        if use_pty:
            master, slave = pty.openpty()
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=slave, stderr=slave,
                                    start_new_session=True, close_fds=True, env=env)
            os.close(slave)
            fd = master
        else:
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, start_new_session=True, env=env)
            fd = proc.stdout.fileno()
        if isinstance(cancel, Control) and not restart:
            cancel.track(proc)
        buf = b""
        interrupted = False  # Ended to be started again (restart)
        try:
            while True:
                if cancel.is_set():
                    _kill(proc)
                    raise Cancelled()
                if restart and paused(cancel):
                    interrupted = True
                    break
                ready, _, _ = select.select([fd], [], [], 0.2)
                if not ready:
                    continue
                try:
                    chunk = os.read(fd, 65536)
                except OSError:  # pty closed (EIO) once the process is gone
                    chunk = b""
                if not chunk:
                    break
                buf += chunk
                *lines, buf = re.split(rb"[\r\n]", buf)
                for line in lines:
                    text = _ANSI.sub("", line.decode("utf-8", "replace")).strip()
                    if text:
                        on_line(text)
            if not interrupted:
                if buf.strip():
                    on_line(_ANSI.sub("", buf.decode("utf-8", "replace")).strip())
                return proc.wait()
        finally:
            if isinstance(cancel, Control):
                cancel.untrack(proc)
            if proc.poll() is None:
                _kill(proc)
            if use_pty:
                os.close(master)
            elif proc.stdout:
                proc.stdout.close()
        log.info(f"Paused: {cmd[0]} ended, started again once resumed")
        wait_resumed(cancel)


def _kill(proc: subprocess.Popen):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        os.killpg(proc.pid, signal.SIGCONT)  # (A paused one gets its TERM now)
        proc.wait(5)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
    except ProcessLookupError:
        pass


# --- Steam (steamcmd) ---

def steamcmd() -> str | None:
    return shutil.which("steamcmd")


def steamcmd_env() -> dict:
    """steamcmd's environment: its home in paths.STEAMCMD_HOME (kept across reboots, so
    one login per account lasts; its wrapper makes its files there on first use)."""
    paths.STEAMCMD_HOME.mkdir(parents=True, exist_ok=True)
    return {**os.environ, "HOME": str(paths.STEAMCMD_HOME)}


class SizeCache:
    """Sizes of games not here yet (in Proton Drive, on Steam), found once by play.size_sweep
    and kept for good in a JSON file: key -> (size, time.time() found). Thread-safe; get()
    reads the file once."""

    def __init__(self, file: Path):
        self.file = file
        self._sizes: dict[str, tuple[int, float]] | None = None
        self._lock = threading.Lock()

    def _load(self) -> dict[str, tuple[int, float]]:
        with self._lock:
            if self._sizes is None:
                try:
                    self._sizes = {k: (int(v[0]), float(v[1])) for k, v in json.loads(self.file.read_text()).items()}
                except (OSError, ValueError, TypeError, IndexError, AttributeError):
                    self._sizes = {}
            return self._sizes

    def get(self, key: str) -> int | None:
        """Its size (None: not found yet)."""
        known = self._load().get(key)
        return known[0] if known else None

    def known(self, key: str) -> bool:
        return key in self._load()

    def age(self, key: str) -> float | None:
        """Seconds since it was found (None: never)."""
        known = self._load().get(key)
        return time.time() - known[1] if known else None

    def set(self, key: str, size: int):
        sizes = self._load()
        with self._lock:
            sizes[key] = (size, time.time())
            data = {k: list(v) for k, v in sizes.items()}
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.file.with_suffix(f".{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False))
            tmp.replace(self.file)
        except OSError as e:
            log.warning(f"Can't keep sizes in {self.file}: {e}")


STEAM_SIZES = SizeCache(paths.STEAM_SIZES)
STEAM_BUILDS = SizeCache(paths.STEAM_BUILDS)  # (A build id and when it was asked, as a size is kept)


class _SteamcmdLock:
    """One steamcmd at a time (install, login, size, update): they share its home. Across processes too (a lock
    file in its home): the interface, a job another machine runs here (play/remote.py) and the steam-updates
    service (play/steam_catchup.py). Waits while another one runs."""

    def __init__(self):
        self._thread = threading.Lock()
        self._file = None

    def __enter__(self):
        self._thread.acquire()
        try:
            paths.STEAMCMD_HOME.mkdir(parents=True, exist_ok=True)
            self._file = open(paths.STEAMCMD_HOME / ".digital-play-interface.lock", "a")
            fcntl.flock(self._file, fcntl.LOCK_EX)
        except OSError as e:  # (Not lockable: this process's steamcmds still go one at a time)
            log.warning(f"steamcmd's lock file: {e}")
            if self._file is not None:
                self._file.close()
                self._file = None
        return self

    def __exit__(self, *_):
        if self._file is not None:
            self._file.close()  # (Releases the flock)
            self._file = None
        self._thread.release()


STEAMCMD_LOCK = _SteamcmdLock()
# A string: with escapes, on one line; else up to the line's next quote (steamcmd prints a Windows folder
# unescaped: "workingdir" "x64\", whose \" would otherwise swallow all that follows); a brace
_VDF_TOKEN = re.compile(r'"((?:[^"\\\n]|\\[^\n])*)"|"([^"\n]*)"|([{}])')


def _parse_vdf(text: str) -> dict:
    """Valve's KeyValues text ("key" "value" / "key" { ... }) -> nested dicts."""
    root: dict = {}
    stack, key = [root], None
    for m in _VDF_TOKEN.finditer(text):
        escaped, plain, brace = m.groups()
        string = escaped if escaped is not None else plain
        if brace == "{":
            child: dict = {}
            stack[-1][key] = child
            stack.append(child)
            key = None
        elif brace == "}":
            if len(stack) > 1:
                stack.pop()
            key = None
        elif key is None:
            key = string
        else:
            stack[-1][key] = string
            key = None
    return root


def steam_app_size(info: str, app_id: int, owned: set[int] | None = None) -> int | None:
    """A game's size once installed from steamcmd's `app_info_print` output: its Windows depots'
    current (public) manifests, without other languages, low-violence versions, DLC or Steam China's
    (another realm). owned: the depots the account has (fetch_owned_depots()): a depot it hasn't, about as big
    as one it has (COPY_SIZE), is the game's copy for another package (Once Human's, Where Winds Meet's): left
    out. Not any other it hasn't: a license can be older than the game's depots (Dota 2's lists its old ones,
    the game still gets the new ones). None: no such depot listed."""
    m = re.search(rf'^"{app_id}"\s*$', info, re.MULTILINE)
    if m is None:
        return None
    app = _parse_vdf(info[m.start():]).get(str(app_id), {})
    depots = app.get("depots", {}) if isinstance(app, dict) else {}
    sizes = {}
    for depot_id, depot in depots.items():
        if not depot_id.isdigit() or not isinstance(depot, dict) or depot.get("dlcappid"):
            continue
        config = depot.get("config", {}) if isinstance(depot.get("config"), dict) else {}
        if config.get("oslist") and "windows" not in config["oslist"].split(","):
            continue
        if config.get("language", "english") not in ("", "english") or config.get("lowviolence") == "1":
            continue
        if config.get("realm", "steamglobal") != "steamglobal":
            continue
        public = depot.get("manifests", {}).get("public") if isinstance(depot.get("manifests"), dict) else None
        size = public.get("size") if isinstance(public, dict) else depot.get("maxsize") if public else None
        if size and str(size).isdigit():
            sizes[int(depot_id)] = int(size)
    if owned:
        mine = [size for d, size in sizes.items() if d in owned]
        sizes = {d: size for d, size in sizes.items()
                 if d in owned or not any(abs(size - m) <= COPY_SIZE * m for m in mine)}
    return sum(sizes.values()) if sizes else None


COPY_SIZE = 0.1  # A copy of an owned depot (steam_app_size()): within this share of its size


_LICENSE = re.compile(r"^License packageID (\d+):", re.MULTILINE)
_LICENSE_DEPOTS = re.compile(r"^ - Depots\s*:(.*)$", re.MULTILINE)


def license_depots(text: str) -> tuple[set[int], list[int]] | None:
    """steamcmd's `licenses_print` output -> (the depots its packages list, the packages whose list it cuts
    short: "..."). None: no license listed (not logged in)."""
    starts = [m for m in _LICENSE.finditer(text)]
    if not starts:
        return None
    depots, cut = set(), []
    for m, end in zip(starts, [*(n.start() for n in starts[1:]), len(text)]):
        listed = _LICENSE_DEPOTS.search(text, m.end(), end)
        if listed is None:
            continue
        line = listed.group(1).split("(")[0]
        depots.update(int(d) for d in re.findall(r"\d+", line))
        if "..." in line:
            cut.append(int(m.group(1)))
    return depots, cut


def package_depots(text: str, package_ids: list[int]) -> set[int]:
    """The depots of these packages, from steamcmd's `package_info_print` output (its whole lists)."""
    depots = set()
    for package_id in package_ids:
        m = re.search(rf'^"{package_id}"\s*$', text, re.MULTILINE)
        package = _parse_vdf(text[m.start():]).get(str(package_id), {}) if m else {}
        listed = package.get("depotids", {}) if isinstance(package, dict) else {}
        depots.update(int(d) for d in listed.values() if isinstance(d, str) and d.isdigit())
    return depots


def fetch_owned_depots(account: str) -> set[int] | None:
    """The depots the account has (its `licenses_print`; the packages that cuts short asked whole: one more
    steamcmd). None: unknown (no login kept for it)."""
    listed = license_depots(_steamcmd(account, ["+licenses_print"]) or "")
    if listed is None:
        return None
    depots, cut = listed
    if cut:
        info = _steamcmd(account, [arg for package_id in cut for arg in ("+package_info_print", str(package_id))])
        if info is None:
            return None
        depots |= package_depots(info, cut)
    return depots


def steam_app_build(info: str, app_id: int) -> int | None:
    """A game's current version on Steam (its public branch's build id) from `app_info_print` output."""
    m = re.search(rf'^"{app_id}"\s*$', info, re.MULTILINE)
    if m is None:
        return None
    app = _parse_vdf(info[m.start():]).get(str(app_id), {})
    try:
        build = app["depots"]["branches"]["public"]["buildid"]
    except (KeyError, TypeError):
        return None
    return int(build) if str(build).isdigit() else None


def _app_info(app_ids: list[int], account: str | None) -> str | None:
    """steamcmd's `app_info_print` of these games, through one steamcmd (a few seconds, more for many games or
    when steamcmd updates itself): _steamcmd()."""
    if not app_ids:
        return None
    printing = [arg for app_id in app_ids for arg in ("+app_info_print", str(app_id))]
    return _steamcmd(account, ["+app_info_update", "1", *printing])


def _steamcmd(account: str | None, commands: list[str]) -> str | None:
    """What steamcmd prints running these commands: off the UI thread. Anonymous (no account), or as an account
    steamcmd keeps a login of (Steam hides some games' depots from anonymous): never asking for its password, so
    one without a login kept just answers nothing. None: no steamcmd, or it failed."""
    exe = steamcmd()
    if not exe:
        return None
    login = ["+@NoPromptForPassword", "1", "+login", account] if account else ["+login", "anonymous"]
    try:
        with STEAMCMD_LOCK:
            result = subprocess.run([exe, *login, *commands, "+quit"],
                                    env=steamcmd_env(), stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    errors="replace", timeout=300 + 10 * len(commands))
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning(f"steamcmd {' '.join(commands[:2])}...: {e}")
        return None
    return result.stdout


def fetch_steam_builds(app_ids: list[int], account: str | None = None) -> dict[int, int]:
    """Steam games' current versions (public build ids), as the account, then anonymously for those it didn't
    answer. Kept in STEAM_BUILDS (with when). Those it couldn't find are left out."""
    builds = {}
    for who in ([account, None] if account else [None]):
        missing = [i for i in app_ids if i not in builds]
        info = _app_info(missing, who) if missing else None
        from play import steam_launch
        steam_launch.remember(info, missing)  # (How Steam starts them: the same answer)
        for app_id in missing if info else []:
            build = steam_app_build(info, app_id)
            if build is not None:
                STEAM_BUILDS.set(str(app_id), build)
                builds[app_id] = build
    return builds


def installed_build(folder: Path, app_id: int) -> int | None:
    """The version of a game steamcmd installed in folder (its steamapps/appmanifest_<id>.acf; None: none)."""
    try:
        state = _parse_vdf((folder / "steamapps" / f"appmanifest_{app_id}.acf").read_text(errors="replace"))
    except OSError:
        return None
    build = state.get("AppState", {}).get("buildid") if isinstance(state.get("AppState"), dict) else None
    return int(build) if build and str(build).isdigit() else None


def fetch_steam_sizes(app_ids: list[int], account: str | None = None, owned: set[int] | None = None) -> dict[int, int]:
    """Steam games' sizes (_app_info()); owned: the depots the account has (fetch_owned_depots()), the only
    ones counted. Kept in STEAM_SIZES. Those it couldn't find are left out."""
    info = _app_info(app_ids, account)
    if info is None:
        return {}
    from play import steam_launch
    steam_launch.remember(info, app_ids)  # (How Steam starts them: the same answer)
    sizes = {}
    for app_id in app_ids:
        size = steam_app_size(info, app_id, owned)
        if size is None:
            log.warning(f"No Windows depot size for Steam app {app_id}")
        else:
            STEAM_SIZES.set(str(app_id), size)
            sizes[app_id] = size
    return sizes


def fetch_steam_size(app_id: int) -> int | None:
    """One Steam game's size (fetch_steam_sizes). None: couldn't."""
    return fetch_steam_sizes([app_id]).get(app_id)


class NotLoggedIn(JobError):
    """steamcmd has no cached credentials for the account: log in (steam_login) first."""


def login_inner(account: str) -> str:
    """The shell command of an interactive steamcmd login (password + Steam Guard, once): afterwards
    steamcmd logs in with cached credentials. It waits for Enter if steamcmd failed. The same on every
    machine (play.devices runs it on another one, over ssh -t)."""
    home = shlex.quote(str(paths.STEAMCMD_HOME))
    return (f"mkdir -p {home} && HOME={home} steamcmd +login {shlex.quote(account)} +quit"
            " || { echo; read -r -p 'Press Enter to close'; }")


def login_command(account: str) -> list[str]:
    """A terminal running the login (login_inner). Its own process (--separate), so it can be
    waited for; it closes by itself unless steamcmd failed."""
    return ["konsole", "--separate", "-e", "bash", "-c", login_inner(account)]


def wait_for_terminal(command: list[str], text: str, on_progress: Progress, cancel: threading.Event):
    """Open a terminal (command) and wait until it's closed (cancel: close it)."""
    wait_resumed(cancel)  # (Not over a game)
    on_progress(None, text)
    try:
        proc = subprocess.Popen(command, start_new_session=True, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        raise JobError(f"Couldn't open a terminal: {e}")
    while True:
        try:
            proc.wait(0.2)
            return
        except subprocess.TimeoutExpired:
            if cancel.is_set():
                _kill(proc)
                raise Cancelled()


def forget_login(account: str):
    """Drop steamcmd's saved login of an account (its config.vdf ConnectCache entry, named after the
    account's CRC32): one Steam refused ("Access Denied": revoked, as when the account logged in again on
    another machine) would be offered again by the login terminal, which then never asks the password."""
    config = paths.STEAMCMD_HOME / ".steam/config/config.vdf"
    key = f'"{zlib.crc32(account.encode()):x}1"'
    try:
        lines = config.read_text().splitlines(keepends=True)
    except OSError:
        return
    kept = [line for line in lines if not line.strip().startswith(key)]
    if len(kept) != len(lines):
        tmp = config.with_name(f".{config.name}.tmp")
        tmp.write_text("".join(kept))
        os.replace(tmp, config)
        log.info(f"Forgot steamcmd's saved login of {account}")


def steam_login(account: str, on_progress: Progress, cancel: threading.Event):
    """Open the login terminal (asking the password: a saved login is forgotten first) and wait until it's
    closed (cancel: close it)."""
    with STEAMCMD_LOCK:
        forget_login(account)
        wait_for_terminal(login_command(account), f"Log in to {account} in the terminal...", on_progress, cancel)


_STEAM_PROGRESS = re.compile(r"Update state \(0x[0-9a-fA-F]+\) ([^,]+), progress: ([\d.]+) \((\d+) / (\d+)\)")
# Its saved login refused ("Logging in user 'x' [U:1:...] to Steam Public...ERROR (Access Denied)": revoked, as
# when the account logged in again on another machine, or expired): it needs logging in again
_STEAM_LOGIN_REFUSED = re.compile(r"^Logging in user .*(ERROR|FAILED) \((Access Denied|Expired|Invalid Password)")
_STEAM_FAIL = re.compile(r"^(ERROR!.*|FAILED.*|.*Invalid Password.*|Login Failure.*)$")


def steam_install(app_id: int, dest: Path, account: str, on_progress: Progress, cancel: threading.Event,
                  update: bool = False, prompt: bool = True):
    """Download a Steam game (Windows build) into dest with steamcmd. update: one already there brought to Steam's
    current version (only what changed downloads; not validated: reading all of it again on a hard drive takes long),
    and no after_install hook. prompt False: steamcmd never asks for the password (nobody to answer it: a service),
    no login kept is NotLoggedIn at once."""
    exe = steamcmd()
    if not exe:
        raise JobError("steamcmd is not installed")
    # Into the hidden partial folder (an earlier, interrupted download is resumed),
    # unless the game's folder is already there (then it's updated in place)
    target = dest if dest.exists() else partial_path(dest)
    target.mkdir(parents=True, exist_ok=True)
    state = {"error": None, "success": False, "login": False, "downloaded": False}

    def on_line(line: str):
        log.debug(f"steamcmd: {line}")
        m = _STEAM_PROGRESS.search(line)
        if m:
            what, pct, done, total = m.group(1), float(m.group(2)), int(m.group(3)), int(m.group(4))
            text = f"{what.capitalize()}: {format_size(done)} / {format_size(total)}" if total else what.capitalize()
            on_progress(pct / 100, text)
            state["downloaded"] = state["downloaded"] or done > 0
        elif "Cached credentials not found" in line or "password:" in line.lower() or _STEAM_LOGIN_REFUSED.search(line):
            state["login"] = True
        elif line.startswith("Success!"):
            state["success"] = True
        elif _STEAM_FAIL.match(line) and not state["error"]:
            state["error"] = line
        elif line.startswith(("Logging in", "Waiting for", "Update state", "Checking for")):
            on_progress(None, line)

    cmd = [
        exe, "+@sSteamCmdForcePlatformType", "windows", "+force_install_dir", str(target),
        *([] if prompt else ["+@NoPromptForPassword", "1"]),
        "+login", account, "+app_update", str(app_id), *([] if update else ["validate"]), "+quit",
    ]
    try:
        on_progress(None, f"Logging in as {account}...")
        with STEAMCMD_LOCK:
            _run(cmd, on_line, cancel, use_pty=True, env=steamcmd_env(), restart=True)
        if state["login"]:
            raise NotLoggedIn(f"Steam account {account} isn't logged in")
        if not state["success"]:
            raise JobError(state["error"] or "steamcmd stopped without installing the game")
        if target != dest:
            os.rename(target, dest)
        on_progress(None, "Finishing...")
        if not update:
            hooks.run("after_install", str(app_id), str(dest))
    except JobError as e:
        if target != dest:
            if state["downloaded"] and not isinstance(e, (Cancelled, NotLoggedIn)):
                # Failed half-way (network...): Download again picks up from here
                raise JobError(f"{e} (what was downloaded is kept: Download again to resume)")
            shutil.rmtree(target, ignore_errors=True)
        raise


# --- Copy / move / delete ---

# --info=progress2's line: bytes so far ("30,000,000", rsync 3.5: "30,000,000B"), percent, speed
_RSYNC_PROGRESS = re.compile(r"^([\d,]+)B?\s+(\d+)%\s+(\S+/s)")


def rsync(args: list[str], size: int, on_progress: Progress, cancel: threading.Event):
    """Run rsync with args (--info=progress2 among them), its progress shown against size. Failed: JobError
    with what rsync said (its messages logged, the last but its "rsync error:" summary in the error)."""
    said: list[str] = []

    def on_line(line: str):
        m = _RSYNC_PROGRESS.match(line)
        if m:
            done = int(m.group(1).replace(",", ""))
            on_progress(done / size if size else None, f"Copying: {format_size(done)} / {format_size(size)} ({m.group(3)})")
        elif not re.match(r"^[\d,]+B?\s+\d+%", line):  # (A progress line cut short isn't a message)
            said.append(line)
            del said[:-20]

    code = _run(["rsync", *args], on_line, cancel)
    if cancel.is_set():
        raise Cancelled()
    if code != 0:
        for line in said:
            log.warning(f"rsync: {line}")
        why = [line for line in said if not line.startswith("rsync error:")] or said  # (Not its summary, if more)
        raise JobError(f"rsync failed (exit code {code}{': ' + why[-1] if why else ''})")


def _check_space(src: Path, dest_parent: Path, on_progress: Progress) -> int:
    on_progress(None, "Measuring...")
    size = folder_size(src)
    free = shutil.disk_usage(dest_parent).free
    if size > free:
        raise JobError(f"Not enough space: needs {format_size(size)}, {format_size(free)} free")
    return size


def companions(game: Path) -> list[Path]:
    """What belongs with a game beside it in its platform folder, there now: its extras folder
    (zZzZz/<game>, see scan.EXTRAS), the update files of a one-file game ("Pikmin 4.update.nsp"
    beside "Pikmin 4.nsp") and a MAME romset's disc images ("cvs2/" beside "cvs2.zip").
    Copied, moved and deleted along with the game."""
    found = []
    if not game.is_dir():
        for e in scan._list(game.parent):
            if scan.update_of(e.name) == game.stem and not e.is_dir():
                found.append(Path(e.path))
            elif e.is_dir() and e.name == scan.disc_folder_of(game.name):
                found.append(Path(e.path))
    extras = game.parent / scan.EXTRAS / scan.title_of(game)
    if extras.exists():
        found.append(extras)
    return sorted(found)


def _companion_location(companion: Path, game: Path, dest_loc: Location) -> Location:
    """Where a companion goes when its game goes to dest_loc: the same place beside it."""
    return replace(dest_loc, path=dest_loc.path / companion.parent.relative_to(game.parent))


def copy(src: Path, dest_loc: Location, on_progress: Progress, cancel: threading.Event) -> Path:
    """Copy a game folder (or ROM file), and its companions, into another location; returns the copy."""
    dest = _copy_one(src, dest_loc, on_progress, cancel)
    for c in companions(src):
        _copy_one(c, _companion_location(c, src, dest_loc), on_progress, cancel)
    return dest


def _copy_one(src: Path, dest_loc: Location, on_progress: Progress, cancel: threading.Event) -> Path:
    """Copy one folder or file into a location; returns the copy."""
    dest = dest_loc.path / src.name
    if dest.exists():
        raise JobError(f"Already there: {dest}")
    dest_loc.path.mkdir(parents=True, exist_ok=True)
    size = _check_space(src, dest_loc.path, on_progress)
    partial = partial_path(dest)

    try:
        if partial.exists() and partial.is_dir() != src.is_dir():
            _remove(partial)  # (Left by something else of that name)
        # --delete: a partial copy left by a crash is completed, exactly
        pair = [f"{src}/", f"{partial}/"] if src.is_dir() else [str(src), str(partial)]
        rsync(["-a", "--delete", "--no-inc-recursive", "--info=progress2", *pair], size, on_progress, cancel)
        on_progress(None, "Verifying...")
        if tree_stats(src) != tree_stats(partial):
            raise JobError("The copy differs from the original (size or file count)")
        os.rename(partial, dest)
    except JobError:
        on_progress(None, "Removing the partial copy...")
        _remove(partial)
        raise
    except OSError as e:
        _remove(partial)
        raise JobError(f"Copy failed: {e}")
    return dest


def move(src: Path, dest_loc: Location, on_progress: Progress, cancel: threading.Event) -> Path:
    """Move a game and its companions: each copied, verified, then its original deleted (a plain
    rename on the same drive)."""
    moving = companions(src)
    dest = _move_one(src, dest_loc, on_progress, cancel)
    for c in moving:
        _move_one(c, _companion_location(c, src, dest_loc), on_progress, cancel)
    return dest


def _move_one(src: Path, dest_loc: Location, on_progress: Progress, cancel: threading.Event) -> Path:
    dest = dest_loc.path / src.name
    if dest.exists():
        raise JobError(f"Already there: {dest}")
    dest_loc.path.mkdir(parents=True, exist_ok=True)
    if os.stat(src).st_dev == os.stat(dest_loc.path).st_dev:
        on_progress(None, "Moving...")
        os.rename(src, dest)
        return dest
    dest = _copy_one(src, dest_loc, on_progress, cancel)
    delete(src, on_progress)
    return dest


def delete_game(path: Path, on_progress: Progress):
    """Delete a game and its companions."""
    gone = companions(path)
    delete(path, on_progress)
    for c in gone:
        delete(c, on_progress)


def delete(path: Path, on_progress: Progress):
    on_progress(None, f"Deleting {path.name}...")
    try:
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError as e:
        raise JobError(f"Delete failed: {e}")


# --- Launch configs that point into a moved/deleted folder ---

def relocate_configs(old: Path, new: Path | None) -> int:
    """Rewrite launch.json executable paths under old to under new (None: leave them).
    Returns how many configs changed."""
    from play import config
    if new is None:
        return 0
    config._load()
    changed = 0
    for title, cfg in list(config._configs.items()):
        if cfg.executable_path and Path(cfg.executable_path).is_relative_to(old):
            cfg.executable_path = str(new / Path(cfg.executable_path).relative_to(old))
            changed += 1
    if changed:
        config._save()
    return changed

