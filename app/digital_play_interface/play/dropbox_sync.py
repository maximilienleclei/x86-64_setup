"""Games in the Dropbox content folder (paths.DROPBOX_CONTENT) and this machine's
selective sync, through the Dropbox daemon (save.dropbox.command).

Each machine picks which Dropbox folders and files it keeps. A game (folder or ROM
file) excluded here is in Dropbox but not on this machine: "cloud-only". Either it
is excluded by itself, or its whole platform folder is (all of PlayStation): then
what's in it is only known from the Dropbox web API (play.storage.dropbox_api,
files.metadata.read), listed in the background (listings(), cached LISTING_TTL_S).

download() brings one game here. Excluded by itself: it's included again. Inside an
excluded platform folder: the folder is included and every other game in it excluded
the moment Dropbox knows of them (it refuses to exclude what's inside a folder it
doesn't sync: "unrecognized"), so only this game stays; small ROMs of the others may
land for a moment before Dropbox removes them. From then on, games added to that
platform elsewhere come here too, until unsync() of its last game here excludes the
whole platform folder again.

unsync() excludes a game: Dropbox removes the local copy; it stays in Dropbox and
on the other machines.

Standard library only (no Qt); blocking: off the UI thread.
"""

import json
import logging
import os
import re
import threading
import time
from pathlib import Path

import paths
from play import scan, storage
from play.storage import Cancelled, JobError, Progress, folder_size, format_size
from save import dropbox

log = logging.getLogger("play.dropbox_sync")

POLL_S = 1
STABLE_POLLS = 3          # "Up to date" with the same size this many polls running: downloaded
RECOGNIZE_TIMEOUT_S = 60  # For Dropbox to know a just-included platform folder's games
LISTING_TTL_S = 30 * 60   # A platform folder's web API listing is asked again after this

_cloud_only: dict[str, Path] = {}  # normalized_title -> its excluded folder or file (set_cloud_only)
_listings: dict[Path, tuple[float, list[str]]] = {}  # Excluded platform folder -> (time.monotonic(), names)
_FILE_SUFFIX = re.compile(r"\.(?=[^.\s]*[A-Za-z])[A-Za-z0-9]{1,5}$")  # ".nes", ".3ds", not ".2" nor ". Mario"


def _game_name(name: str) -> str:
    """As play.scan names a game: a ROM file without its extension (an excluded path
    isn't here to tell a file from a folder: an extension-like ending is taken off)."""
    return name[:-len(m.group())] if (m := _FILE_SUFFIX.search(name)) else name


def cloud_path_of(path: Path) -> str:
    """The web API's path of a local Dropbox path."""
    return "/" + str(path.relative_to(paths.DROPBOX_ROOT))


def _ignore_set() -> set[Path] | None:
    try:
        return {Path(p) for p in dropbox.command("get_ignore_set").get("ignore_set", []) if p}
    except dropbox.DropboxError as e:
        log.info(f"No selective sync list: {e}")
        return None


def excluded_entries(content: Path | None = None) -> tuple[list[tuple[str, str, str]] | None, list[Path]]:
    """The games excluded here, as play.scan lists games: (platform, name, path); None:
    Dropbox didn't answer. Then the excluded platform folders whose listing is missing
    or old (fetch them with listings(), then call this again)."""
    content = content or paths.DROPBOX_CONTENT
    excluded = _ignore_set()
    if excluded is None:
        return None, []
    entries, stale = [], []
    for path in sorted(excluded):
        if path.parent == content and (platform := scan._platform_of(path.name)):
            # A whole platform folder: its games as the web API last listed them
            listed = _listings.get(path)
            if listed is None or time.monotonic() - listed[0] > LISTING_TTL_S:
                stale.append(path)
            for name in listed[1] if listed else []:
                entries.append((platform, _game_name(name), str(path / name)))
        elif path.parent.parent == content and (platform := scan._platform_of(path.parent.name)) \
                and path.parent not in excluded:
            entries.append((platform, _game_name(path.name), str(path)))
    return entries, stale


def _list_folder(folder: Path) -> list[str]:
    """Names in a Dropbox folder, from the web API (raises OSError, ValueError, KeyError)."""
    answer = storage.dropbox_api("files/list_folder", {"path": cloud_path_of(folder), "limit": 2000})
    names = [e["name"] for e in answer["entries"]]
    while answer.get("has_more"):
        answer = storage.dropbox_api("files/list_folder/continue", {"cursor": answer["cursor"]})
        names += [e["name"] for e in answer["entries"]]
    return names


def listings(folders: list[Path]):
    """List these (excluded) platform folders through the web API (slow: network). One
    that can't be listed (no network, no credentials) is tried again after LISTING_TTL_S."""
    for folder in folders:
        try:
            names = _list_folder(folder)
        except (OSError, ValueError, KeyError) as e:
            log.warning(f"Can't list {folder} in Dropbox: {e}")
            names = _listings.get(folder, (0, []))[1]
        _listings[folder] = (time.monotonic(), names)


SIZE_TTL_S = 7 * 24 * 3600  # A game's size in Dropbox is asked again after this
SIZES_FILE = paths.CACHE_DIR / "dropbox_sizes.json"  # Kept across restarts: a big folder takes ~1 min to measure
_sizes: dict[Path, tuple[int, float]] | None = None  # Cloud-only game -> (size in Dropbox, time.time() asked)
_sizes_lock = threading.Lock()


def _load_sizes() -> dict[Path, tuple[int, float]]:
    global _sizes
    with _sizes_lock:
        if _sizes is None:
            try:
                _sizes = {Path(k): (v[0], v[1]) for k, v in json.loads(SIZES_FILE.read_text()).items()}
            except (OSError, ValueError, TypeError, IndexError, AttributeError):
                _sizes = {}
        return _sizes


