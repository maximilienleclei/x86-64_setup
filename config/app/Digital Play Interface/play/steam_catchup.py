"""Each machine brings its own copies of a Steam game to the build its Update asked for, the interface open or not.

Update (ui/interface/storage.py StorageService.steam_update) updates every copy it can reach at once, and leaves a
request for every machine: data/steam_update.<app id>.json (paths.STEAM_UPDATE_REQUESTS; Proton Drive takes it to
the others), {"name", "account", "build", "names", "cloud", "by", "when"}. This service, one on each machine
(x86-64-setup-steam-updates.service, from the checkout, started at login), sees to this machine's copies of each:
in its platform folders (its library, its drives plugged in), by the names the game's folder has, those steamcmd
installed (an appmanifest; never one downloaded whole again) whose version isn't the requested build yet, nor brought
to it already (paths.STEAM_UPDATES_DONE, this machine's own: Steam moved on since, the copy isn't updated at each
look again). A copy in the library that Proton Drive has is updated by one machine only: the one that asked updated
it if it keeps it ("cloud" false); else the first machine keeping it that sees the request does, then says so in it
("cloud" false), and Proton Drive brings the change to the others.

    python -m play.steam_catchup    (x86-64-setup-steam-updates.service)

It looks at its start, then when something says a copy may be due: a request comes or changes (inotify on data/), a
drive is plugged in (/proc/self/mountinfo), a game the interface started ends (its pidfd). Nothing is updated under a
running game: none starts while one runs, and one under way when a game starts (paths.RUNNING_GAME written: inotify on
its folder) is paused (play.storage.Control: steamcmd ended, started again once the game has ended). No timer. steamcmd without a login of the account kept here is left for later (it never asks for the
password: nobody to answer it); the interface's Update then opens the login terminal.

python -m play.steam_catchup once: one look, then out.
"""

import ctypes
import json
import logging
import os
import select
import signal
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import paths
from play import scan, storage
from save import proton_drive

log = logging.getLogger("play.steam_catchup")

PREFIX, SUFFIX = "steam_update.", ".json"
SETTLE_S = 2  # After an event: what comes with it (a burst of files, a drive's other partitions) let in first


# --- The requests (data/, synced) ---

def request_path(app_id: int) -> Path:
    return paths.STEAM_UPDATE_REQUESTS / f"{PREFIX}{app_id}{SUFFIX}"


def _write_json(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False, sort_keys=True)
    os.replace(tmp, path)


def ask(app_id: int, name: str, account: str, build: int | None, names: set[str], cloud: bool):
    """A game's Update, for every machine: its copies (by these folder names) brought to build. cloud: the library's
    copy Proton Drive has is still to update (none was here, nor on a machine reached)."""
    try:
        _write_json(request_path(app_id), {
            "app_id": app_id, "name": name, "account": account, "build": build or 0, "names": sorted(names),
            "cloud": cloud, "by": storage.this_host(), "when": datetime.now().isoformat(timespec="seconds")})
    except OSError as e:
        log.warning(f"Couldn't leave {name}'s update for the other machines: {e}")


def requests() -> list[dict]:
    """Every game's Update asked for (those that can't be read: left out)."""
    found = []
    try:
        entries = sorted(paths.STEAM_UPDATE_REQUESTS.glob(f"{PREFIX}*{SUFFIX}"))
    except OSError:
        return []
    for path in entries:
        try:
            data = json.loads(path.read_text())
            found.append({"app_id": int(data["app_id"]), "name": str(data["name"]), "account": str(data["account"]),
                          "build": int(data.get("build") or 0), "names": [str(n) for n in data.get("names") or []],
                          "cloud": bool(data.get("cloud")), "path": path, "raw": data})
        except (OSError, ValueError, TypeError, KeyError):
            continue
    return found


def _cloud_done(request: dict):
    """The library's copy Proton Drive has is updated (here): no other machine does it again."""
    try:
        _write_json(request["path"], {**request["raw"], "cloud": False})
    except OSError as e:
        log.warning(f"Couldn't say {request['name']}'s library copy is updated: {e}")


