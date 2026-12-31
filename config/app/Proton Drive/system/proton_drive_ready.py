#!/usr/bin/python
"""Proton Drive is ready: signed in, set up on this machine, its folder there.

Run by x86-64-setup-proton-drive-ready.service, which the client's service
upholds, at every login; the services that use the folder start after it. It
never gives up (a first sign-in can take any time). Nothing runs it on a
schedule: --apply runs it again by hand. Nor does it ask on a timer: it waits
for the daemon's status stream to say what it waits for, and for inotify to tell
of the daemon's control socket and the folder appearing.

Proton Drive is a plain folder (the package has no FUSE helper), synced both
ways. What this machine has of it is said by inclusion, and nothing else is
downloaded: each run makes the client keep (pin) what is included and nothing
else (apply()). The drive itself isn't kept, so what another machine makes
outside what is kept here stays online-only, by the client's own rule, as it
comes; what this machine makes stays here. Nothing is hidden or removed by a
run: Choose files and Digital Play Interface hide what they leave out.

- CHOSEN: this machine's selection, a Proton Drive path a line, kept here with
  everything in it; a folder's path ending in "/" is the folder alone, here and
  empty (Choose files: the folder ticked, all it holds unticked). Made from the configuration the first time (INCLUDE_LIST,
  config's proton_drive_include: what a new machine starts with), never again:
  from then on it is Choose files' and Digital Play Interface's, which add and
  remove what they choose in it.
- /etc/x86-64-setup/proton-drive-listed (proton_drive_listed): catalogues, where
  "*" is any name at that level ("consume/play/digital/content/*": each platform
  folder of the game library). A catalogue is shown with its entries listed
  (Digital Play Interface reads them from the client's index), but an entry is
  kept only if a line includes it.

A folder above an included path is shown, and what else it holds is hidden.

None of the rest may be downloaded, not even by the first sync, which the client
starts on its own as soon as it is signed in. So a fresh client starts paused
(x86-64-setup-proton-drive-first-run); this, once signed in, applies the
selection, then resumes. To show a hidden folder without downloading what it
holds besides what is included, its other entries are ignored (an ignored item is
never downloaded) until they are hidden in turn.

Every run also sets the ignore list, the client's default: a repository's
files sync, its .git doesn't. Each machine keeps its own .git, and commits go
between machines through the repository's remote (git fetch, then git reset
origin/main, which leaves the files as they are). A .git synced too changed
under git on every machine at once: each git command on one of them rewrote
.git/index and its siblings everywhere, and made conflict copies.
"""

import ctypes
import errno
import http.client
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from fnmatch import fnmatchcase
from pathlib import Path

