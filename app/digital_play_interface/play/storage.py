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

import logging
import os
import pty
import re
import select
import shlex
import shutil
import signal
import subprocess
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import paths
from play import hooks, scan

log = logging.getLogger("play.storage")


Progress = Callable[[float | None, str], None]


class JobError(Exception):
    pass


class Cancelled(JobError):
    def __init__(self):
        super().__init__("Cancelled")


# --- Locations ---

@dataclass(frozen=True)
class Location:
    name: str      # Shown in the UI: drive name, "Home" or "Dropbox"
    storage: str   # play.scan.STORAGES label (colour)
    path: Path     # The platform folder (may not exist yet: created on first use)
    root: Path     # play.scan root it belongs to
    holds: bool = True  # Can hold the platform's games (else listed for its space only; path = root)

    @property
    def available(self) -> bool:
        """Plugged in (drive mounted / folder there)."""
        if not self.holds:
            return self.root.is_dir()
        return self.path.is_dir() or (self.path != self.root and self.root.is_dir()
                                      and (_has_marker(self.root) or self.root.name == "content"))

    @property
    def usable(self) -> bool:
        """A game can be put here (plugged in, holds the platform)."""
        return self.holds and self.available


def _has_marker(root: Path) -> bool:
    try:
        return any(n.startswith(scan._CONTENT_MARKER) for n in os.listdir(root))
    except OSError:
        return False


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
    if any(e.name == scan._CONTENT_MARKER for e in entries) or root.name == "content":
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
    if "Dropbox" in root.parts:
        return "Dropbox"
    return "Home"


def locations(platform: str = scan.WINDOWS) -> list[Location]:
    """Every scan root, in play.scan.STORAGES order (as the sidebar's squares), as a place for a platform's games:
    its folder of that platform, or (holds False) the root itself, listed for its
    disk space only, when it can't hold that platform (e.g. a Windows-only drive
    for an emulated game). Unplugged drives included (greyed out)."""
    result = []
    for root in scan.ROOTS:
        folder = _platform_folder(root, platform)
        holds = folder is not None
        if folder is None and root.is_relative_to(scan.MNT) and not root.is_dir():
            holds = True  # Unplugged drive: can't tell
        result.append(Location(_location_name(root), scan.storage_of(root) or "", folder or root, root, holds))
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


_dropbox_space: Space | None = None  # The account's space, from the last fetch


_api_token: tuple[str, float] | None = None  # (access token, time.monotonic() it expires)


def dropbox_api(endpoint: str, body=None) -> dict:
    """One Dropbox web API call ("users/get_space_usage", "files/list_folder"...): slow, off
    the UI thread. Credentials: paths.DROPBOX_TOKEN_FILE (dev/dropbox_auth.py makes it); the
    access token from its refresh token is kept until it expires. Raises OSError (network,
    refused) or ValueError/KeyError (no or bad credentials)."""
    dropbox_api_token()
    req = urllib.request.Request(f"https://api.dropboxapi.com/2/{endpoint}", json.dumps(body).encode(), method="POST",
                                 headers={"Authorization": f"Bearer {_api_token[0]}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


def dropbox_api_token():
    """A current access token in _api_token (from the refresh token in the credentials)."""
    global _api_token
    if _api_token is None or time.monotonic() > _api_token[1]:
        raw = paths.DROPBOX_TOKEN_FILE.read_text().strip()
        try:
            creds = json.loads(raw)
        except json.JSONDecodeError:
            creds = None
        if isinstance(creds, dict):
            data = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": creds["refresh_token"],
                                           "client_id": creds["app_key"], "client_secret": creds["app_secret"]}).encode()
            with urllib.request.urlopen("https://api.dropboxapi.com/oauth2/token", data, timeout=15) as r:
                answer = json.load(r)
            _api_token = (answer["access_token"], time.monotonic() + answer.get("expires_in", 14400) - 60)
        else:
            _api_token = (raw, float("inf"))  # A plain access token


