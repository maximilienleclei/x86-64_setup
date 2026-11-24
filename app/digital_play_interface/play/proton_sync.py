"""Games in Proton Drive's content folder (paths.CLOUD_CONTENT). All of them are listed there
on every machine; a file downloads when it's opened. "On this machine" is what is kept offline
(pinned, `pdfs pin`): a game that isn't, by itself or through its platform folder, is "cloud-only"
and isn't counted as installed (local_games(), play.scan).

download() pins a game and waits until all its files are here. unsync() unpins it: it stays in
Proton Drive and on the other machines. download_to() copies a cloud-only game onto another
drive, a plain copy there (later changes in Proton Drive don't follow it).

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
SIZES = storage.SizeCache(paths.CACHE_DIR / "proton_sizes.json")


def pinned() -> set[Path] | None:
    """What is kept on this machine (None: Proton Drive didn't answer)."""
    try:
        return {paths.CLOUD_ROOT / p["path"] for p in proton_drive.query("pins")["pins"]}
    except (ProtonDriveError, KeyError, TypeError) as e:
        log.info(f"No list of what's kept here: {e}")
        return None


def _is_kept(path: Path, pins: set[Path]) -> bool:
    return path in pins or any(parent in pins for parent in path.parents)


Games = list[tuple[str, str, str]]


def split(games: Games) -> tuple[Games, Games] | None:
    """The content folder's games (play.scan.scan_root): those kept on this machine, the
    cloud-only ones. None: Proton Drive didn't answer."""
    pins = pinned()
    if pins is None:
        return None
    kept, cloud = [], []
    for game in games:
        (kept if _is_kept(Path(game[2]), pins) else cloud).append(game)
    return kept, cloud


def set_cloud_only(found: dict[str, list[tuple[str, str]]]):
    """found: play.scan.Matcher.match_all() of the cloud-only games."""
    global _cloud_only
    _cloud_only = {title: Path(locations[0][1]) for title, locations in found.items()}


def cloud_path(normalized_title: str) -> Path | None:
    """The game's folder or file in Proton Drive if it isn't kept on this machine."""
    return _cloud_only.get(normalized_title)


def fetch_size(path: Path) -> int | None:
    """A cloud-only game's size: a file's own, a folder's as Proton adds it up (its encrypted
    bytes: a little more). None: couldn't ask."""
    try:
        size = proton_drive.query("du", str(path))["size"] if path.is_dir() else path.stat().st_size
    except (ProtonDriveError, OSError, KeyError) as e:
        log.warning(f"Can't get the size of {path} in Proton Drive: {e}")
        return None
    SIZES.set(str(path), size)
    return size


def cloud_size(path: Path) -> int | None:
    """fetch_size()'s last answer, even an old one (None: never asked, or couldn't)."""
    return SIZES.get(str(path))


def size_is_fresh(path: Path) -> bool:
    """Its size was asked less than a week ago (no need to ask again)."""
    return SIZES.fresh(str(path))


def _files(path: Path) -> list[tuple[int, bool]]:
    """(size, is it all here) of a file or of every file under a folder."""
    if not path.is_dir():
        entries = proton_drive.query("ls", str(path.parent))["entries"]
        return [(e["size"], e["cached"]) for e in entries if e["name"] == path.name]
    out, folders = [], [path]
    while folders:
        folder = folders.pop()
        for e in proton_drive.query("ls", str(folder))["entries"]:
            if e["is_dir"]:
                folders.append(folder / e["name"])
            else:
                out.append((e["size"], e["cached"]))
    return out


def _pin(path: Path, pin: bool):
    """pdfs says it can't by its text too: what counts is the list afterwards."""
    try:
        proton_drive.pdfs("pin" if pin else "unpin", str(path), timeout=300)
    except ProtonDriveError as e:
        raise JobError(str(e))
    pins = pinned()
    if pins is None or (path in pins) != pin:
        raise JobError(f"Proton Drive didn't {'keep' if pin else 'release'} {path.name}")


def download(path: Path, on_progress: Progress, cancel: threading.Event):
    """Keep a cloud-only game (folder or ROM file) on this machine; back when it's all here.
    Cancelled: released again."""
    on_progress(None, "Asking Proton Drive...")
    _pin(path, True)
    wait = POLL_S
    try:
        while True:
            try:
                files = _files(path)
            except (ProtonDriveError, OSError, KeyError) as e:
                raise JobError(f"Can't follow the download: {e} (it goes on)")
            total, here = sum(s for s, _ in files), sum(s for s, cached in files if cached)
            if files and all(cached or not size for size, cached in files):
                return
            on_progress(here / total if total else None,
                        f"Downloading from Proton Drive: {format_size(here)} / {format_size(total)}")
            # (A game of many folders takes long to look through)
            if cancel.wait(wait):
                raise Cancelled()
            wait = min(wait * 1.2, 20)
    except Cancelled:
        on_progress(None, "Removing what was downloaded...")
        _pin(path, False)
        raise


def unsync(path: Path, on_progress: Progress, cancel: threading.Event):
    """Release a game (folder or ROM file) from this machine: it stays in Proton Drive."""
    on_progress(None, "Removing the copy on this machine...")
    pins = pinned()
    if pins is not None and path not in pins and _is_kept(path, pins):
        raise JobError(f"All of {path.parent.name} is kept here: release that folder in Proton Drive")
    _pin(path, False)


def download_to(path: Path, loc: Location, on_progress: Progress, cancel: threading.Event) -> Path:
    """Copy a cloud-only game onto another drive's location; returns where it is there."""
    if not proton_drive.is_mounted():
        raise JobError("Proton Drive isn't mounted")
    return storage.copy(path, loc, on_progress, cancel)


def scan_content() -> Games:
    """The content folder's games, nothing if Proton Drive isn't mounted."""
    return scan.scan_root(paths.CLOUD_CONTENT) if proton_drive.is_mounted() else []