HOME = Path.home()
FOLDER = HOME  # Its folder: the home, of which only PROTONDRIVE_SYNC_ONLY's folders sync (the service's environment)
STATE = HOME / "app/Proton Drive/data"  # The client's own (its config.ts)
INDEX = STATE / "sync-state.sqlite"
INCLUDE_LIST = Path("/etc/x86-64-setup/proton-drive-include")
# Folders kept out of the hourly snapshots of /persist, each a btrfs subvolume of its own (unsnapshot.py)
UNSNAPSHOTTED_LIST = Path("/etc/x86-64-setup/proton-drive-unsnapshotted")
LISTED_LIST = Path("/etc/x86-64-setup/proton-drive-listed")
# Included at every run, whatever the selection says (proton_drive_always): what this machine's role needs
ALWAYS_LIST = Path("/etc/x86-64-setup/proton-drive-always")
# Games every machine once kept (a Proton Drive path a line, in Proton Drive itself): each machine's own
# selection says what it keeps now, so this list is merged into it once (EVERYWHERE_MERGED), then never read
EVERYWHERE = "consume/play/digital/kept-everywhere.txt"
# Gone from Proton Drive: a selection's line naming one, or a path in it, is dropped
RETIRED = ("consume#play#digital#content",)
# This machine's selection: Choose files' (its CHOSEN_LIST) and Digital Play Interface's (its
# paths.PROTON_DRIVE_CHOSEN), in Proton Drive's app folder (persisted, not synced)
CHOSEN = HOME / "app/Proton Drive/selection"
# Where Digital Play Interface kept its games for a day: merged into CHOSEN once
OLD_KEPT_GAMES = HOME / "app/Digital Play Interface/proton-drive-kept"
# Folders moved in Proton Drive (old path -> new): a selection naming the old path, or
# a path in it, names the new one instead (the move keeps what each machine hid)
MOVED = {
    "consume/watch/Jellyfin": "consume/app/Jellyfin",
    "consume/qBittorrent": "consume/app/qBittorrent",
    "consume/Nicotine+": "consume/app/Nicotine+",
    "consume/play/digital/Ludusavi": "consume/play/digital/app/Ludusavi",
    "consume/play/digital/RetroArch": "consume/play/digital/app/RetroArch",
    "consume/watch/One Pace Metadata": "consume/watch/metadata/One Piece",
}
EVERYWHERE_MERGED = STATE / "x86-64-setup-everywhere-merged"  # EVERYWHERE is in this machine's selection
APPLIED = STATE / "x86-64-setup-included"  # The selection was applied once: the first sync may start
# Under the exclusions before: a match hidden once (SEEN, OLD_MARKER), the client set up
SEEN = STATE / "x86-64-setup-excluded.v2"
OLD_MARKER = STATE / "x86-64-setup-excluded"
SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "protondrive/control.sock"
# The client's default: .git stays on each machine (see above), node_modules is rebuilt,
# backups (*~) stay here, and the machines' backups are only in Proton Drive: sent
# one way by config/setup/backup/backup_upload.py, never synced either way (a path in the
# drive: the client matches a pattern with a / against the whole path).
BACKUP_FOLDER = "produce/x86-64_setup/backup"
# Nextcloud's folder: in ~/produce with the rest of the work, synced by Nextcloud, never by Proton Drive
NEXTCLOUD_FOLDER = "produce/artificial_sapience_research"
IGNORED = [".git", ".git/**", "node_modules", "node_modules/**", "*~", BACKUP_FOLDER, f"{BACKUP_FOLDER}/**",
           NEXTCLOUD_FOLDER, f"{NEXTCLOUD_FOLDER}/**"]
# The daemon's TCP API (its DEFAULT_DAEMON_PORT): what reads, the status stream among it
DAEMON = ("127.0.0.1", int(os.environ.get("PROTON_DRIVE_DAEMON_PORT") or 49152))
SETTLE_S = 0.2  # Once its socket is made, for the daemon to listen on it
GIT_CHECKOUTS_SERVICE = "x86-64-setup-git-checkouts.service"


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: Path):
        super().__init__("localhost", timeout=60)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self._path))


IN_MOVED_TO, IN_CREATE, IN_DELETE_SELF, IN_MOVE_SELF = 0x80, 0x100, 0x400, 0x800


def _nearest_folder(path: Path) -> Path:
    while not path.is_dir() and path != path.parent:
        path = path.parent
    return path


class Watch:
    """inotify on the folder a path is to appear in, or the nearest one above it that is there: wait() returns
    once something was made or moved there (the path, or a folder on the way to it), or the folder went. Armed
    from the start, so what comes between a look and wait() wakes it all the same."""

    def __init__(self, path: Path):
        self._folder = Path(path).parent
        self._libc = ctypes.CDLL(None, use_errno=True)
        self._fd = self._libc.inotify_init1(os.O_CLOEXEC)
        if self._fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1")
        self._wd = -1
        self._arm()

    def _arm(self) -> None:
        """On the nearest folder there, again until none below it came meanwhile."""
        while True:
            folder = _nearest_folder(self._folder)
            wd = self._libc.inotify_add_watch(self._fd, os.fsencode(folder),
                                              IN_CREATE | IN_MOVED_TO | IN_DELETE_SELF | IN_MOVE_SELF)
            if wd < 0:
                if ctypes.get_errno() == errno.ENOENT:  # Gone meanwhile
                    continue
                raise OSError(ctypes.get_errno(), f"inotify_add_watch {folder}")
            if 0 <= self._wd != wd:
                self._libc.inotify_rm_watch(self._fd, self._wd)
            self._wd = wd
            if _nearest_folder(self._folder) == folder:
                return

    def wait(self) -> None:
        os.read(self._fd, 1 << 16)
        self._arm()

    def close(self) -> None:
        os.close(self._fd)

    def __enter__(self) -> "Watch":
        return self

    def __exit__(self, *_) -> None:
        self.close()