def dropbox_download(cloud_path: str, dest: Path, on_bytes: Callable[[int], None], cancel: threading.Event):
    """Download one Dropbox file (web API, files.content.read) into dest, appending to what
    dest already holds (an interrupted download resumes). on_bytes(n): n more bytes written.
    Raises OSError (network, refused), Cancelled."""
    dropbox_api_token()
    have = dest.stat().st_size if dest.exists() else 0
    headers = {"Authorization": f"Bearer {_api_token[0]}",
               "Dropbox-API-Arg": json.dumps({"path": cloud_path}, ensure_ascii=True)}
    if have:
        headers["Range"] = f"bytes={have}-"
    req = urllib.request.Request("https://content.dropboxapi.com/2/files/download", method="POST", headers=headers)
    try:
        r = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        if e.code == 416:  # Nothing left to get: it's all there
            return
        raise
    with r, open(dest, "ab" if have and r.status == 206 else "wb") as f:
        while chunk := r.read(1 << 20):
            if cancel.is_set():
                raise Cancelled()
            f.write(chunk)
            on_bytes(len(chunk))


def fetch_dropbox_space() -> Space | None:
    """The Dropbox account's space (allocated, free), asked of the web API: slow, call it
    off the UI thread. None if there are no credentials or the network fails (the last
    known value stays)."""
    global _dropbox_space
    try:
        info = dropbox_api("users/get_space_usage")
        allocation = info["allocation"]
        total = allocation.get("allocated") or (allocation.get("team") or {}).get("allocated") or 0
        _dropbox_space = Space(total, max(total - info["used"], 0))
    except (OSError, ValueError, KeyError) as e:
        log.warning(f"Dropbox space unavailable: {e}")
    return _dropbox_space


def space(loc: Location) -> Space | None:
    """Disk space of a location's drive (None if unplugged); Dropbox's own: its account's
    space as last fetched (None until then; see fetch_dropbox_space)."""
    if not loc.available:
        return None
    if loc.storage == "dropbox":
        return _dropbox_space
    try:
        usage = shutil.disk_usage(loc.path if loc.path.is_dir() else loc.root)
    except OSError:
        return None
    return Space(usage.total, usage.free)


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
         env: dict | None = None) -> int:
    """Run cmd, feeding each output line (\\n or \\r separated) to on_line.
    use_pty: through a pseudo-terminal (steamcmd only prints progress unbuffered to one)."""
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
    buf = b""
    try:
        while True:
            if cancel.is_set():
                _kill(proc)
                raise Cancelled()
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
        if buf.strip():
            on_line(_ANSI.sub("", buf.decode("utf-8", "replace")).strip())
        return proc.wait()
    finally:
        if proc.poll() is None:
            _kill(proc)
        if use_pty:
            os.close(master)
        elif proc.stdout:
            proc.stdout.close()


def _kill(proc: subprocess.Popen):
    try:
        os.killpg(proc.pid, signal.SIGTERM)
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
    """Sizes of games not here yet (in Dropbox, on Steam), kept in a JSON file across
    restarts (asking takes from a second to a minute): key -> (size, time.time() asked).
    Thread-safe; get() reads the file once."""

    def __init__(self, file: Path, ttl_s: float = 7 * 24 * 3600):
        self.file, self.ttl_s = file, ttl_s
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
        """The last size known (even an old one)."""
        known = self._load().get(key)
        return known[0] if known else None

    def fresh(self, key: str) -> bool:
        """Known, and asked less than ttl_s ago."""
        known = self._load().get(key)
        return known is not None and time.time() - known[1] < self.ttl_s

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


STEAM_SIZES = SizeCache(paths.CACHE_DIR / "steam_sizes.json")
STEAMCMD_LOCK = threading.Lock()  # One steamcmd at a time (install, login, size): they share its home
_VDF_TOKEN = re.compile(r'"((?:[^"\\]|\\.)*)"|([{}])')


