"""Games in Proton Drive's content folder (paths.CLOUD_CONTENT). Proton Drive is a plain folder
synced both ways, and each game of the library is left out of every machine (hidden, as a
selective sync excludes a folder) unless this machine keeps it: x86-64_setup's selection includes
this machine's choices (paths.PROTON_DRIVE_CHOSEN, Choose files' too), which keeping and releasing
a game here update first. A
game is on this machine when it isn't hidden and is kept (pinned), by itself or through its platform
folder, or when it was made here: the client keeps what a machine makes (it never downloads what isn't kept),
online-only though the drive is, without a mark of its own (made_here()); keep_made_here() then marks it kept,
as the machine's choice (as A in its owner's words: a game added on a machine stays kept there). The others are
"cloud-only": not on disk, listed from the daemon's index (save/proton_drive.py, which knows the games without
what is in them), not counted as installed (local_games(), play.scan).

download() brings a game back (unhide) and keeps it, and waits until all its files are here.
unsync() leaves it out again (free, then hide): it stays in Proton Drive and on the other machines. download_to() copies a cloud-only game
onto another drive (kept here meanwhile), a plain copy there (later changes in Proton Drive don't
follow it).

Standard library only (no Qt); blocking: off the UI thread.
"""

import logging
import threading
from pathlib import Path

import paths
from play import scan, storage
from play.storage import Cancelled, JobError, Location, Progress, format_size
from save import proton_drive
from save.proton_drive import ProtonDriveError

log = logging.getLogger("play.proton_sync")

POLL_S = 2
_cloud_only: dict[str, Path] = {}  # normalized_title -> its folder or file (set_cloud_only)
SIZES = storage.SizeCache(paths.PROTON_SIZES)

Games = list[tuple[str, str, str]]


class _Entry:
    """A node of Proton Drive as play.scan lists folder entries (name, path, is_dir())."""

    def __init__(self, folder: Path, name: str, is_dir: bool):
        self.name, self.path, self._is_dir = name, str(folder / name), is_dir

    def is_dir(self) -> bool:
        return self._is_dir


def _kept_here(path: Path, flags: dict[str, bool], hidden: set[str]) -> bool:
    relative = proton_drive.rel(path)
    return not proton_drive.is_hidden(relative, hidden) and proton_drive.kept(relative, flags)


def _state() -> tuple[dict[str, bool], set[str]]:
    return proton_drive.pin_flags(), proton_drive.hidden()


def made_here(path: Path, flags: dict[str, bool], hidden: set[str]) -> bool:
    """A game made on this machine (put in its library, then uploaded): its files are here though nothing kept it.
    The client never downloads what isn't kept, and a game kept then released has a mark of its own (online-only):
    on disk, shown, and no mark of its own is what this machine made, which the client keeps where it was made."""
    relative = proton_drive.rel(path)
    return path.exists() and relative not in flags and not proton_drive.is_hidden(relative, hidden)


def here(path: Path, flags: dict[str, bool], hidden: set[str]) -> bool:
    """A game of the content folder is on this machine: one the cloud doesn't have (added here, never uploaded),
    one kept here, or one made here."""
    relative = proton_drive.rel(path)
    try:
        if not proton_drive.in_cloud(relative):
            return True
    except ProtonDriveError:
        return True  # Not in Proton Drive: on a drive of this machine
    return _kept_here(path, flags, hidden) or made_here(path, flags, hidden)


def split(games: Games) -> tuple[Games, Games] | None:
    """The content folder's games (scan_content()): those kept on this machine, the cloud-only
    ones. None: Proton Drive didn't answer."""
    try:
        flags, hidden = _state()
    except ProtonDriveError as e:
        log.info(f"No list of what's kept here: {e}")
        return None
    kept, cloud = [], []
    for game in games:
        (kept if here(Path(game[2]), flags, hidden) else cloud).append(game)
    return kept, cloud


_keeping: set[Path] = set()  # Games made here whose keeping was asked this session (asked once)