def wait_for_folder(folder: Path) -> None:
    if folder.is_dir():
        return
    with Watch(folder) as watch:
        while not folder.is_dir():
            watch.wait()


class StreamRefused(Exception):
    """The daemon's TCP port took the connection but gave no status stream (it went meanwhile, or answered an
    error): waited on as a daemon not up, so once it is made anew."""


DOWN = (FileNotFoundError, ConnectionRefusedError, StreamRefused)


def when_up(attempt):
    """attempt()'s answer once the daemon is up. It makes its control socket once it is (after its TCP port),
    also anew after a restart, where the one of before stays until then: tried again each time something is made
    in the socket's folder. Just started, the daemon can answer its status before the socket is there (or
    listening): waited for, as a sign-in is."""
    try:
        return attempt()
    except DOWN:
        pass
    said = False
    with Watch(SOCKET) as watch:
        while True:
            try:
                return attempt()
            except DOWN as error:
                if not said:
                    log(f"Waiting for Proton Drive to start ({error or type(error).__name__})")
                    said = True
                watch.wait()
                time.sleep(SETTLE_S)


def control(method: str, route: str, body: dict | None = None) -> dict:
    """One request on the daemon's control socket (the only way to its settings)."""
    return when_up(lambda: _control_once(method, route, body))


def _control_once(method: str, route: str, body: dict | None) -> dict:
    connection = _UnixConnection(SOCKET)
    try:
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json"} if payload else {}
        connection.request(method, route, payload, headers)
        response = connection.getresponse()
        answer = json.loads(response.read() or b"{}")
    finally:
        connection.close()
    if response.status != 200:
        raise RuntimeError(f"{method} {route}: {answer.get('error', response.status)}")
    return answer


# How the client refuses to hide a folder holding what it never uploaded
LOCAL_ONLY = "exists only on this computer"
# How it answers for what it doesn't sync, though Proton Drive lists it (a Proton Docs document): nothing of it is here
NOT_SYNCED = "Not in Proton Drive"


# What changes what is here: the client answers once it is done (a keep once all of it is downloaded), which takes as
# long as that takes. Given up on, it went on all the same, and nothing after it was applied.
CHANGES = ("hide", "unhide", "pin", "keep", "unpin")


# How the client refuses a change while it can't yet check the account (no network yet, at boot)
OFFLINE = "try again once online"


def protondrive(*args: str) -> str:
    """A change waits for the network instead of failing: at boot the client can be up before it. Refused, it
    is tried once more as the status stream opens, then again each time the daemon's status changes (its pass
    reaching Proton, its account read)."""
    timeout = None if args[0] in CHANGES else 300
    said = False
    statuses = None
    try:
        while True:
            result = subprocess.run(["proton_drive", *args], capture_output=True, text=True, timeout=timeout)
            if result.returncode == 0:
                return result.stdout
            error = (result.stderr or result.stdout).strip()
            if args[0] not in CHANGES or OFFLINE not in error:
                raise RuntimeError(f"proton_drive {' '.join(args)}: {error}")
            if not said:
                log(f"Waiting for Proton Drive to be online: {error}")
                said = True
            if statuses is None:
                statuses = status_stream()
            next(statuses)
    finally:
        if statuses is not None:
            statuses.close()


def status() -> dict | None:
    """The daemon's status, None while it doesn't answer (starting, stopped)."""
    try:
        return json.loads(protondrive("status", "--json"))
    except (RuntimeError, ValueError, subprocess.TimeoutExpired):
        return None


