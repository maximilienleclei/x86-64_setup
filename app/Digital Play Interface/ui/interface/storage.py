"""Storage jobs (install a Windows game / copy / move / delete any game), one at a time.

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

from library import Game
from play import proton_sync, qbittorrent, storage
from play.config import get_install_locations

log = logging.getLogger("ui.interface.storage")


@dataclass
class Job:
    game: Game
    description: str  # "Copying to SATA_SSD_240GB"
    fraction: float | None = None
    text: str = ""


class StorageService(QObject):
    started = pyqtSignal(object)                # Job
    progress = pyqtSignal(object)               # Job (fraction/text updated)
    finished = pyqtSignal(object, bool, str)    # Job, success, message

    def __init__(self, parent=None):
        super().__init__(parent)
        self.job: Job | None = None
        self._cancel = threading.Event()
        self._thread: threading.Thread | None = None
        self._rescan_drives = None

    def set_rescan(self, rescan):
        """rescan(): where every game is now, blocking (called from the job thread
        before `finished`, so the UI shows it straight away)."""
        self._rescan_drives = rescan

    @property
    def busy_title(self) -> str | None:
        return self.job.game.normalized_title if self.job else None

    # --- jobs ---

    def install(self, game: Game, loc: storage.Location) -> bool:
        """With the game's Steam account (games.tsv). Not logged in to it yet (no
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
            qbittorrent.record_delete(path, others)  # Its torrent, if it had this copy, takes one that's left
        loc = storage.location_of(path)
        where = loc.name if loc else str(path.parent)
        return self._start(game, f"Deleting from {where}", run, done=f"Deleted from {where}")

    def cancel(self):
        self._cancel.set()

    def shutdown(self, timeout: float = 10):
        """Quitting: cancel the job and give it a moment to clean up."""
        if self._thread and self._thread.is_alive():
            self._cancel.set()
            self._thread.join(timeout)

    # --- plumbing ---

    def _start(self, game: Game, description: str, run, done: str) -> bool:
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


def _folder_name(game: Game) -> str:
    """Install folder named after the games.tsv Game (what play.scan matches);
    no slashes in a folder name."""
    return game.name.replace("/", "-")