def keep_made_here(games: Games) -> list[Path]:
    """Mark the games made on this machine (made_here()) kept: in the machine's choices, and pinned (the client
    answers once it has checked they are all here). Asked once a session each; returns those asked now."""
    try:
        flags, hidden = _state()
    except ProtonDriveError:
        return []
    asked = []
    for game in games:
        path = Path(game[2])
        if path in _keeping or _kept_here(path, flags, hidden) or not made_here(path, flags, hidden):
            continue
        try:
            if not proton_drive.in_cloud(proton_drive.rel(path)):
                continue  # Not uploaded yet: kept by the client meanwhile, marked once it is
        except ProtonDriveError:
            continue
        _keeping.add(path)
        log.info(f"{path.name}: made on this machine, kept here")
        try:
            _keep(path, True, _Pinning(path))
        except JobError as e:
            log.warning(f"{path.name}: not marked kept: {e}")
        asked.append(path)
    return asked


def set_cloud_only(found: dict[str, list[tuple[str, str]]]):
    """found: play.scan.Matcher.match_all() of the cloud-only games."""
    global _cloud_only
    _cloud_only = {title: Path(locations[0][1]) for title, locations in found.items()}


def cloud_path(normalized_title: str) -> Path | None:
    """The game's folder or file in Proton Drive if it isn't kept on this machine."""
    return _cloud_only.get(normalized_title)


def fetch_size(path: Path) -> int | None:
    """A game's size in Proton Drive, left out (hidden) or not: Proton Drive's client lists it
    afresh and adds it up (play.size_sweep asks, once). Kept in SIZES. None: couldn't ask (never
    the index's sum, which knows nothing below a game left out: a size is kept for good), or
    nothing there yet (a game still being uploaded: asked again at the next sweep)."""
    try:
        size = proton_drive.remote_size(proton_drive.rel(path))
    except ProtonDriveError as e:
        log.warning(f"Can't get the size of {path} in Proton Drive: {e}")
        return None
    if size == 0:
        log.info(f"Nothing in Proton Drive for {path} yet: its size is asked again later")
        return None
    SIZES.set(str(path), size)
    return size


def cloud_size(path: Path) -> int | None:
    """Its size, as play.size_sweep found it (None: not yet)."""
    return SIZES.get(str(path))


def _progress(path: Path) -> tuple[int, int, bool]:
    """(bytes here, bytes in Proton Drive, is it all here) of a game: a file is here once it has
    its whole size (the client writes beside it, then puts it in place)."""
    total = here = 0
    complete = True
    for relative, size in proton_drive.files(proton_drive.rel(path)):
        total += size
        try:
            local = (paths.CLOUD_ROOT / relative).stat().st_size
        except OSError:
            local = None
        if local == size:
            here += size
        else:
            complete = False
    return here, total, complete and total > 0


def _keep(path: Path, keep: bool, pinning: "_Pinning | None" = None):
    """Bring a game back and keep it (unhide, pin), or leave it out again (free, hide). What counts is
    the client's state afterwards (it says some refusals by its text only). Kept: the pin is sent in the
    background (pinning), as the client answers it only once all of it is here."""
    relative = proton_drive.rel(path)
    # The machine's list first: applying the selection never undoes what is under way
    proton_drive.set_kept(relative, keep)
    try:
        if keep:
            proton_drive.unhide(relative)
            pinning.start()
            return
        proton_drive.free(relative)
        proton_drive.hide(relative)
        here = _kept_here(path, *_state())
    except ProtonDriveError as e:
        if keep:
            proton_drive.set_kept(relative, False)
        raise JobError(str(e))
    if here:
        raise JobError(f"Proton Drive didn't release {path.name}")