def _open_stream() -> tuple[http.client.HTTPConnection, http.client.HTTPResponse]:
    connection = http.client.HTTPConnection(*DAEMON, timeout=60)
    try:
        connection.request("GET", "/api/status/stream")
        sock = connection.sock  # The response's, which a reply to close takes from the connection
        response = connection.getresponse()
        if response.status != 200:
            raise StreamRefused(f"the status stream answered {response.status}")
        sock.settimeout(None)  # A line comes only when the status changes
        return connection, response
    except (ConnectionRefusedError, StreamRefused):
        connection.close()
        raise
    except (OSError, http.client.HTTPException) as error:
        connection.close()
        raise StreamRefused(f"the status stream: {error!r}") from error


def status_stream():
    """The daemon's status (what `proton_drive status --json` says) at once, then each time it changes: its GET
    /api/status/stream, which sends a line only then. Lost (the daemon restarting), it is opened again once the
    daemon is up."""
    while True:
        connection, response = when_up(_open_stream)
        try:
            while line := response.readline():
                if line.strip():
                    yield json.loads(line)
        except (OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            connection.close()


def wait_for(what: str, condition) -> dict:
    said = False
    statuses = status_stream()
    try:
        for answer in statuses:
            if condition(answer):
                return answer
            if not said:
                log(f"Waiting for Proton Drive: {what}")
                said = True
    finally:
        statuses.close()
    raise AssertionError("the status stream never ends")


def read_lines(path: Path) -> list[str]:
    """A path a line; one ending in "/" stays so (a folder alone: alone())."""
    if not path.is_file():
        return []
    lines = (line.strip() for line in path.read_text().splitlines())
    return [line.strip("/") + ("/" if line.endswith("/") else "") for line in lines if line.strip("/")]


def glob_escape(path: str) -> str:
    """A path as an ignore pattern that matches it only (they are globs: "[Archived]" is one)."""
    return "".join(f"\\{c}" if c in "[]?{}!()\\*" else c for c in path)


def set_ignored(patterns: list[str]) -> None:
    control("POST", "/drive/settings", {"ignorePatterns": patterns})


def hidden() -> set[str]:
    return {item["path"] for item in control("GET", "/availability/hidden")["items"]}


def _index() -> sqlite3.Connection:
    return sqlite3.connect(f"{INDEX.as_uri()}?mode=ro", uri=True, timeout=30)


def pin_flags() -> dict[str, bool]:
    """The client's marks, by path: kept here (True) or online-only (False). None yet (a fresh client, or one
    from before them): the whole drive is kept."""
    try:
        with _index() as db:
            return {path: pin == "pinned" for path, pin in db.execute(
                "SELECT remote_nodes.relPath, availability.pin FROM availability JOIN remote_nodes"
                " ON remote_nodes.uid = availability.nodeUid WHERE availability.pin IS NOT NULL")}
    except sqlite3.OperationalError:
        return {}


def join(folder: str, name: str) -> str:
    return f"{folder}/{name}" if folder else name


def under(path: str, root: str) -> bool:
    """path is root or inside it."""
    return path == root or path.startswith(root + "/")


def is_hidden(path: str, hidden_paths: set[str]) -> bool:
    """Hidden by itself or by a folder above it."""
    while path:
        if path in hidden_paths:
            return True
        path = path.rpartition("/")[0]
    return False


def kept(path: str, flags: dict[str, bool]) -> bool:
    """Kept here (downloaded) by the nearest mark at or above it; the drive itself is."""
    while True:
        if path in flags:
            return flags[path]
        if not path:
            return True
        path = path.rpartition("/")[0]


def matches(path: str, pattern: str) -> bool:
    """A path is what a pattern names, level by level ("*": any name at its level)."""
    names, levels = path.split("/"), pattern.split("/")
    return len(names) == len(levels) and all(fnmatchcase(n, level) for n, level in zip(names, levels))


def listed_below(path: str, listed: list[str]) -> bool:
    """A catalogue could be inside path (its first levels match path)."""
    names = path.split("/") if path else []
    for pattern in listed:
        levels = pattern.split("/")
        if len(levels) > len(names) and all(fnmatchcase(n, level) for n, level in zip(names, levels)):
            return True
    return False


SHOW, KEEP, HIDE = "show", "keep", "hide"


def alone(path: str, includes: list[str]) -> bool:
    """A folder included alone ("path/": Choose files, the folder ticked and all it holds unticked): here, empty,
    and not kept, so what comes into it from elsewhere stays online-only. decide() shows it, as a folder above an
    included path, and hides what it holds. Nothing else included inside it."""
    return path + "/" in includes and not any(include.startswith(path + "/") and include != path + "/"
                                              for include in includes)


def decide(path: str, is_folder: bool, includes: list[str]) -> str:
    """KEEP: included (with everything in it); SHOW: a folder above an included path (what else it
    holds is hidden); HIDE: the rest."""
    if any(under(path, include) for include in includes):
        return KEEP
    if is_folder and any(include.startswith(path + "/") for include in includes):
        return SHOW
    return HIDE


class Selection:
    """Makes the client's selective sync say what the lists say (apply()). The state (hidden paths,
    marks, what Proton Drive holds) is read once; each change is made through the client."""

    def __init__(self, includes: list[str], listed: list[str], children=None, hide=None, unhide=None, pin=None,
                 keep=None, hidden_paths=None, flags=None, ignore=None, ignore_now=None, indexed=False, unpin=None):
        self.includes, self.listed = includes, listed
        # The client's index lists a folder once a sync pass has: before that (a fresh client), Proton Drive is asked
        self.indexed = indexed
        # The ignore list in place: kept while a hidden folder is shown (a first sync under the
        # exclusions before ignored the games until they were hidden)
        self.ignore_now = list(IGNORED if ignore_now is None else ignore_now)
        self.hidden = hidden() if hidden_paths is None else set(hidden_paths)
        self.flags = pin_flags() if flags is None else flags
        self._children = children or self._remote_children
        self._hide = hide or (lambda path: protondrive("hide", f"/my-files/{path}"))
        self._unhide = unhide or (lambda path: protondrive("unhide", f"/my-files/{path}"))
        self._pin = pin or (lambda path: protondrive("pin", f"/my-files/{path}"))
        # An unhide and a pin at once: the client lists what it shows once, for the download
        self._keep = keep or (lambda path: protondrive("keep", f"/my-files/{path}"))
        # Only the mark: what is here stays (a free would remove it)
        self._unpin = unpin or (lambda path: protondrive("unpin", f"/my-files/{path}"))
        self._ignore = ignore or set_ignored
        self.changes: list[tuple[str, str]] = []
        self.refused: list[str] = []  # Not hidden: they hold what exists only on this computer

    def _remote_children(self, folder: str) -> list[tuple[str, bool]]:
        """(name, is a folder) of what a folder holds: from the client's index while it lists the
        folder, else from Proton Drive (a folder hidden here, a client yet to sync)."""
        if self.indexed and not is_hidden(folder, self.hidden) and INDEX.exists():
            try:
                with _index() as db:
                    parent = db.execute("SELECT uid FROM remote_nodes WHERE relPath = ?", (folder,)).fetchone()
                    if parent is not None:
                        return [(name, kind == "folder") for name, kind in db.execute(
                            "SELECT name, type FROM remote_nodes WHERE parentUid = ?", (parent[0],))]
            except sqlite3.OperationalError:
                pass  # An index from before (another client's version): Proton Drive is asked
        listing = json.loads(protondrive("ls", f"/my-files/{folder}".rstrip("/"), "--json"))
        return [(item["name"], item["type"] == "folder") for item in listing]

    def apply(self) -> list[tuple[str, str]]:
        """What it changed, (what, path), in order. The drive stops being kept first, so nothing shown
        meanwhile inherits a keep."""
        self.includes = self._expanded(self.includes)
        if kept("", self.flags):
            self._do("unpin", "")
        self._visit("", self.includes)
        return self.changes

    def _expanded(self, includes: list[str]) -> list[str]:
        """An include "folder/*" is each entry of the folder (all a catalogue's games, say), as Proton Drive
        lists them now."""
        out = []
        for include in includes:
            if include.endswith("/*"):
                folder = include[:-2]
                out += [join(folder, name) for name, _ in self._children(folder) if not ignored(join(folder, name))]
            else:
                out.append(include)
        return list(dict.fromkeys(out))

    def _entries(self, folder: str, includes: list[str]) -> list[tuple[str, bool, str]]:
        entries = []
        for name, is_folder in self._children(folder):
            path = join(folder, name)
            if ignored(path):
                continue
            decision = decide(path, is_folder, includes)
            if decision == HIDE and is_folder and (listed_below(path, self.listed)
                                                   or any(matches(path, pattern) for pattern in self.listed)):
                decision = SHOW  # A catalogue, or a folder above one: listed on every machine
            entries.append((path, is_folder, decision))
        return entries

    def _visit(self, folder: str, includes: list[str], revealed: bool = False) -> None:
        """revealed: folder was hidden (by itself or a folder above it) until now."""
        for path, is_folder, decision in self._entries(folder, includes):
            if decision == HIDE:
                self._leave_out(path)
                continue
            catalogue = is_folder and any(matches(path, pattern) for pattern in self.listed)
            inner = [include for include in includes if include.startswith(path + "/")] if catalogue else includes
            keep = decision == KEEP and not catalogue
            back = revealed or path in self.hidden
            if path in self.hidden:
                self._reveal(path, inner if is_folder else includes, is_folder, keep)
            elif is_folder and back and alone(path, includes):
                for entry, _, inside in self._entries(path, inner):  # Shown with the folder above it: hidden in turn
                    if inside == HIDE:
                        self._do("hide", entry)
            if is_folder and back and alone(path, includes) and not any(under(r, path) for r in self.refused):
                # Shown, it isn't here yet: a pin makes it, with nothing in it left to download, and the unpin below
                # leaves what comes into it from elsewhere online-only
                self._do("pin", path)
            if not keep and not is_hidden(path, self.hidden) and kept(path, self.flags):
                self._do("unpin", path)  # Shown for what is included in it: the rest of it isn't kept
            if keep:
                if not kept(path, self.flags):
                    self._do("pin", path)
                self._whole(path)
            if is_folder and (decision == SHOW or catalogue or listed_below(path, self.listed)):
                self._visit(path, inner, back)

    def _leave_out(self, path: str) -> None:
        """Not included: not kept, nor anything in it, so what comes there from elsewhere stays online-only.
        What is here stays, and what is hidden stays hidden."""
        if is_hidden(path, self.hidden):
            return
        if kept(path, self.flags):
            self._do("unpin", path)
        for inside, here in sorted(self.flags.items()):
            if here and inside.startswith(path + "/") and not is_hidden(inside, self.hidden):
                self._do("unpin", inside)

    def _whole(self, path: str) -> None:
        """An included path has all it holds: what was hidden or made online-only inside it (by
        hand, say) comes back, except in a catalogue (decided entry by entry, _visit)."""
        for inside in sorted(h for h in self.hidden if h.startswith(path + "/") and not self._in_catalogue(h)):
            if inside in self.hidden:  # Not already shown with a folder above it
                self._reveal(inside, self.includes, self._is_folder(inside), True)
        for inside, here in sorted(self.flags.items()):
            if inside.startswith(path + "/") and not here and not self._in_catalogue(inside):
                self._do("pin", inside)

    def _is_folder(self, path: str) -> bool:
        folder, _, name = path.rpartition("/")
        return any(entry == name and is_folder for entry, is_folder in self._children(folder))

    def _in_catalogue(self, path: str) -> bool:
        """A catalogue folder, or inside one (below one of its entries' level or at it): decided entry by entry,
        never kept as a whole."""
        names = path.split("/")
        return any(matches("/".join(names[:depth]), pattern)
                   for depth in range(1, len(names) + 1) for pattern in self.listed)

    def _reveal(self, path: str, includes: list[str], is_folder: bool, keep: bool = False) -> None:
        """Shows a hidden path. What it holds that stays out is ignored first (never downloaded
        meanwhile), then hidden in turn. One to keep with all it holds is kept at once (an unhide
        and a pin in one): unhidden alone, what the client unhides inside a kept folder stays
        online-only."""
        out = [entry for entry, _, decision in self._entries(path, includes) if decision == HIDE] if is_folder else []
        if keep and not out:
            self._do("keep", path)
            return
        if out:
            self._ignore([*self.ignore_now, *(p for entry in out for p in (glob_escape(entry), f"{glob_escape(entry)}/**"))])
        try:
            self._do("unhide", path)
            for entry in out:
                self._do("hide", entry)
        finally:
            if out:
                self._ignore(self.ignore_now)

    def _do(self, what: str, path: str) -> None:
        try:
            {"hide": self._hide, "unhide": self._unhide, "pin": self._pin, "keep": self._keep,
             "unpin": self._unpin}[what](path)
        except RuntimeError as error:
            if what == "hide" and NOT_SYNCED in str(error):
                log(f"Nothing here to hide: {path} (the client doesn't sync it)")
                return
            if what != "hide" or LOCAL_ONLY not in str(error):
                raise
            # The client refuses: hiding would delete what was never uploaded (a .git, say). The
            # folder stays until that is removed by hand; the rest of the selection goes on.
            self.refused.append(path)
            log(f"Not hidden: {str(error).partition(': ')[2]}")
            return
        if what == "hide":
            self.hidden = {p for p in self.hidden if not under(p, path)} | {path}
        elif what == "unhide":
            self.hidden.discard(path)
        elif what == "keep":
            self.hidden.discard(path)
            self.flags[path] = True
        elif what == "unpin":
            self.flags[path] = False
        else:
            self.flags[path] = True
        self.changes.append((what, path))
        log(f"{what.capitalize()}: {path}")


def ignored(path: str) -> bool:
    """Never synced (IGNORED), so never selected either."""
    name = path.rsplit("/", 1)[-1]
    return (under(path, BACKUP_FOLDER) or under(path, NEXTCLOUD_FOLDER) or name in (".git", "node_modules")
            or name.endswith("~"))


def kept_games_from_before(listed: list[str], hidden_paths: set[str], children) -> list[str]:
    """A machine set up under the exclusions: the games kept on it then (catalogue entries not
    hidden), which become its choices, so applying hides none of them."""
    found = []

    def walk(folder: str) -> None:
        for name, is_folder in children(folder):
            path = join(folder, name)
            if is_hidden(path, hidden_paths) or ignored(path):
                continue
            if any(matches(folder, pattern) for pattern in listed):
                found.append(path)
            elif is_folder and (listed_below(path, listed) or any(matches(path, p) for p in listed)):
                walk(path)

    walk("")
    return found


def moved(lines: list[str]) -> list[str]:
    """The selection with MOVED's old paths replaced by the new ones, and RETIRED's dropped."""
    def new(line: str) -> str:
        for before, after in MOVED.items():
            if under(line, before):
                return after + line[len(before):]
        return line
    kept_lines = [line for line in lines if not any(under(line.rstrip("/"), gone) for gone in RETIRED)]
    return list(dict.fromkeys(new(line) for line in kept_lines))


def merge_everywhere() -> None:
    """Once: the games every machine kept (EVERYWHERE) join this machine's selection, so none goes from it;
    from then on its selection alone says what it keeps (Choose files, Digital Play Interface). A machine
    without the list (a new one, or after it was deleted) has nothing to merge."""
    if EVERYWHERE_MERGED.exists():
        return
    listing = FOLDER / EVERYWHERE
    lines = [line for line in read_lines(listing) if not line.startswith("#")] if listing.is_file() else []
    if lines:
        write_lines(CHOSEN, list(dict.fromkeys([*read_lines(CHOSEN), *lines])))
        log(f"The games every machine kept are in this machine's selection now ({len(lines)} paths)")
    EVERYWHERE_MERGED.parent.mkdir(parents=True, exist_ok=True)
    EVERYWHERE_MERGED.touch()


def restore_git_checkouts() -> None:
    """Something came to this computer: a git checkout among it gets its .git back now
    (config/service/git_checkouts/), not at the next login."""
    subprocess.run(["systemctl", "--user", "start", "--no-block", GIT_CHECKOUTS_SERVICE], check=False,
                   capture_output=True)


def write_lines(path: Path, lines: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    staged = path.with_name(path.name + ".new")
    staged.write_text("".join(f"{line}\n" for line in lines))
    staged.replace(path)


def apply(includes_from_config: list[str], listed: list[str]) -> None:
    if not CHOSEN.exists():
        # The first time: the configuration's selection, and the games this machine kept before
        selection = [*includes_from_config, *read_lines(OLD_KEPT_GAMES)]
        if SEEN.exists() or OLD_MARKER.exists():
            probe = Selection([], listed, indexed=bool((status() or {}).get("lastSyncAt")))
            selection += kept_games_from_before(listed, probe.hidden, probe._children)
        write_lines(CHOSEN, list(dict.fromkeys(selection)))
        log(f"This machine's selection made from its configuration ({len(selection)} paths)")
    OLD_KEPT_GAMES.unlink(missing_ok=True)
    merge_everywhere()
    chosen = read_lines(CHOSEN)
    if moved(chosen) != chosen:
        write_lines(CHOSEN, moved(chosen))
        log("This machine's selection names the folders moved in Proton Drive where they are now")
    now = status() or {}
    always = read_lines(ALWAYS_LIST)
    selection = Selection(list(dict.fromkeys([*read_lines(CHOSEN), *always])), listed,
                          ignore_now=(now.get("settings") or {}).get("ignorePatterns") or IGNORED,
                          indexed=bool(now.get("lastSyncAt")))
    changes = selection.apply()
    log(f"Selection applied ({len(changes)} changes)")
    if any(what in ("keep", "pin", "unhide") for what, _ in changes):
        restore_git_checkouts()
    if selection.refused:
        log(f"Still here, holding what exists only on this computer: {', '.join(selection.refused)}")


def ensure_own_subvolumes(paths: list[str], create=None) -> list[str]:
    """Each folder kept out of the snapshots that isn't there yet is made a subvolume of its own, before the
    first sync fills it (a folder already there as a plain one is x86-64-setup-proton-drive-unsnapshot's, run by
    hand: turning it into one wants Proton Drive stopped). Returns the folders made."""
    made = []
    for relative in paths:
        folder = FOLDER / relative
        if folder.exists():
            if os.stat(folder).st_ino != 256:  # Not a btrfs subvolume's root
                log(f"{folder} is in the hourly snapshots: x86-64-setup-proton-drive-unsnapshot takes it out")
            continue
        folder.parent.mkdir(parents=True, exist_ok=True)
        (create or (lambda p: subprocess.run(["btrfs", "subvolume", "create", str(p)], check=True,
                                             capture_output=True)))(folder)
        made.append(relative)
        log(f"{folder}: made out of the hourly snapshots")
    return made


def main() -> None:
    try:
        ensure_own_subvolumes(read_lines(UNSNAPSHOTTED_LIST))
    except (OSError, subprocess.CalledProcessError) as e:  # Never in the way of Proton Drive
        log(f"Folders out of the snapshots not made: {e}")
    wait_for("sign-in (open Proton Drive, or run: proton_drive auth login)", lambda s: s.get("loggedIn"))
    fresh = not (APPLIED.exists() or SEEN.exists() or OLD_MARKER.exists())
    if not fresh:
        # A client that has synced before syncs again from its start, with the ignore list it had: one
        # added to it (Nextcloud's folder, when the home became Proton Drive's folder) would sync until
        # the selection below is applied, minutes later. So the list comes first.
        set_ignored(IGNORED)
    apply(read_lines(INCLUDE_LIST), read_lines(LISTED_LIST))
    # Only now: what a first sync under the exclusions before still ignored is hidden by then
    set_ignored(IGNORED)
    APPLIED.touch()
    if fresh and (status() or {}).get("state") == "paused":
        protondrive("resume")
        log("First sync started")
    if "--apply" in sys.argv[1:]:
        return
    wait_for_folder(FOLDER / "produce/x86-64_setup")
    log(f"Proton Drive is ready at {FOLDER}")


if __name__ == "__main__":
    main()
