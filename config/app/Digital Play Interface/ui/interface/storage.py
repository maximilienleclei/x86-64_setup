"""Storage jobs (install a Windows game / copy / move / delete any game), here or on another machine
(play.devices: its Home or a drive, over SSH): one per game, several at once when they don't share a slot.

A job's slots are what it waits on: each drive it reads or writes (a machine's Home: that machine's disk)
and, when it downloads from the internet, that machine's connection (one download per machine at a time:
two at once take as long, the first done later). A job whose slots are taken waits, in order: a waiting
job keeps its slots from the jobs after it, so it isn't passed forever.

Each runs play.storage operations in a daemon thread of its own; progress and the result come back as
signals (queued to the main thread). A job keeps running when another game is shown; quitting the
interface cancels them (a cancelled copy or install removes what it wrote; a move never deletes an
unverified original).

While a game runs (pause(), resume() once it has ended), the jobs that use this machine (its disks, its internet)
are paused (play.storage.Control: copies stopped, steamcmd started again afterwards, qBittorrent's torrents stopped)
and those waiting for their turn wait for the game too; a job that is all on another machine goes on. Proton Drive's
daemon downloads on its own (it syncs the saves too): its downloads go on.
"""

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

from library import Game
from play import devices, launchers, proton_sync, qbittorrent, scan, steam_catchup, steam_updates, storage
from play.config import get_install_locations
from save import proton_drive

log = logging.getLogger("ui.interface.storage")


@dataclass(eq=False)  # (Each job is itself: found by identity)
class Job:
    game: Game
    description: str  # "Copying to SATA_SSD_240GB"
    fraction: float | None = None
    text: str = ""
    slots: frozenset[str] = frozenset()  # What it waits on ("SATA_SSD_240GB", "Desktop's Home", "Desktop's internet")
    cancel: storage.Control = field(default_factory=storage.Control, repr=False)  # Also pauses it
    run: Callable | None = field(default=None, repr=False)  # run(on_progress, cancel)
    done: str = ""      # Its message once done
    remote: bool = False  # On another machine (what it has now is said by the job: devices_changed)
    here: bool = True  # Uses this machine (its disks, its internet): paused while a game runs
    thread: threading.Thread | None = field(default=None, repr=False)  # None: waiting (its slots are taken)


def home_slot(host: str) -> str:
    return f"{storage.host_title(host or storage.this_host())}'s Home"


def internet_slot(host: str = "") -> str:
    return f"{storage.host_title(host or storage.this_host())}'s internet"


def place_slot(loc: storage.Location) -> str:
    """A place's disk: a drive by its name (the same whichever machine it is in), else its machine's Home."""
    drive = devices.drive_name(loc)
    return drive if drive is not None else home_slot(loc.host)


def path_slot(path: Path) -> str:
    """The disk of a path on this machine."""
    return path.relative_to(scan.MNT).parts[0] if path.is_relative_to(scan.MNT) else home_slot("")


PAUSED = "Paused while a game runs"
ONLINE_CHECK_S = 60  # How often the other machines are asked what they have