class _Pinning:
    """A game's pin, sent in a thread: the client answers it only once all of it is downloaded, which takes as long
    as that takes, and the download is followed meanwhile. A pin that didn't keep it takes it out of the machine's
    list again."""

    def __init__(self, path: Path):
        self.path = path
        self.error: JobError | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()

    def _run(self):
        relative = proton_drive.rel(self.path)
        try:
            proton_drive.pin(relative)
        except ProtonDriveError as e:
            # The answer may be what was lost (the client's CLI giving up on a long download), the pin not: what
            # the client keeps says which, and a game it keeps is followed until it is all here
            try:
                if _kept_here(self.path, *_state()):
                    log.info(f"{self.path.name}: the pin's answer was lost ({e}), the client keeps it: followed on")
                    return
            except ProtonDriveError:
                pass
            self.error = JobError(str(e))
        else:
            try:
                if not _kept_here(self.path, *_state()):
                    self.error = JobError(f"Proton Drive didn't keep {self.path.name}")
            except ProtonDriveError as e:
                self.error = JobError(str(e))
        if self.error is not None:
            proton_drive.set_kept(relative, False)

    def done(self) -> bool:
        """Answered; raises what went wrong."""
        if self._thread.is_alive():
            return False
        if self.error is not None:
            raise self.error
        return True

    def wait(self):
        self._thread.join()


def download(path: Path, on_progress: Progress, cancel: threading.Event):
    """Keep a cloud-only game (folder or ROM file) on this machine; back when it's all here and the client said so.
    Cancelled: released again."""
    on_progress(None, "Asking Proton Drive...")
    pinning = _Pinning(path)
    _keep(path, True, pinning)
    wait = POLL_S
    try:
        while True:
            answered = pinning.done()
            try:
                here, total, complete = _progress(path)
            except ProtonDriveError as e:
                if answered:
                    raise JobError(f"Can't follow the download: {e} (it goes on)")
                here, total, complete = 0, 0, False  # Followed again at the next look
            if answered and complete:
                return
            on_progress(here / total if total else None,
                        f"Downloading from Proton Drive: {format_size(here)} / {format_size(total)}")
            if cancel.wait(wait):
                raise Cancelled()
            wait = min(wait * 1.2, 20)
    except Cancelled:
        on_progress(None, "Removing what was downloaded...")
        _keep(path, False)
        # The free supersedes a pin still under way, which then answers; one that reached the client after it kept
        # the game again, which is released once more
        pinning.wait()
        try:
            kept_again = _kept_here(path, *_state())
        except ProtonDriveError as e:
            log.info(f"{path.name}: not looked at again once released: {e}")
            kept_again = False
        if kept_again:
            _keep(path, False)
        raise


def unsync(path: Path, on_progress: Progress, cancel: threading.Event):
    """Release a game (folder or ROM file) from this machine: it stays in Proton Drive."""
    on_progress(None, "Removing the copy on this machine...")
    try:
        flags, hidden = _state()
        own = flags.get(proton_drive.rel(path))
    except ProtonDriveError as e:
        raise JobError(str(e))
    if own is not True and _kept_here(path, flags, hidden):
        raise JobError(f"All of {path.parent.name} is kept here: release that folder in Proton Drive")
    _keep(path, False)


def download_to(path: Path, loc: Location, on_progress: Progress, cancel: threading.Event) -> Path:
    """Copy a cloud-only game onto another drive's location; returns where it is there. It is
    kept here while it's copied (it downloads first), and online-only again afterwards."""
    if not proton_drive.is_ready():
        raise JobError("Proton Drive isn't ready")
    download(path, on_progress, cancel)
    try:
        return storage.copy(path, loc, on_progress, cancel)
    finally:
        on_progress(None, "Removing the copy on this machine...")
        _keep(path, False)


def scan_content() -> Games:
    """The content folder's games, kept here or not, nothing if Proton Drive isn't ready: what is
    on disk, and from the index what isn't."""
    if not proton_drive.is_ready():
        return []
    games = {g[2]: g for g in scan.scan_root(paths.CLOUD_CONTENT)}
    content = proton_drive.rel(paths.CLOUD_CONTENT)
    try:
        for name, is_dir, _ in proton_drive.children(content):
            platform = scan._platform_of(name)
            if not (platform and is_dir):
                continue
            folder = paths.CLOUD_CONTENT / name
            entries = [_Entry(folder, child, child_is_dir)
                       for child, child_is_dir, _ in proton_drive.children(f"{content}/{name}")
                       if not child.startswith(".") and child not in scan._SKIP]
            for game in scan._game_entries(platform, entries):
                games.setdefault(game[2], game)
    except ProtonDriveError as e:
        log.info(f"Cloud-only games not listed: {e}")
    return list(games.values())
