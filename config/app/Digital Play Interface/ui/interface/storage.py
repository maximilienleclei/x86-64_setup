"""Storage jobs (install a Windows game / copy / move / delete any game), one at a time, here or
on another machine (play.devices: its Home or a drive, over SSH).

Runs play.storage operations in a daemon thread; progress and the result come
back as signals (queued to the main thread). A job keeps running when the
Storage dialog is closed; quitting the interface cancels it (a cancelled copy
or install removes what it wrote; a move never deletes an unverified original).
"""

import logging
import threading
from dataclasses import dataclass
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

import paths
from library import Game
from play import devices, launchers, proton_sync, qbittorrent, storage
from play.config import get_install_locations
from save import proton_drive

log = logging.getLogger("ui.interface.storage")


@dataclass
class Job:
    game: Game
    description: str  # "Copying to SATA_SSD_240GB"
    fraction: float | None = None
    text: str = ""


ONLINE_CHECK_S = 60  # How often the other machines are asked what they have


class StorageService(QObject):
    started = pyqtSignal(object)                # Job
    progress = pyqtSignal(object)               # Job (fraction/text updated)
    finished = pyqtSignal(object, bool, str)    # Job, success, message
    # The other machines: one came online or went, or said what it has (play.devices)
    devices_changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.job: Job | None = None
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._rescan_drives = None
        self._watcher: threading.Thread | None = None  # Watches the other machines (watch_devices())
        self._stop_watching = threading.Event()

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
    def busy_title(self) -> str | None:
        return self.job.game.normalized_title if self.job else None

    # --- jobs ---

    def torrent_install(self, game: Game, loc: storage.Location) -> bool:
        """A game whose Source is a torrent: this machine's qBittorrent downloads it (with the torrents it
        goes with) into the place, then seeds it."""
        hashes = qbittorrent.group(game.torrent_hash)
        return self._start(game, f"Downloading to {loc.name}", lambda p, c: qbittorrent.download(hashes, loc.path, p, c),
                           done=f"Downloaded to {loc.name}")

    def remote_torrent(self, game: Game, loc: "devices.RemoteLocation") -> bool:
        """The same with that machine's qBittorrent."""
        args = ["torrent", str(loc.path), *qbittorrent.group(game.torrent_hash)]
        return self._start(game, f"Downloading on {loc.name}", lambda p, c: devices.remote(loc.host, args, p, c),
                           done=f"Downloaded on {loc.name}", remote=True)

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
        return self._start(game, f"Downloading to {loc.name}", run, done=f"Downloaded to {loc.name}")

    def launcher_install(self, game: Game, loc: storage.Location) -> bool:
        """A game that comes with its publisher's launcher (play/launchers.py): its folder there, and the
        launcher opened to install it into that folder."""
        launcher = launchers.of(game.source)
        dest = loc.path / _folder_name(game)
        return self._start(game, f"Opening the {launcher.name}",
                           lambda p, c: launchers.install(launcher, dest, p, c),
                           done=f"{launcher.name} downloads {game.name} into {dest}" if launcher.downloads_itself else
                                f"In {launcher.name}, install {game.name} into "
                                f"{launchers.install_folder(launcher, game.name, dest)} (open already: close it first)")

    def proton_download(self, game: Game, path: Path) -> bool:
        """A cloud-only Proton Drive game (play.proton_sync): synced to this machine again."""
        return self._start(game, "Downloading from Proton Drive",
                           lambda p, c: proton_sync.download(path, p, c), done="Downloaded from Proton Drive")

    def proton_download_to(self, game: Game, path: Path, loc: storage.Location) -> bool:
        """A cloud-only Proton Drive game straight onto another drive (a plain copy there)."""
        return self._start(game, f"Downloading to {loc.name}",
                           lambda p, c: proton_sync.download_to(path, loc, p, c), done=f"Downloaded to {loc.name}")

    def unsync(self, game: Game, path: Path) -> bool:
        """A game in Proton Drive: off this machine, still in Proton Drive (and on the others)."""
        return self._start(game, "Unsyncing", lambda p, c: proton_sync.unsync(path, p, c),
                           done="Unsynced: still in Proton Drive")

    def copy(self, game: Game, src: Path, loc: storage.Location) -> bool:
        return self._start(game, f"Copying to {loc.name}",
                           lambda p, c: storage.copy(src, loc, p, c), done=f"Copied to {loc.name}")

    def move(self, game: Game, src: Path, loc: storage.Location) -> bool:
        def run(p, c):
            dest = storage.move(src, loc, p, c)
            storage.relocate_configs(src, dest)  # Launch config follows the game
            qbittorrent.record_move(src, dest)  # Its torrent, if any, follows it
            return dest
        return self._start(game, f"Moving to {loc.name}", run, done=f"Moved to {loc.name}")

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
        return self._start(game, f"Deleting from {where}", run, done=f"Deleted from {where}")

    def remove(self, game: Game, loc: storage.Location, copy: Path) -> bool:
        """Delete pressed on a game's copy, wherever it is: one Proton Drive has is only taken off that machine
        (deleting it would delete it everywhere); a game a machine added to its Home (today's layout: never
        uploaded) is deleted as on any drive. Another machine's Home is judged by where the game is in Proton
        Drive: the same path in the library here."""
        remote = isinstance(loc, devices.RemoteLocation)
        twin = paths.CLOUD_CONTENT / copy.parent.name / copy.name if remote else copy
        unsync = loc.storage in ("proton", "remote") and _in_cloud(twin)
        if remote:
            return self.remote_remove(game, loc, copy, unsync=unsync)
        return self.unsync(game, copy) if unsync else self.delete(game, copy)

    # --- jobs on another machine (its Home or a drive) ---

    def remote_download(self, game: Game, loc: "devices.RemoteLocation", cloud: Path) -> bool:
        """A game in Proton Drive kept on that machine (downloaded there by its own Proton Drive): its Home only."""
        there = devices.REMOTE_HOME / proton_drive.rel(cloud)
        return self._start(game, f"Downloading on {loc.name}", lambda p, c: devices.remote(
            loc.host, ["download", str(there)], p, c), done=f"Downloaded on {loc.name}", remote=True)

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
        return self._start(game, f"Downloading on {loc.name}", run, done=f"Downloaded on {loc.name}", remote=True)

    def copy_to_device(self, game: Game, src: Path, loc: "devices.RemoteLocation") -> bool:
        return self._start(game, f"Copying to {loc.name}", lambda p, c: devices.copy_to(src, loc, p, c),
                           done=f"Copied to {loc.name}", remote=True)

    def copy_from_device(self, game: Game, src: "devices.RemoteLocation", name: str, loc: storage.Location) -> bool:
        return self._start(game, f"Copying from {src.name}", lambda p, c: devices.copy_from(src, name, loc, p, c),
                           done=f"Copied to {loc.name}")

    def remote_remove(self, game: Game, loc: "devices.RemoteLocation", path: Path, unsync: bool) -> bool:
        """Off that machine: unsynced (a game Proton Drive has stays in it), else deleted."""
        action = "unsync" if unsync else "delete"
        verb = "Unsyncing" if unsync else "Deleting"
        return self._start(game, f"{verb} from {loc.name}", lambda p, c: devices.remote(
            loc.host, [action, str(path)], p, c), done=f"{'Unsynced' if unsync else 'Deleted'} from {loc.name}",
            remote=True)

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
                           remote=src_remote or dest_remote)

    def cancel(self):
        self._cancel.set()

    def shutdown(self, timeout: float = 10):
        """Quitting: cancel the job and give it a moment to clean up."""
        self._stop_watching.set()
        if self._thread and self._thread.is_alive():
            self._cancel.set()
            self._thread.join(timeout)

    # --- plumbing ---

    def _start(self, game: Game, description: str, run, done: str, remote: bool = False) -> bool:
        """remote: a job on another machine (what it has now is said by the job, devices_changed)."""
        if self.job is not None:
            return False
        job = Job(game, description, text="Starting...")
        self.job = job
        self._cancel = threading.Event()
        cancel = self._cancel

        def on_progress(fraction, text):
            job.fraction, job.text = fraction, text
            self.progress.emit(job)

        def target():
            try:
                run(on_progress, cancel)
                ok, message = True, done
            except storage.Cancelled:
                ok, message = False, "Cancelled"
            except storage.JobError as e:
                ok, message = False, str(e)
            except Exception as e:  # Never leave the service stuck busy
                log.exception(f"{description} failed")
                ok, message = False, f"{type(e).__name__}: {e}"
            log.info(f"{game.name}: {description}: {message}")
            self._rescan()
            if remote:  # (What it has now came with the job's end: play.devices.remote())
                self._emit_devices_changed()
            self._finish(job, ok, message)

        self._thread = threading.Thread(target=target, name="StorageJob", daemon=True)
        self.started.emit(job)
        self._thread.start()
        return True

    def _rescan(self):
        if self._rescan_drives is None:
            return
        try:
            self._rescan_drives()
        except Exception as e:
            log.warning(f"Rescan after storage job failed: {e}")

    def _finish(self, job: Job, ok: bool, message: str):
        try:
            self.job = None
            self.finished.emit(job, ok, message)
        except RuntimeError:  # Service deleted (quitting)
            pass


def _in_cloud(copy: Path) -> bool:
    """Whether Proton Drive has this copy (else it is this machine's own); unknown: taken as in it (only
    unsynced then, never deleted)."""
    try:
        return proton_drive.in_cloud(proton_drive.rel(copy))
    except proton_drive.ProtonDriveError:
        return True


def _folder_name(game: Game) -> str:
    """Install folder named after the games.tsv Game (what play.scan matches);
    no slashes in a folder name."""
    return game.name.replace("/", "-")