class StorageService(QObject):
    started = pyqtSignal(object)                # Job (added: running, or waiting for its slots)
    progress = pyqtSignal(object)               # Job (fraction/text updated)
    finished = pyqtSignal(object, bool, str)    # Job, success, message
    # The other machines: one came online or went, or said what it has (play.devices)
    devices_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._jobs: list[Job] = []  # Running and waiting, in the order they came
        self._lock = threading.Lock()
        self._rescan_drives = None
        self._watcher: threading.Thread | None = None  # Watches the other machines (watch_devices())
        self._stop_watching = threading.Event()
        self._paused = False  # A game runs (pause())

    # --- the other machines ---

    def watch_devices(self):
        """Ask the other machines what they have now and every ONLINE_CHECK_S (a daemon thread)."""
        if self._watcher is not None:
            return

        def watch():
            while True:
                if devices.refresh_online():
                    self._emit_devices_changed()
                if self._stop_watching.wait(ONLINE_CHECK_S):
                    return
        self._watcher = threading.Thread(target=watch, name="Devices", daemon=True)
        self._watcher.start()

    def _emit_devices_changed(self):
        try:
            self.devices_changed.emit()
        except RuntimeError:  # Service deleted (quitting)
            pass

    def set_rescan(self, rescan):
        """rescan(): where every game is now, blocking (called from the job thread
        before `finished`, so the UI shows it straight away)."""
        self._rescan_drives = rescan

    @property
    def jobs(self) -> list[Job]:
        """Running and waiting."""
        with self._lock:
            return list(self._jobs)

    @property
    def busy(self) -> bool:
        return bool(self._jobs)

    def job_for(self, title: str) -> Job | None:
        """A game's job (its normalized_title), running or waiting."""
        return next((j for j in self.jobs if j.game.normalized_title == title), None)

    # --- jobs ---

    def torrent_install(self, game: Game, loc: storage.Location) -> bool:
        """A game whose Source is a torrent: this machine's qBittorrent downloads it (with the torrents it
        goes with) into the place, then seeds it."""
        hashes = qbittorrent.group(game.torrent_hash)
        return self._start(game, f"Downloading to {loc.name}", lambda p, c: qbittorrent.download(hashes, loc.path, p, c),
                           done=f"Downloaded to {loc.name}", slots=[internet_slot(), place_slot(loc)])

    def remote_torrent(self, game: Game, loc: "devices.RemoteLocation") -> bool:
        """The same with that machine's qBittorrent."""
        args = ["torrent", str(loc.path), *qbittorrent.group(game.torrent_hash)]
        return self._start(game, f"Downloading on {loc.name}", lambda p, c: devices.remote(loc.host, args, p, c),
                           done=f"Downloaded on {loc.name}", remote=True, here=False,
                           slots=[internet_slot(loc.host), place_slot(loc)])

    def install(self, game: Game, loc: storage.Location) -> bool:
        """With the game's Steam account (sources.tsv). Not logged in to it yet (no
        cached credentials): the login terminal opens, then the install goes on."""
        dest = loc.path / _folder_name(game)
        account = game.steam_account

        def run(p, c):
            try:
                storage.steam_install(game.steam_app_id, dest, account, p, c)
            except storage.NotLoggedIn:
                storage.steam_login(account, p, c)
                try:
                    storage.steam_install(game.steam_app_id, dest, account, p, c)
                except storage.NotLoggedIn as e:
                    raise storage.JobError(f"{e}: Download again to log in")
            return dest
        return self._start(game, f"Downloading to {loc.name}", run, done=f"Downloaded to {loc.name}",
                           slots=[internet_slot(), place_slot(loc)])

    def steam_update(self, game: Game) -> bool:
        """Every copy of a Steam game brought to Steam's current version (play/steam_updates.py copies()):
        this machine's (local: its paths), then the other machines' (remote: (their place, its path there)), one
        after the other, only what changed downloading. One not logged in to its account: the login terminal opens
        (here, ssh -t there), then its update goes on. One that fails doesn't stop the others: the job fails at the
        end, naming them. A request is left for every machine (play/steam_catchup.py): a copy this misses (a machine
        off, a drive unplugged) is updated by its own machine once back, the interface open there or not."""
        account, app_id = game.steam_account, game.steam_app_id
        build = None  # Steam's current version (play.storage.STEAM_BUILDS), read in the job's thread
        local, remote = steam_updates.places(game)  # (For its slots: those copies() keeps are among them)

        def update_here(folder, p, c):
            if storage.installed_build(folder, app_id) == build and build is not None:
                return  # (Up to date already)
            try:
                storage.steam_install(app_id, folder, account, p, c, update=True)
            except storage.NotLoggedIn:
                storage.steam_login(account, p, c)
                try:
                    storage.steam_install(app_id, folder, account, p, c, update=True)
                except storage.NotLoggedIn as e:
                    raise storage.JobError(f"{e}: Update again to log in")

        def update_there(loc, path, p, c):
            args = ["steam-update", str(app_id), account, str(path), str(build or 0)]
            try:
                devices.remote(loc.host, args, p, c)
            except devices.NotLoggedIn:
                devices.login(loc.host, account, p, c)
                try:
                    devices.remote(loc.host, args, p, c)
                except devices.NotLoggedIn as e:
                    raise storage.JobError(f"{e}: Update again to log in")

        def run(p, c):
            nonlocal build
            build = storage.STEAM_BUILDS.get(str(app_id))
            local, remote, cloud = steam_updates.copies(game)
            # For every machine, this one's drives plugged in later included: each one's steam-updates service. The
            # library's copy Proton Drive has: this job's, if it has one (no other machine writes it meanwhile)
            names = steam_updates.folder_names(game)
            steam_catchup.ask(app_id, game.name, account, build, names, cloud=cloud is None)
            steps = [(self._place_name(folder), folder, lambda p, c, f=folder: update_here(f, p, c))
                     for folder in local]
            steps += [(f"{storage.host_title(loc.host)}'s {loc.name}" if loc.drive is not None else loc.name,
                       (loc, path), lambda p, c, loc=loc, path=path: update_there(loc, path, p, c))
                      for loc, path in remote]
            failed = []
            for where, copy, step in steps:
                try:
                    step(lambda fraction, text, w=where: p(fraction, f"{w}: {text}" if len(steps) > 1 else text), c)
                except storage.JobError as e:
                    if copy == cloud:  # Not updated: the first machine keeping it that sees the request does it
                        steam_catchup.ask(app_id, game.name, account, build, names, cloud=True)
                    if isinstance(e, storage.Cancelled):
                        raise
                    log.warning(f"Updating {game.name} on {where} failed: {e}")
                    failed.append(f"{where}: {e}")
            if failed:
                raise storage.JobError("; ".join(failed))
        slots = {internet_slot(), *(path_slot(f) for f in local)}
        slots |= {s for loc, _ in remote for s in (internet_slot(loc.host), place_slot(loc))}
        return self._start(game, "Updating", run, done="Up to date", remote=bool(remote), slots=slots)

    @staticmethod
    def _place_name(folder: Path) -> str:
        loc = storage.location_of(folder)
        return loc.name if loc else str(folder.parent)

    def launcher_install(self, game: Game, loc: storage.Location) -> bool:
        """A game that comes with its publisher's launcher (play/launchers.py): its folder there, and the
        launcher opened to install it into that folder."""
        launcher = launchers.of(game.source)  # (No slots: the launcher downloads, on its own)
        dest = loc.path / _folder_name(game)
        return self._start(game, f"Opening the {launcher.name}",
                           lambda p, c: launchers.install(launcher, dest, p, c),
                           done=f"{launcher.name} downloads {game.name} into {dest}" if launcher.downloads_itself else
                                f"In {launcher.name}, install {game.name} into "
                                f"{launchers.install_folder(launcher, game.name, dest)} (open already: close it first)")

    def proton_download(self, game: Game, path: Path) -> bool:
        """A cloud-only Proton Drive game (play.proton_sync): synced to this machine again."""
        return self._start(game, "Downloading from Proton Drive",
                           lambda p, c: proton_sync.download(path, p, c), done="Downloaded from Proton Drive",
                           slots=[internet_slot(), path_slot(path)])

    def proton_download_to(self, game: Game, path: Path, loc: storage.Location) -> bool:
        """A cloud-only Proton Drive game straight onto another drive (a plain copy there)."""
        return self._start(game, f"Downloading to {loc.name}",
                           lambda p, c: proton_sync.download_to(path, loc, p, c), done=f"Downloaded to {loc.name}",
                           slots=[internet_slot(), place_slot(loc)])

    def unsync(self, game: Game, path: Path) -> bool:
        """A game in Proton Drive: off this machine, still in Proton Drive (and on the others)."""
        return self._start(game, "Unsyncing", lambda p, c: proton_sync.unsync(path, p, c),
                           done="Unsynced: still in Proton Drive", slots=[path_slot(path)])

    def copy(self, game: Game, src: Path, loc: storage.Location) -> bool:
        return self._start(game, f"Copying to {loc.name}",
                           lambda p, c: storage.copy(src, loc, p, c), done=f"Copied to {loc.name}",
                           slots=[path_slot(src), place_slot(loc)])

    def move(self, game: Game, src: Path, loc: storage.Location) -> bool:
        def run(p, c):
            dest = storage.move(src, loc, p, c)
            storage.relocate_configs(src, dest)  # Launch config follows the game
            qbittorrent.record_move(src, dest)  # Its torrent, if any, follows it
            return dest
        return self._start(game, f"Moving to {loc.name}", run, done=f"Moved to {loc.name}",
                           slots=[path_slot(src), place_slot(loc)])

    def delete(self, game: Game, path: Path) -> bool:
        def run(p, c):
            storage.delete_game(path, p)
            # A launch config into the deleted copy now points to another copy, if any
            others = [Path(x) for _, x in get_install_locations(game.normalized_title) if Path(x) != path]
            storage.relocate_configs(path, others[0] if others else None)
            if others:
                qbittorrent.record_delete(path, others)  # Its torrent, if it had this copy, takes one that's left
            else:
                qbittorrent.forget(path)  # The last one: its torrent emptied (the desktop) or removed
        loc = storage.location_of(path)
        where = loc.name if loc else str(path.parent)
        return self._start(game, f"Deleting from {where}", run, done=f"Deleted from {where}", slots=[path_slot(path)])

    # --- jobs on another machine (its Home or a drive) ---

    def remote_download(self, game: Game, loc: "devices.RemoteLocation", cloud: Path) -> bool:
        """A game in Proton Drive kept on that machine (downloaded there by its own Proton Drive): its Home only."""
        there = devices.REMOTE_HOME / proton_drive.rel(cloud)
        return self._start(game, f"Downloading on {loc.name}", lambda p, c: devices.remote(
            loc.host, ["download", str(there)], p, c), done=f"Downloaded on {loc.name}", remote=True, here=False,
            slots=[internet_slot(loc.host), place_slot(loc)])

    def remote_install(self, game: Game, loc: "devices.RemoteLocation") -> bool:
        """A Steam game installed there by its steamcmd; not logged in there yet: the login terminal
        (here, ssh -t there) opens, then the install goes on."""
        account = game.steam_account
        args = ["steam", str(game.steam_app_id), account, str(loc.path / _folder_name(game))]

        def run(p, c):
            try:
                devices.remote(loc.host, args, p, c)
            except devices.NotLoggedIn:
                devices.login(loc.host, account, p, c)
                try:
                    devices.remote(loc.host, args, p, c)
                except devices.NotLoggedIn as e:
                    raise storage.JobError(f"{e}: Download again to log in")
        return self._start(game, f"Downloading on {loc.name}", run, done=f"Downloaded on {loc.name}", remote=True,
                           here=False, slots=[internet_slot(loc.host), place_slot(loc)])

    def copy_to_device(self, game: Game, src: Path, loc: "devices.RemoteLocation") -> bool:
        return self._start(game, f"Copying to {loc.name}", lambda p, c: devices.copy_to(src, loc, p, c),
                           done=f"Copied to {loc.name}", remote=True, slots=[path_slot(src), place_slot(loc)])

    def copy_from_device(self, game: Game, src: "devices.RemoteLocation", name: str, loc: storage.Location) -> bool:
        return self._start(game, f"Copying from {src.name}", lambda p, c: devices.copy_from(src, name, loc, p, c),
                           done=f"Copied to {loc.name}", slots=[place_slot(src), place_slot(loc)])

    def remote_remove(self, game: Game, loc: "devices.RemoteLocation", path: Path, unsync: bool) -> bool:
        """Off that machine: unsynced (a game Proton Drive has stays in it), else deleted."""
        action = "unsync" if unsync else "delete"
        verb = "Unsyncing" if unsync else "Deleting"
        return self._start(game, f"{verb} from {loc.name}", lambda p, c: devices.remote(
            loc.host, [action, str(path)], p, c), done=f"{'Unsynced' if unsync else 'Deleted'} from {loc.name}",
            remote=True, here=False, slots=[place_slot(loc)])

    def copy_in(self, game: Game, src_loc: storage.Location, src: Path, dest_loc: storage.Location,
                keep_in_proton: bool = False, adopt: list[str] | None = None) -> bool:
        """Download from a place that has the game (Download's dots): a copy from it, here or between machines
        (the destination pulls it when neither is this one), then what makes the copy what the download would
        have been. keep_in_proton: a Proton Drive game into a Home, copied from another Home (identical to
        Proton Drive's: nothing waits to upload there, checked first), then kept there (its Proton Drive finds
        the files there: nothing downloads). adopt: a torrent game onto the desktop, its qBittorrent takes it."""
        src_remote = isinstance(src_loc, devices.RemoteLocation)
        dest_remote = isinstance(dest_loc, devices.RemoteLocation)

        def run(p, c):
            if keep_in_proton:
                p(None, "Checking it's all in Proton Drive...")
                if src_remote:
                    devices.remote(src_loc.host, ["pending", str(src)], p, c)
                elif proton_drive.pending(proton_drive.rel(src)):
                    raise storage.JobError(f"{src.name} still has changes uploading to Proton Drive: try again in a moment")
            if src_remote and dest_remote:
                size = src_loc.size(src.name) or 0
                there = Path(devices.remote(dest_loc.host, ["pull", src_loc.host, str(src), str(size), str(dest_loc.path)],
                                            p, c))
            elif src_remote:
                there = devices.copy_from(src_loc, src.name, dest_loc, p, c)
            elif dest_remote:
                there = devices.copy_to(src, dest_loc, p, c)
            else:
                there = storage.copy(src, dest_loc, p, c)
            if keep_in_proton:
                if dest_remote:
                    devices.remote(dest_loc.host, ["download", str(there)], p, c)
                else:
                    proton_sync.download(there, p, c)
            if adopt:
                if dest_remote:
                    devices.remote(dest_loc.host, ["adopt", str(dest_loc.path), *adopt], p, c)
                else:
                    qbittorrent.adopt(adopt, dest_loc.path, p, c)
            return there
        return self._start(game, f"Copying from {src_loc.name}", run, done=f"Copied to {dest_loc.name}",
                           remote=src_remote or dest_remote, here=not (src_remote and dest_remote),
                           slots=[place_slot(src_loc), place_slot(dest_loc)])

    def cancel(self, game: Game):
        """A game's job: a running one stops (cleaning up), a waiting one is dropped."""
        job = self.job_for(game.normalized_title)
        if job is None:
            return
        job.cancel.set()
        with self._lock:
            dropped = job.thread is None and job in self._jobs
            if dropped:
                self._jobs.remove(job)
        if dropped:
            log.info(f"{game.name}: {job.description}: Cancelled (waiting)")
            self._emit_finished(job, False, "Cancelled")
            self._dispatch()

    def pause(self):
        """A game runs: the jobs here paused, those waiting wait for the game too (resume())."""
        with self._lock:
            if self._paused:
                return
            self._paused = True
            running = [j for j in self._jobs if j.thread is not None and j.here]
        for job in running:
            job.cancel.pause()
            job.text = PAUSED
            log.info(f"{job.game.name}: {job.description}: {PAUSED}")
            self._emit_progress(job)
        self._dispatch()  # (What waits says why)

    def resume(self):
        """The game has ended: the paused jobs go on, those waiting start."""
        with self._lock:
            if not self._paused:
                return
            self._paused = False
            running = [j for j in self._jobs if j.thread is not None and j.cancel.paused]
        for job in running:
            job.cancel.resume()
            job.text = "Resuming..."
            log.info(f"{job.game.name}: {job.description}: Resumed")
            self._emit_progress(job)
        self._dispatch()

    def shutdown(self, timeout: float = 10):
        """Quitting: cancel every job and give the running ones a moment to clean up."""
        self._stop_watching.set()
        with self._lock:
            self._jobs = [j for j in self._jobs if j.thread is not None]  # The waiting ones never start
            running = list(self._jobs)
        for job in running:
            job.cancel.set()
        deadline = time.monotonic() + timeout
        for job in running:
            job.thread.join(max(0.0, deadline - time.monotonic()))

    # --- plumbing ---

    def _start(self, game: Game, description: str, run, done: str, remote: bool = False, here: bool = True,
               slots=()) -> bool:
        """Runs it now if its slots are free, else once they are. False: the game has a job already."""
        with self._lock:
            if any(j.game.normalized_title == game.normalized_title for j in self._jobs):
                return False
            job = Job(game, description, slots=frozenset(slots), run=run, done=done, remote=remote, here=here)
            self._jobs.append(job)
        self.started.emit(job)
        self._dispatch()
        return True

    def _dispatch(self):
        """Starts every waiting job whose slots are free (in order: a waiting job keeps its slots from those
        after it); while a game runs, only those all on another machine."""
        ready, waiting = [], []
        with self._lock:
            taken: set[str] = set()
            for job in self._jobs:
                if job.thread is None:
                    if (job.here and self._paused) or job.slots & taken:
                        text = ("Waiting for the game to end" if job.here and self._paused else
                                f"Waiting for {', '.join(sorted(job.slots & taken))}")
                        if text != job.text:
                            job.text = text
                            log.info(f"{job.game.name}: {job.description}: {text}")
                            waiting.append(job)
                    else:
                        job.text = "Starting..."
                        job.thread = threading.Thread(target=self._run, args=(job,), name="StorageJob", daemon=True)
                        ready.append(job)
                taken |= job.slots
        for job in waiting:
            self._emit_progress(job)
        for job in ready:
            self._emit_progress(job)
            job.thread.start()

    def _run(self, job: Job):
        """A job's thread."""
        def on_progress(fraction, text):
            if job.cancel.paused:  # (What it said just before it stopped, or qBittorrent's torrents stopped)
                fraction, text = job.fraction if fraction is None else fraction, PAUSED
            job.fraction, job.text = fraction, text
            self._emit_progress(job)

        try:
            job.run(on_progress, job.cancel)
            ok, message = True, job.done
        except storage.Cancelled:
            ok, message = False, "Cancelled"
        except storage.JobError as e:
            ok, message = False, str(e)
        except Exception as e:  # Never leave the service stuck busy
            log.exception(f"{job.description} failed")
            ok, message = False, f"{type(e).__name__}: {e}"
        log.info(f"{job.game.name}: {job.description}: {message}")
        self._rescan()
        if job.remote:  # (What it has now came with the job's end: play.devices.remote())
            self._emit_devices_changed()
        with self._lock:
            if job in self._jobs:
                self._jobs.remove(job)
        self._emit_finished(job, ok, message)
        self._dispatch()  # Its slots are free: the jobs waiting for them start

    def _rescan(self):
        if self._rescan_drives is None:
            return
        try:
            self._rescan_drives()
        except Exception as e:
            log.warning(f"Rescan after storage job failed: {e}")

    def _emit_progress(self, job: Job):
        try:
            self.progress.emit(job)
        except RuntimeError:  # Service deleted (quitting)
            pass

    def _emit_finished(self, job: Job, ok: bool, message: str):
        try:
            self.finished.emit(job, ok, message)
        except RuntimeError:  # Service deleted (quitting)
            pass


def _folder_name(game: Game) -> str:
    """Install folder named after the games.tsv Game (what play.scan matches);
    no slashes in a folder name."""
    return game.name.replace("/", "-")