# --- What this machine did (its own) ---

def _done() -> dict[str, int]:
    try:
        return {str(k): int(v) for k, v in json.loads(paths.STEAM_UPDATES_DONE.read_text()).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def _keep_done(path: Path, build: int):
    done = _done()
    done[str(path)] = build
    try:
        _write_json(paths.STEAM_UPDATES_DONE, done)
    except OSError as e:
        log.warning(f"Couldn't keep what was updated: {e}")


# --- This machine's copies ---

def _copies(names: list[str]) -> list[Path]:
    """This machine's entries of those names in its Windows platform folders: its library's, its plugged-in drives'
    (play.storage.locations(): in play.scan.PLAY_ORDER)."""
    found = []
    for loc in storage.locations(scan.WINDOWS):
        if not loc.usable:
            continue
        for name in names:
            path = loc.path / name
            if path.is_dir() and path not in found:
                found.append(path)
    return found


def _in_cloud(copy: Path) -> bool:
    """In the library and Proton Drive has it (its index unreadable: taken as so, never two machines writing it)."""
    if not paths.HOME_IS_PROTON_DRIVE or not copy.is_relative_to(paths.CLOUD_CONTENT):
        return False
    try:
        return proton_drive.in_cloud(proton_drive.rel(copy))
    except proton_drive.ProtonDriveError:
        return True


def game_running() -> int | None:
    """A pidfd of the game the interface started, while it runs (paths.RUNNING_GAME; None: none runs)."""
    try:
        pid = int(paths.RUNNING_GAME.read_text().strip())
        return os.pidfd_open(pid)
    except (OSError, ValueError):
        return None


def catch_up(cancel: threading.Event | None = None) -> list[Path]:
    """This machine's copies brought to their game's requested build, one after the other. The copies updated."""
    cancel = cancel or threading.Event()
    done = _done()
    updated = []
    for request in requests():
        app_id, build = request["app_id"], request["build"]
        for copy in _copies(request["names"]):
            have = storage.installed_build(copy, app_id)
            if have is None or (build and have == build) or done.get(str(copy)) == build:
                continue  # Not steamcmd's, up to date, or brought to it already (Steam moved on since)
            cloud = _in_cloud(copy)
            if cloud and not request["cloud"]:
                continue  # Updated on another machine: Proton Drive brings it
            storage.wait_resumed(cancel)  # (A game runs: after it)
            log.info(f"Updating {request['name']} in {copy} (build {have} to {build or 'current'})")
            try:
                storage.steam_install(app_id, copy, request["account"], lambda f, t: log.debug(t), cancel,
                                      update=True, prompt=False)
            except storage.Cancelled:
                raise
            except storage.NotLoggedIn:
                log.warning(f"{request['name']}: steamcmd has no login of {request['account']} here: "
                            "its Update in the interface logs in")
                continue
            except storage.JobError as e:
                log.warning(f"Updating {request['name']} in {copy} failed: {e}")
                continue
            _keep_done(copy, build)
            done[str(copy)] = build
            if cloud:
                _cloud_done(request)
                request["cloud"] = False
            updated.append(copy)
    return updated


# --- Watching ---

_IN_CLOSE_WRITE, _IN_MOVED_TO, _IN_CREATE = 0x8, 0x80, 0x100


def _is_request(name: str) -> bool:
    return name.startswith(PREFIX) and name.endswith(SUFFIX)


class _Inotify:
    """inotify on one folder: whether a file of it that is wanted (a request file, by default) was written or came
    (Proton Drive renames a request into place)."""

    def __init__(self, folder: Path, wanted: Callable[[str], bool] = _is_request):
        self.wanted = wanted
        self._libc = ctypes.CDLL(None, use_errno=True)
        self.fd = self._libc.inotify_init1(os.O_CLOEXEC | os.O_NONBLOCK)
        if self.fd < 0:
            raise OSError(ctypes.get_errno(), "inotify_init1")
        if self._libc.inotify_add_watch(self.fd, os.fsencode(folder), _IN_CLOSE_WRITE | _IN_MOVED_TO | _IN_CREATE) < 0:
            os.close(self.fd)
            raise OSError(ctypes.get_errno(), f"inotify_add_watch {folder}")

    def changed(self) -> bool:
        """The events read (all there are): one of a wanted file among them."""
        changed = False
        while True:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                return changed
            offset = 0
            while offset + 16 <= len(data):
                length = int.from_bytes(data[offset + 12:offset + 16], sys.byteorder)
                name = data[offset + 16:offset + 16 + length].rstrip(b"\0").decode(errors="replace")
                changed = changed or self.wanted(name)
                offset += 16 + length


class _CatchUp:
    """catch_up() in a thread of its own, which a game started meanwhile pauses; done: its pipe turns readable."""

    def __init__(self):
        self.control = storage.Control()
        self._read, self._write = os.pipe()
        self.fd = self._read
        self._thread = threading.Thread(target=self._run, name="CatchUp", daemon=True)
        self._thread.start()

    def _run(self):
        try:
            catch_up(self.control)
        except storage.Cancelled:
            pass
        except Exception:  # (The service goes on: the next event looks again)
            log.exception("Catching up failed")
        finally:
            os.write(self._write, b"x")

    def join(self):
        self._thread.join()
        os.close(self._read)
        os.close(self._write)

    def stop(self, timeout: float = 10):
        """Cancelled: its steamcmd ended (play.storage._run), its update taken up again at the next look."""
        self.control.set()
        self._thread.join(timeout)


def watch():
    """catch_up() now, then each time a request comes, a drive is plugged in or the running game ends; paused while a
    game the interface started runs."""
    notify = _Inotify(paths.STEAM_UPDATE_REQUESTS)  # (Its unit starts only once data/ is here)
    started = _Inotify(paths.RUNNING_GAME.parent, lambda name: name == paths.RUNNING_GAME.name)
    mounts = open("/proc/self/mountinfo")
    poller = select.poll()
    poller.register(notify.fd, select.POLLIN)
    poller.register(started.fd, select.POLLIN)
    poller.register(mounts.fileno(), select.POLLPRI | select.POLLERR)
    game = game_running()
    if game is not None:
        poller.register(game, select.POLLIN)
    job: _CatchUp | None = None
    due = True
    try:
        while True:
            if due and game is not None and job is None:
                log.info("A game runs: its update waits for it to end")
            if due and game is None and job is None:
                job = _CatchUp()
                poller.register(job.fd, select.POLLIN)
                due = False
            for fd, _ in poller.poll():
                if fd == notify.fd:
                    due = notify.changed() or due
                elif fd == started.fd:
                    if started.changed() and game is None:
                        game = game_running()
                        if game is not None:
                            poller.register(game, select.POLLIN)
                            if job is not None:
                                log.info("A game started: the update under way waits for it to end")
                                job.control.pause()
                elif fd == mounts.fileno():
                    mounts.seek(0)
                    mounts.read()  # (Read again: the next change is reported)
                    due = True
                elif fd == game:
                    poller.unregister(game)
                    os.close(game)
                    game = None
                    if job is not None and job.control.paused:
                        log.info("The game ended: the update goes on")
                        job.control.resume()
                    due = True
                elif job is not None and fd == job.fd:
                    poller.unregister(job.fd)
                    job.join()
                    job = None
            if due:
                time.sleep(SETTLE_S)
    finally:
        if job is not None:  # (Stopped: logout, shutdown)
            job.stop()


def main(args: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    # Stopped (logout, shutdown): out at once; a steamcmd running is stopped with it (watch(): its catch-up
    # cancelled, play.storage._run), its update taken up again from where it was at the next start
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    if args[:1] == ["once"]:
        catch_up()
        return 0
    watch()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