def _parse_vdf(text: str) -> dict:
    """Valve's KeyValues text ("key" "value" / "key" { ... }) -> nested dicts."""
    root: dict = {}
    stack, key = [root], None
    for m in _VDF_TOKEN.finditer(text):
        string, brace = m.groups()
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


def steam_app_size(info: str, app_id: int) -> int | None:
    """A game's download size from steamcmd's `app_info_print` output: its Windows depots'
    current (public) manifests, without other languages, low-violence versions or DLC
    (None: no such depot listed)."""
    m = re.search(rf'^"{app_id}"\s*$', info, re.MULTILINE)
    if m is None:
        return None
    app = _parse_vdf(info[m.start():]).get(str(app_id), {})
    depots = app.get("depots", {}) if isinstance(app, dict) else {}
    total, found = 0, False
    for depot_id, depot in depots.items():
        if not depot_id.isdigit() or not isinstance(depot, dict) or depot.get("dlcappid"):
            continue
        config = depot.get("config", {}) if isinstance(depot.get("config"), dict) else {}
        if config.get("oslist") and "windows" not in config["oslist"].split(","):
            continue
        if config.get("language", "english") not in ("", "english") or config.get("lowviolence") == "1":
            continue
        public = depot.get("manifests", {}).get("public") if isinstance(depot.get("manifests"), dict) else None
        size = public.get("size") if isinstance(public, dict) else depot.get("maxsize") if public else None
        if size and str(size).isdigit():
            total += int(size)
            found = True
    return total if found else None


