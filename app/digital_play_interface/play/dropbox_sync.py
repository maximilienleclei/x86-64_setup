"""Games in the Dropbox content folder (paths.DROPBOX_CONTENT) and this machine's
selective sync, through the Dropbox daemon (save.dropbox.command).

Each machine picks which Dropbox folders it keeps. A game folder excluded here is
in Dropbox but not on this machine: "cloud-only". download() includes it again
(Dropbox downloads it); unsync() excludes it (Dropbox removes the local copy; the
game stays in Dropbox and on the other machines).

Only games excluded one by one are seen: a platform folder excluded as a whole
(all of PlayStation) hides its games, since listing what's in it needs the
Dropbox web API.

Standard library only (no Qt); blocking: off the UI thread.
"""

import logging
import threading
from pathlib import Path

import paths
from play import scan
from play.storage import Cancelled, JobError, Progress, folder_size, format_size
from save import dropbox

log = logging.getLogger("play.dropbox_sync")

POLL_S = 1
STABLE_POLLS = 3  # "Up to date" with the same size this many polls running: downloaded

_cloud_only: dict[str, Path] = {}  # normalized_title -> its excluded folder (set_cloud_only)


def excluded_entries(content: Path | None = None) -> list[tuple[str, str, str]] | None:
    """The game folders excluded here, as play.scan lists games: (platform, name,
    path). None: Dropbox didn't answer."""
    content = content or paths.DROPBOX_CONTENT
    try:
        excluded = {Path(p) for p in dropbox.command("get_ignore_set").get("ignore_set", [])}
    except dropbox.DropboxError as e:
        log.info(f"No selective sync list: {e}")
        return None
    entries = []
    for path in sorted(excluded):
        platform = scan._platform_of(path.parent.name)
        # A game in a platform folder that is itself here
        if path.parent.parent == content and platform and path.parent not in excluded:
            entries.append((platform, path.name, str(path)))
    return entries


def set_cloud_only(found: dict[str, list[tuple[str, str]]]):
    """found: play.scan.Matcher.match_all() of excluded_entries()."""
    global _cloud_only
    _cloud_only = {title: Path(locations[0][1]) for title, locations in found.items()}


def cloud_path(normalized_title: str) -> Path | None:
    """The game's folder in Dropbox if it isn't synced to this machine."""
    return _cloud_only.get(normalized_title)


def _set_excluded(path: Path, excluded: bool):
    try:
        dropbox.command("ignore_set_add" if excluded else "ignore_set_remove", {"paths": [str(path)]})
    except dropbox.DropboxError as e:
        raise JobError(str(e))


def status(path: Path) -> str:
    """Dropbox's sync state of a path ("up to date", "syncing", ...; "" if unknown)."""
    try:
        return dropbox.command("icon_overlay_file_status", {"path": [str(path)]}).get("status", [""])[0]
    except dropbox.DropboxError:
        return ""


def download(path: Path, on_progress: Progress, cancel: threading.Event):
    """Sync a cloud-only game folder to this machine; back when it's all there.
    Cancelled: excluded again (Dropbox removes what it downloaded)."""
    _set_excluded(path, False)
    stable, last = 0, None
    try:
        while True:
            if cancel.wait(POLL_S):
                raise Cancelled()
            if not path.exists():
                on_progress(None, "Waiting for Dropbox...")
                continue
            size = folder_size(path)
            on_progress(None, f"Downloading from Dropbox: {format_size(size)}")
            stable = stable + 1 if status(path) == "up to date" and size == last else 0
            last = size
            if stable >= STABLE_POLLS:
                return
    except Cancelled:
        on_progress(None, "Removing what was downloaded...")
        _set_excluded(path, True)
        raise


def unsync(path: Path, on_progress: Progress, cancel: threading.Event):
    """Exclude a game folder from this machine (it stays in Dropbox); back once
    Dropbox has removed the local copy. Cancelled: included again."""
    _set_excluded(path, True)
    on_progress(None, "Removing the copy on this machine...")
    try:
        while path.exists():
            if cancel.wait(POLL_S):
                raise Cancelled()
    except Cancelled:
        _set_excluded(path, False)
        raise