def _save_sizes():
    with _sizes_lock:
        data = {str(k): list(v) for k, v in (_sizes or {}).items()}
    try:
        SIZES_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = SIZES_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False))
        tmp.replace(SIZES_FILE)
    except OSError as e:
        log.warning(f"Can't keep Dropbox sizes: {e}")


def fetch_size(path: Path) -> int | None:
    """A cloud-only game's size in Dropbox, from the web API (network: off the UI thread):
    a file's own, a folder's files' summed (one recursive listing: a folder of many files
    takes up to a minute). None: couldn't ask."""
    try:
        meta = storage.dropbox_api("files/get_metadata", {"path": cloud_path_of(path)})
        if meta[".tag"] == "file":
            size = meta["size"]
        else:
            answer = storage.dropbox_api("files/list_folder", {"path": cloud_path_of(path), "recursive": True,
                                                               "limit": 2000})
            size = sum(e.get("size", 0) for e in answer["entries"])
            while answer.get("has_more"):
                answer = storage.dropbox_api("files/list_folder/continue", {"cursor": answer["cursor"]})
                size += sum(e.get("size", 0) for e in answer["entries"])
    except (OSError, ValueError, KeyError) as e:
        log.warning(f"Can't get the size of {path} in Dropbox: {e}")
        return None
    _load_sizes()[path] = (size, time.time())
    _save_sizes()
    return size


def cloud_size(path: Path) -> int | None:
    """fetch_size()'s last answer, even an old one (None: never asked, or couldn't)."""
    known = _load_sizes().get(path)
    return known[0] if known else None


def size_is_fresh(path: Path) -> bool:
    """Its size was asked less than SIZE_TTL_S ago (no need to ask again)."""
    known = _load_sizes().get(path)
    return known is not None and time.time() - known[1] < SIZE_TTL_S


def set_cloud_only(found: dict[str, list[tuple[str, str]]]):
    """found: play.scan.Matcher.match_all() of excluded_entries()."""
    global _cloud_only
    _cloud_only = {title: Path(locations[0][1]) for title, locations in found.items()}


def cloud_path(normalized_title: str) -> Path | None:
    """The game's folder or file in Dropbox if it isn't synced to this machine."""
    return _cloud_only.get(normalized_title)


def _command(name: str, path_list: list[Path]) -> dict[str, list[str]]:
    try:
        return dropbox.command(name, {"paths": [str(p) for p in path_list]})
    except dropbox.DropboxError as e:
        raise JobError(str(e))


def _set_excluded(path: Path, excluded: bool):
    """Dropbox answers which paths it took ("ignored" / "removed"), the others are
    "unrecognized" (what it doesn't know of, e.g. inside a folder it doesn't sync)."""
    reply = _command("ignore_set_add" if excluded else "ignore_set_remove", [path])
    if str(path) not in reply.get("ignored" if excluded else "removed", []):
        raise JobError(f"Dropbox doesn't know {path.name}")


def status(path: Path) -> str:
    """Dropbox's sync state of a path ("up to date", "syncing", ...; "" if unknown)."""
    try:
        return dropbox.command("icon_overlay_file_status", {"path": [str(path)]}).get("status", [""])[0]
    except dropbox.DropboxError:
        return ""


def _include_alone(path: Path, on_progress: Progress, cancel: threading.Event):
    """Include an excluded platform folder, keeping all but `path` out of it."""
    folder = path.parent
    on_progress(None, "Asking Dropbox what else is in it...")
    try:
        others = [folder / name for name in _list_folder(folder) if folder / name != path]
    except (OSError, ValueError, KeyError) as e:
        raise JobError(f"Can't list {folder.name} in Dropbox: {e}")
    _set_excluded(folder, False)
    # Dropbox only takes the games in it once it knows of them (a moment later)
    deadline = time.monotonic() + RECOGNIZE_TIMEOUT_S
    while others:
        accepted = {Path(p) for p in _command("ignore_set_add", others).get("ignored", []) if p}
        others = [p for p in others if p not in accepted]
        if not others:
            break
        if time.monotonic() > deadline:
            raise JobError(f"Dropbox didn't take {len(others)} other games of {folder.name} out: they sync here")
        if cancel.wait(0.1):
            _command("ignore_set_add", others)  # (What it takes now)
            raise Cancelled()


def download(path: Path, on_progress: Progress, cancel: threading.Event):
    """Sync a cloud-only game (folder or ROM file) to this machine; back when it's all
    there. Cancelled: excluded again (Dropbox removes what it downloaded)."""
    excluded = _ignore_set()
    if excluded is None:
        raise JobError("Dropbox isn't running")
    try:
        if path.parent in excluded:
            _include_alone(path, on_progress, cancel)
        else:
            _set_excluded(path, False)
        stable, last = 0, None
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
    """Exclude a game (folder or ROM file) from this machine (it stays in Dropbox); back
    once Dropbox has removed the local copy. The last game of its platform folder here:
    the whole folder is excluded again. Cancelled: included again."""
    _set_excluded(path, True)
    on_progress(None, "Removing the copy on this machine...")
    try:
        while os.path.lexists(path):
            if cancel.wait(POLL_S):
                raise Cancelled()
    except Cancelled:
        _set_excluded(path, False)
        raise
    folder = path.parent
    if folder.parent == paths.DROPBOX_CONTENT and not scan._list(folder):
        _set_excluded(folder, True)  # Nothing of it here: games added to it elsewhere stay out too