def fetch_steam_size(app_id: int) -> int | None:
    """A Steam game's size, asked of Steam through steamcmd (anonymous: no account; a few
    seconds, up to a minute when steamcmd updates itself): off the UI thread. Kept in
    STEAM_SIZES. None: couldn't."""
    exe = steamcmd()
    if not exe:
        return None
    try:
        with STEAMCMD_LOCK:
            result = subprocess.run([exe, "+login", "anonymous", "+app_info_update", "1", "+app_info_print",
                                     str(app_id), "+quit"], env=steamcmd_env(), stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, errors="replace", timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        log.warning(f"steamcmd app info for {app_id}: {e}")
        return None
    size = steam_app_size(result.stdout, app_id)
    if size is None:
        log.warning(f"No Windows depot size for Steam app {app_id}")
    else:
        STEAM_SIZES.set(str(app_id), size)
    return size


class NotLoggedIn(JobError):
    """steamcmd has no cached credentials for the account: log in (steam_login) first."""


def login_command(account: str) -> list[str]:
    """A terminal running an interactive steamcmd login (password + Steam Guard, once):
    afterwards steamcmd logs in with cached credentials. Its own process (--separate),
    so it can be waited for; it closes by itself unless steamcmd failed."""
    home = shlex.quote(str(paths.STEAMCMD_HOME))
    inner = (f"mkdir -p {home} && HOME={home} steamcmd +login {shlex.quote(account)} +quit"
             " || { echo; read -r -p 'Press Enter to close'; }")
    return ["konsole", "--separate", "-e", "bash", "-c", inner]


def steam_login(account: str, on_progress: Progress, cancel: threading.Event):
    """Open the login terminal and wait until it's closed (cancel: close it)."""
    on_progress(None, f"Log in to {account} in the terminal...")
    with STEAMCMD_LOCK:
        try:
            proc = subprocess.Popen(login_command(account), start_new_session=True, stdin=subprocess.DEVNULL,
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


_STEAM_PROGRESS = re.compile(r"Update state \(0x[0-9a-fA-F]+\) ([^,]+), progress: ([\d.]+) \((\d+) / (\d+)\)")
_STEAM_FAIL = re.compile(r"^(ERROR!.*|FAILED.*|.*Invalid Password.*|Login Failure.*)$")


def steam_install(app_id: int, dest: Path, account: str, on_progress: Progress, cancel: threading.Event):
    """Download a Steam game (Windows build) into dest with steamcmd."""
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
        elif "Cached credentials not found" in line or "password:" in line.lower():
            state["login"] = True
        elif line.startswith("Success!"):
            state["success"] = True
        elif _STEAM_FAIL.match(line) and not state["error"]:
            state["error"] = line
        elif line.startswith(("Logging in", "Waiting for", "Update state", "Checking for")):
            on_progress(None, line)

    cmd = [
        exe, "+@sSteamCmdForcePlatformType", "windows", "+force_install_dir", str(target),
        "+login", account, "+app_update", str(app_id), "validate", "+quit",
    ]
    try:
        on_progress(None, f"Logging in as {account}...")
        with STEAMCMD_LOCK:
            _run(cmd, on_line, cancel, use_pty=True, env=steamcmd_env())
        if state["login"]:
            raise NotLoggedIn(f"Steam account {account} isn't logged in")
        if not state["success"]:
            raise JobError(state["error"] or "steamcmd stopped without installing the game")
        if target != dest:
            os.rename(target, dest)
        on_progress(None, "Finishing...")
        hooks.run("after_install", str(app_id), str(dest))
    except JobError as e:
        if target != dest:
            if state["downloaded"] and not isinstance(e, (Cancelled, NotLoggedIn)):
                # Failed half-way (network...): Download again picks up from here
                raise JobError(f"{e} (what was downloaded is kept: Download again to resume)")
            shutil.rmtree(target, ignore_errors=True)
        raise


# --- Copy / move / delete ---

_RSYNC_PROGRESS = re.compile(r"^([\d,]+)\s+(\d+)%\s+(\S+/s)")


def _check_space(src: Path, dest_parent: Path, on_progress: Progress) -> int:
    on_progress(None, "Measuring...")
    size = folder_size(src)
    free = shutil.disk_usage(dest_parent).free
    if size > free:
        raise JobError(f"Not enough space: needs {format_size(size)}, {format_size(free)} free")
    return size


def copy(src: Path, dest_loc: Location, on_progress: Progress, cancel: threading.Event) -> Path:
    """Copy a game folder (or ROM file) into another location; returns the copy."""
    dest = dest_loc.path / src.name
    if dest.exists():
        raise JobError(f"Already there: {dest}")
    dest_loc.path.mkdir(parents=True, exist_ok=True)
    size = _check_space(src, dest_loc.path, on_progress)
    partial = partial_path(dest)

    def on_line(line: str):
        m = _RSYNC_PROGRESS.match(line)
        if m:
            done = int(m.group(1).replace(",", ""))
            on_progress(done / size if size else None, f"Copying: {format_size(done)} / {format_size(size)} ({m.group(3)})")

    try:
        if partial.exists() and partial.is_dir() != src.is_dir():
            _remove(partial)  # (Left by something else of that name)
        # --delete: a partial copy left by a crash is completed, exactly
        pair = [f"{src}/", f"{partial}/"] if src.is_dir() else [str(src), str(partial)]
        code = _run(["rsync", "-a", "--delete", "--no-inc-recursive", "--info=progress2", *pair], on_line, cancel)
        if code != 0:
            raise JobError(f"rsync failed (exit code {code})")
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
    """Copy, verify, then delete the original (a plain rename on the same drive)."""
    dest = dest_loc.path / src.name
    if dest.exists():
        raise JobError(f"Already there: {dest}")
    dest_loc.path.mkdir(parents=True, exist_ok=True)
    if os.stat(src).st_dev == os.stat(dest_loc.path).st_dev:
        on_progress(None, "Moving...")
        os.rename(src, dest)
        return dest
    dest = copy(src, dest_loc, on_progress, cancel)
    delete(src, on_progress)
    return dest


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

