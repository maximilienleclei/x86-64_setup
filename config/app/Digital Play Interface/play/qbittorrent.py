"""qBittorrent: a game's download with it (download()), and notes when a game moves.

Download. A game whose sources.tsv Source is a torrent's infohash (Game.torrent_hash) is downloaded
by the qBittorrent of the machine it goes to, which then seeds it. Each torrent is laid out (names,
folders, skipped files) as in the qBittorrent that has it already (the desktop's): on that machine
the torrent is pointed at the place and started; on another, its <hash>.torrent and <hash>.fastresume
are ported into its qBittorrent (paths.QBITTORRENT_STATE/<host>/: read over SSH from the machine that
has them, else from Proton Drive), qBittorrent closed while they go in and started again. Never what
is in zZzZz/ (extras, other games of a pack). A torrent whose files are platform folders ("19711101
Arcade/dkong.zip": the MAME packs) is saved in the folder that holds the platform folders, any other
in the platform folder. Torrents downloaded together: paths.TORRENT_GROUPS (both MAME packs). While
it downloads, qBittorrent keeps the files in a hidden folder there (its download path) and moves them
into place once complete: a half-downloaded game never shows as installed. It gets every file of the
torrent but those in zZzZz/, whatever was wanted before (a torrent whose files were deleted wants none);
its size (Download shows it): SIZES, found once by play.size_sweep (fetch_sizes()). Blocking: worker threads.

Deleted. The last copy of a torrent game on a machine deleted (forget()): the torrent's files there are no
longer wanted; one left with nothing wanted is kept, stopped, on the desktop (KEEPS_TORRENTS: to download
again), removed from another machine's qBittorrent. A copy left on the machine: its torrent takes it (notes).

Notes. One JSON file per move ({"src": ..., "dest": ...}) in ~/app/qBittorrent/moves/:
this machine's qBittorrent (each machine has its own torrents) is pointed at the
new place as soon as it runs (x86-64_setup's config/app/qBittorrent/follow_moves.py),
and the note deleted. Every move gets a note: only qBittorrent knows whether a
torrent had files there.
"""

import io
import json
import logging
import os
import shlex
import shutil
import socket
import subprocess
import tarfile
import threading
import time
import http.cookiejar
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import paths
from play import bencode, scan, storage
from play.storage import Cancelled, JobError, Progress, format_size

log = logging.getLogger("play.qbittorrent")


def record_move(src: Path, dest: Path, moves: Path | None = None) -> Path | None:
    """Write the note (None if it couldn't be: the move itself is done all the same). moves: paths.QBITTORRENT_MOVES."""
    moves = moves or paths.QBITTORRENT_MOVES
    name = f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**9:09d}-{socket.gethostname()}.json"
    try:
        moves.mkdir(parents=True, exist_ok=True)
        hidden = moves / f".{name}"  # Complete before it shows: follow_moves.py reads *.json
        hidden.write_text(json.dumps({"src": str(src), "dest": str(dest)}, ensure_ascii=False))
        note = moves / name
        os.rename(hidden, note)
        return note
    except OSError as e:
        log.warning(f"No note for qBittorrent of the move {src} -> {dest}: {e}")
        return None


def record_delete(path: Path, remaining: list[Path], moves: Path | None = None) -> Path | None:
    """A copy of a game was deleted: a torrent that had it takes a copy that is left (the
    first listed), so it never misses its files; a torrent on another copy stays where it is
    (follow_moves.py finds no torrent in the deleted copy). A note like a move's; nothing to
    note when no copy is left."""
    if not remaining:
        return None
    return record_move(path, remaining[0], moves)


# --- Download ---

WEBUI = "http://127.0.0.1:8085"  # x86-64_setup's qBittorrent (this machine only)
START_WAIT = 180  # Its launcher waits for Proton Drive first
POLL_S = 2
EXTRAS = "zZzZz"
# States a torrent is still busy in (finished or not)
_BUSY = ("moving", "checkingUP", "checkingDL", "checkingResumeData", "metaDL", "forcedMetaDL", "allocating")
_FAILED = ("error", "missingFiles")
_DOWNLOADING = ("downloading", "stalledDL", "forcedDL")
# A torrent that gets nothing is announced again after this long, then after twice as long each time (trackers
# ban who asks too often): qBittorrent just started may look for peers before it has joined the DHT, and only
# looks again minutes later
REANNOUNCE_S = 20
REANNOUNCE_MAX_S = 900


class Client:
    """qBittorrent's web interface, logged in (once: repeated refused logins get 127.0.0.1 banned)."""

    def __init__(self, password: str):
        cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookies))
        self.call("auth/login", username="admin", password=password)
        # Logged in: a session cookie (the answer is "Ok." before qBittorrent 5.3, nothing since)
        if not any(c.name.startswith("QBT_SID") or c.name == "SID" for c in cookies):
            raise JobError("qBittorrent refused the login")

    def call(self, route: str, post: bool = False, **fields) -> str:
        """route: the API's ("torrents/info"); fields: its parameters (some named path). post: an action
        without parameters (one with them is a POST anyway; qBittorrent refuses an action as a GET)."""
        data = urllib.parse.urlencode(fields).encode() if fields or post else None
        request = urllib.request.Request(f"{WEBUI}/api/v2/{route}", data, {"Referer": WEBUI})
        with self.opener.open(request, timeout=30) as response:
            return response.read().decode()

    def json(self, route: str, **fields):
        return json.loads(self.call(route, **fields) or "null")

    def torrents(self, hashes: list[str]) -> dict[str, dict]:
        return {t["hash"]: t for t in self.json("torrents/info", hashes="|".join(hashes))}


def connect() -> Client | None:
    """This machine's qBittorrent if it runs (None: it doesn't answer)."""
    try:
        password = paths.QBITTORRENT_PASSWORD.read_text().strip()
    except OSError:
        return None
    try:
        return Client(password)
    except (OSError, urllib.error.URLError):
        return None


def start(on_progress: Progress, cancel: threading.Event) -> Client:
    """Start qBittorrent (its launcher, in the user's session: systemd-run) unless it runs; back once it answers."""
    client = connect()
    if client is not None:
        return client
    on_progress(None, "Starting qBittorrent...")
    try:
        subprocess.run(["systemd-run", "--user", "--collect", "--quiet", paths.QBITTORRENT_LAUNCHER],
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=30, check=True)
    except (OSError, subprocess.SubprocessError) as e:
        raise JobError(f"Couldn't start qBittorrent: {e}")
    end = time.monotonic() + START_WAIT
    while time.monotonic() < end:
        if cancel.wait(POLL_S):
            raise Cancelled()
        client = connect()
        if client is not None:
            return client
    raise JobError("qBittorrent didn't start")


def _running() -> bool:
    return subprocess.run(["pgrep", "-x", "qbittorrent"], capture_output=True).returncode == 0


def shutdown(client: Client, on_progress: Progress, cancel: threading.Event):
    """Close qBittorrent (it saves every torrent first); back once it's gone."""
    on_progress(None, "Closing qBittorrent...")
    try:
        client.call("app/shutdown", post=True)
    except urllib.error.HTTPError as e:
        raise JobError(f"qBittorrent refused to close: {e}")
    except (OSError, urllib.error.URLError):
        pass  # (It may close before it answers)
    end = time.monotonic() + 60
    while _running():
        if time.monotonic() > end:
            raise JobError("qBittorrent didn't close")
        if cancel.wait(1):
            raise Cancelled()


_groups: tuple[float, list] | None = None  # (The file's mtime, its groups): read again when it changes


def _read_groups(groups_file: Path) -> list:
    global _groups
    try:
        mtime = groups_file.stat().st_mtime
    except OSError:
        return []
    if _groups is None or _groups[0] != mtime or groups_file != paths.TORRENT_GROUPS:
        try:
            groups = json.loads(groups_file.read_text())
        except (OSError, ValueError):
            groups = []
        if groups_file != paths.TORRENT_GROUPS:
            return groups
        _groups = (mtime, groups)
    return _groups[1]


def group(torrent_hash: str, groups_file: Path | None = None) -> list[str]:
    """The torrents downloaded with this one (paths.TORRENT_GROUPS), itself first."""
    for hashes in _read_groups(groups_file or paths.TORRENT_GROUPS):
        hashes = [h.lower() for h in hashes]
        if torrent_hash in hashes:
            return [torrent_hash] + [h for h in hashes if h != torrent_hash]
    return [torrent_hash]


def _is_extra(name: str) -> bool:
    return name.split("/", 1)[0] == EXTRAS or f"/{EXTRAS}/" in name


def is_pack(names: list[str]) -> bool:
    """Its files (but extras) are in platform folders ("19711101 Arcade/dkong.zip"): saved in the folder
    that holds the platform folders."""
    kept = [n for n in names if n and not _is_extra(n)]
    return bool(kept) and all(scan._platform_of(n.split("/", 1)[0]) and "/" in n for n in kept)


def save_path(platform_folder: Path, names: list[str]) -> Path:
    """Where a torrent with these files is saved for a place's platform folder."""
    if not is_pack(names):
        return platform_folder
    if not scan._platform_of(platform_folder.name):
        raise JobError(f"{platform_folder} holds no platform folders: a pack can't go there")
    return platform_folder.parent


def hidden_folder(save: Path, torrent_hash: str) -> Path:
    """Where qBittorrent keeps a torrent's files until they're complete."""
    return storage.partial_path(save / f"qBittorrent {torrent_hash[:8]}")


def ported(resume: dict, files: list[tuple[str, int, bool]], save: Path, download: Path, keep_stats: bool = False) -> dict:
    """A fastresume for a download into save: downloaded first in download, started, with nothing of what was
    downloaded before (it downloads, checking what is there), every file wanted but the extras (whatever was
    wanted before: a torrent whose files were deleted has none). files: names(). keep_stats: this machine's
    own (its upload counts stay; another machine's start from nothing)."""
    d = dict(resume)
    for key in (b"pieces", b"unfinished", b"piece_priority", b"peers", b"peers6", b"banned_peers", b"banned_peers6",
                b"verified"):
        d.pop(key, None)
    d[b"qBt-savePath"] = str(save).encode()
    d[b"qBt-downloadPath"] = b"" if download == save else str(download).encode()  # (The same: none)
    d[b"save_path"] = str(download).encode()  # (libtorrent's: where the files are now)
    d[b"paused"], d[b"auto_managed"], d[b"seed_mode"] = 0, 1, 0
    for key in (b"completed_time", b"finished_time", b"seeding_time", b"active_time", b"total_downloaded",
                b"total_uploaded", b"last_download", b"last_upload", b"last_seen_complete"):
        if key in d and not (keep_stats and key in (b"total_downloaded", b"total_uploaded", b"active_time")):
            d[key] = 0
    before = list(d.get(b"file_priority") or [])
    d[b"file_priority"] = [0 if pad or _is_extra(name) else max(1, before[i] if i < len(before) else 1)
                           for i, (name, _, pad) in enumerate(files)]
    return d


def _mapped_names(resume: dict) -> list[str]:
    return [n.decode("utf-8", "replace") for n in resume.get(b"mapped_files") or []]


# --- Deleted ---

# The one machine whose qBittorrent keeps torrents (the layouts the others port; it seeds): a download elsewhere
# removes its torrent once complete; a deleted game's torrent is emptied here, removed elsewhere
KEEPS_TORRENTS = "desktop"


def forget(path: Path):
    """The last copy of a game on this machine deleted (path: its folder or file): the files a torrent had there
    are no longer wanted; a torrent left with nothing wanted is stopped (the desktop: kept, emptied, to
    download again) or removed (another machine). Through qBittorrent if it runs, else in its BT_backup.
    Blocking: a job's thread. Never fails the delete."""
    try:
        client = connect()
        if client is not None:
            _forget_live(client, path)
        else:
            _forget_saved(path)
    except (OSError, urllib.error.URLError, bencode.BencodeError, ValueError, KeyError) as e:
        log.warning(f"qBittorrent not told of the deleted {path}: {e}")


def _inside(file: Path, path: Path) -> bool:
    return file == path or file.is_relative_to(path)


def _forget_live(client: Client, path: Path):
    keep = storage.this_host() == KEEPS_TORRENTS
    for t in client.json("torrents/info"):
        save = Path(t["save_path"])
        if not (_inside(path, save) or _inside(save, path)):
            continue
        files = client.json("torrents/files", hash=t["hash"])
        gone = [f["index"] for f in files if _inside(save / f["name"], path)]
        if not gone:
            continue
        log.info(f"qBittorrent: {t['name']}: {len(gone)} file(s) deleted with {path.name}")
        client.call("torrents/filePrio", hash=t["hash"], id="|".join(map(str, gone)), priority="0")
        if any(f["priority"] > 0 and f["index"] not in gone and not _is_extra(f["name"]) for f in files):
            continue  # It still has others (a pack); extras never count
        if keep:
            client.call("torrents/stop", hashes=t["hash"])
            client.call("torrents/recheck", hashes=t["hash"])  # (Its files are gone: not "missing", just none)
        else:
            client.call("torrents/delete", hashes=t["hash"], deleteFiles="false")


def _forget_saved(path: Path):
    keep = storage.this_host() == KEEPS_TORRENTS
    own = paths.QBITTORRENT_STATE / storage.this_host()
    for resume_file in own.glob("*.fastresume"):
        torrent_file = resume_file.with_suffix(".torrent")
        resume = bencode.decode(resume_file.read_bytes())
        save = Path(resume.get(b"qBt-savePath", b"").decode("utf-8", "replace"))
        if not str(save) or not (_inside(path, save) or _inside(save, path)) or not torrent_file.is_file():
            continue
        files = names(torrent_file.read_bytes(), resume)
        gone = {i for i, (name, _, _) in enumerate(files) if _inside(save / name, path)}
        if not gone:
            continue
        log.info(f"qBittorrent (closed): {resume_file.stem[:8]}: {len(gone)} file(s) deleted with {path.name}")
        before = list(resume.get(b"file_priority") or [])
        priorities = [0 if i in gone else (before[i] if i < len(before) else 1) for i in range(len(files))]
        if any(p > 0 and not _is_extra(files[i][0]) for i, p in enumerate(priorities)):  # (Extras never count)
            resume[b"file_priority"] = priorities
            _write(resume_file, bencode.encode(resume))
        elif keep:
            resume[b"file_priority"] = [0] * len(files)
            resume.pop(b"pieces", None)
            resume[b"paused"], resume[b"auto_managed"] = 1, 0
            _write(resume_file, bencode.encode(resume))
        else:
            resume_file.unlink()
            torrent_file.unlink(missing_ok=True)


# --- Sizes ---

SIZES = storage.SizeCache(paths.TORRENT_SIZES)  # Infohash -> what its Download gets (play.size_sweep finds them)


def size(hashes: list[str]) -> int | None:
    """What downloading these torrents gets (None: one isn't known yet)."""
    sizes = [SIZES.get(h) for h in hashes]
    return None if any(s is None for s in sizes) else sum(sizes)


def _files(info: dict) -> list[tuple[str, int, bool]]:
    """A torrent's files in libtorrent's order: (name, length, a pad file)."""
    if b"files" in info:
        return [("/".join(p.decode("utf-8", "replace") for p in f[b"path"]), f[b"length"], b"p" in f.get(b"attr", b""))
                for f in info[b"files"]]
    if b"length" in info:
        return [(info[b"name"].decode("utf-8", "replace"), info[b"length"], False)]
    out = []  # A v2-only torrent: its file tree

    def walk(tree: dict, prefix: list[str]):
        for name, node in tree.items():
            if b"" in node:
                out.append(("/".join(prefix + [name.decode("utf-8", "replace")]), node[b""][b"length"], False))
            else:
                walk(node, prefix + [name.decode("utf-8", "replace")])
    walk(info.get(b"file tree", {}), [])
    return out


def names(torrent: bytes, resume: dict) -> list[tuple[str, int, bool]]:
    """A torrent's files as they're laid out: (name, renamed as the fastresume says; length; a pad file)."""
    mapped = _mapped_names(resume)
    return [(mapped[i] if i < len(mapped) and mapped[i] else name, length, pad)
            for i, (name, length, pad) in enumerate(_files(bencode.decode(torrent)[b"info"]))]


def wanted_size(torrent: bytes, resume: bytes) -> int:
    """What a download of this torrent gets: every file but the extras (ported())."""
    return sum(length for name, length, pad in names(torrent, bencode.decode(resume)) if not pad and not _is_extra(name))


def _machines() -> list[str]:
    """The machines whose qBittorrent keeps its torrents in Proton Drive, the desktop first."""
    from save import proton_drive
    found = set()
    try:
        found |= {e.name for e in os.scandir(paths.QBITTORRENT_STATE) if e.is_dir()}
    except OSError:
        pass
    try:
        found |= {m for m, is_dir, _ in proton_drive.children(proton_drive.rel(paths.QBITTORRENT_STATE)) if is_dir}
    except proton_drive.ProtonDriveError:
        pass
    # The desktop keeps every torrent ("add it on the desktop first"): asked over SSH where its folder is
    # neither here nor in this machine's index (a machine that doesn't sync it never lists it)
    found.add("desktop")
    return sorted(found, key=lambda m: (m != "desktop", m))


def fetch_sizes(hashes: list[str]) -> dict[str, int]:
    """Find what each torrent's download gets (kept in SIZES) from a machine whose qBittorrent has it: its files
    here if Proton Drive keeps them, else over SSH (one call a machine). Blocking: off the UI thread."""
    from play import devices
    found: dict[str, int] = {}
    for machine in _machines():
        rest = [h for h in hashes if h not in found]
        if not rest:
            break
        folder = paths.QBITTORRENT_STATE / machine
        files = {}
        for h in rest:
            try:
                files[h] = ((folder / f"{h}.torrent").read_bytes(), (folder / f"{h}.fastresume").read_bytes())
            except OSError:
                pass
        remote = [h for h in rest if h not in files]
        if remote and machine != storage.this_host():
            there = devices.REMOTE_HOME / folder.relative_to(paths.CLOUD_ROOT)
            names = " ".join(shlex.quote(f"{h}.{ext}") for h in remote for ext in ("torrent", "fastresume"))
            try:
                r = subprocess.run([*devices.SSH, machine, f"cd {shlex.quote(str(there))} && tar cf - --ignore-failed-read {names} 2>/dev/null"],
                                   capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
                got = {}
                with tarfile.open(fileobj=io.BytesIO(r.stdout)) as tar:
                    for member in tar.getmembers():
                        stream = tar.extractfile(member)
                        if stream is not None:
                            got[member.name] = stream.read()
                for h in remote:
                    if f"{h}.torrent" in got and f"{h}.fastresume" in got:
                        files[h] = (got[f"{h}.torrent"], got[f"{h}.fastresume"])
            except (OSError, subprocess.TimeoutExpired, tarfile.TarError):
                pass  # Off, or nothing there: another machine, or the next sweep
        for h, (torrent, resume) in files.items():
            try:
                found[h] = wanted_size(torrent, resume)
            except (bencode.BencodeError, KeyError, TypeError) as e:
                log.warning(f"Can't read the torrent {h[:8]} of {machine}: {e}")
                continue
            SIZES.set(h, found[h])
    return found


def _holder(torrent_hash: str) -> str | None:
    """A machine whose qBittorrent has the torrent (its folder in paths.QBITTORRENT_STATE), the desktop first:
    its files here, in Proton Drive's index, else over SSH."""
    from play import devices
    from save import proton_drive
    name = f"{torrent_hash}.fastresume"
    machines = _machines()
    for machine in machines:
        if (paths.QBITTORRENT_STATE / machine / name).is_file():
            return machine
    try:  # Online-only here: Proton Drive's index knows it
        state = proton_drive.rel(paths.QBITTORRENT_STATE)
        for machine in machines:
            if any(child == name for child, _, _ in proton_drive.children(f"{state}/{machine}")):
                return machine
    except proton_drive.ProtonDriveError:
        pass
    for machine in machines:
        if machine == storage.this_host():
            continue
        there = devices.REMOTE_HOME / (paths.QBITTORRENT_STATE / machine / name).relative_to(paths.CLOUD_ROOT)
        try:
            if subprocess.run([*devices.SSH, machine, "test", "-f", str(there)], capture_output=True, timeout=30,
                              stdin=subprocess.DEVNULL).returncode == 0:
                return machine
        except (OSError, subprocess.TimeoutExpired):
            pass
    return None


def _fetch(machine: str, name: str) -> bytes:
    """One of a machine's qBittorrent files: here if Proton Drive keeps it, else over SSH from that machine,
    else from Proton Drive (kept here while it's read)."""
    from play import devices, proton_sync
    path = paths.QBITTORRENT_STATE / machine / name
    if path.is_file():
        return path.read_bytes()
    there = devices.REMOTE_HOME / path.relative_to(paths.CLOUD_ROOT)
    try:
        r = subprocess.run([*devices.SSH, machine, "cat", str(there)], capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL)
        if r.returncode == 0 and r.stdout:
            return r.stdout
    except (OSError, subprocess.TimeoutExpired):
        pass
    proton_sync.download(path, lambda f, t: None, threading.Event())
    try:
        return path.read_bytes()
    except OSError as e:
        raise JobError(f"Couldn't read {name}: {e}")
    finally:
        proton_sync._keep(path, False)


def _prepare(hashes: list[str], platform_folder: Path, on_progress: Progress, cancel: threading.Event,
             hidden: bool = True) -> tuple[dict[str, Path], list[str]]:
    """The torrents into this machine's qBittorrent, ready to download into the place: its own rewritten,
    another machine's ported (qBittorrent closed meanwhile: it reads them when it starts). Their save paths,
    and those that were another machine's. hidden: downloaded into a hidden folder first (else in place:
    the files are there already, adopt())."""
    own = paths.QBITTORRENT_STATE / storage.this_host()
    foreign = {}  # Hash -> (its .torrent, its fastresume), from the machine that has it
    for h in hashes:
        if (own / f"{h}.fastresume").is_file():
            continue
        holder = _holder(h)
        if holder is None:
            raise JobError(f"No qBittorrent has the torrent {h[:8]}: add it on the desktop first")
        on_progress(None, f"Getting the torrent from {storage.host_title(holder)}...")
        foreign[h] = (_fetch(holder, f"{h}.torrent"), _fetch(holder, f"{h}.fastresume"))
    client = connect()
    if client is not None:
        shutdown(client, on_progress, cancel)  # (It saves its own fastresumes as it closes: read after)
    own.mkdir(parents=True, exist_ok=True)
    saves = {}
    for h in hashes:
        if h in foreign:
            torrent, raw = foreign[h]
            _write(own / f"{h}.torrent", torrent)
        else:
            torrent, raw = (own / f"{h}.torrent").read_bytes(), (own / f"{h}.fastresume").read_bytes()
        resume = bencode.decode(raw)
        files = names(torrent, resume)
        save = save_path(platform_folder, [name for name, _, pad in files if not pad])
        saves[h] = save
        _write(own / f"{h}.fastresume",
               bencode.encode(ported(resume, files, save, hidden_folder(save, h) if hidden else save,
                                     keep_stats=h not in foreign)))
    return saves, list(foreign)


def _write(path: Path, data: bytes):
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def _finish(client: Client, hashes: list[str], saves: dict[str, Path]):
    """Complete: no download path any more, the hidden folders gone if empty."""
    for h in hashes:
        client.call("torrents/setDownloadPath", id=h, path="")
        _remove_empty(hidden_folder(saves[h], h))


def _remove_empty(folder: Path):
    for root, _, _ in sorted(os.walk(folder), key=lambda w: -len(w[0])):
        try:
            os.rmdir(root)
        except OSError:
            pass


def download(hashes: list[str], platform_folder: Path, on_progress: Progress, cancel: threading.Event):
    """Download torrents into a place (its platform folder) with this machine's qBittorrent; back once
    their files are in place. Only the desktop's keeps them (KEEPS_TORRENTS: it seeds); another machine's
    removes them then, the files staying, and closes again if the download started it. Cancelled: stopped,
    what was downloaded deleted (a ported torrent removed)."""
    keeps = storage.this_host() == KEEPS_TORRENTS
    was_running = connect() is not None
    saves, foreign = _prepare(hashes, platform_folder, on_progress, cancel)
    client = start(on_progress, cancel)
    try:
        try:
            _follow(client, hashes, saves, on_progress, cancel)
        except Cancelled:
            on_progress(None, "Removing what was downloaded...")
            _cancel(client, foreign, [h for h in hashes if h not in foreign], saves)
            raise
        _finish(client, hashes, saves)
        if not keeps:
            on_progress(None, "Removing the torrent from qBittorrent...")
            client.call("torrents/delete", hashes="|".join(hashes), deleteFiles="false")
    finally:
        if not keeps and not was_running:  # Started for this download: closed again
            try:
                shutdown(client, on_progress, threading.Event())
            except JobError as e:
                log.warning(f"qBittorrent not closed: {e}")


def adopt(hashes: list[str], platform_folder: Path, on_progress: Progress, cancel: threading.Event):
    """A torrent game copied into a place (from another machine): this machine's qBittorrent takes its torrents
    there, checks the files and seeds them (what isn't there, it downloads). The desktop's only (KEEPS_TORRENTS)."""
    saves, _ = _prepare(hashes, platform_folder, on_progress, cancel, hidden=False)
    client = start(on_progress, cancel)
    on_progress(None, "qBittorrent is checking the files...")
    _follow(client, hashes, saves, on_progress, cancel)


class _Reannounce:
    """Asks for peers again (trackers and DHT) for the torrents that have received nothing yet."""

    def __init__(self, client: Client):
        self.client = client
        self.waiting: dict[str, tuple[float, float, float]] = {}  # Hash -> (since, next announce, the wait after it)

    def look(self, torrents: dict[str, dict], now: float):
        for h, t in torrents.items():
            if t["state"] in _DOWNLOADING and t["progress"] < 1 and not t.get("downloaded_session", 0):
                since, due, wait = self.waiting.setdefault(h, (now, now + REANNOUNCE_S, REANNOUNCE_S * 2))
                if now >= due:
                    log.info(f"qBittorrent: {t['name']}: nothing received in {now - since:.0f} s "
                             f"({t.get('num_seeds', 0)} seeds connected): announcing again")
                    self.client.call("torrents/reannounce", hashes=h)
                    self.waiting[h] = (since, now + wait, min(wait * 2, REANNOUNCE_MAX_S))
            elif h in self.waiting:
                since, _, _ = self.waiting.pop(h)
                if t.get("downloaded_session", 0):
                    log.info(f"qBittorrent: {t['name']}: first data after {now - since:.0f} s")


def _follow(client: Client, hashes: list[str], saves: dict[str, Path], on_progress: Progress, cancel: threading.Event):
    """qBittorrent's progress until every torrent is complete and its files moved into place."""
    reannounce = _Reannounce(client)
    while True:
        if storage.paused(cancel):
            _pause(client, hashes, on_progress, cancel)
        torrents = client.torrents(hashes)
        if len(torrents) < len(hashes):
            raise JobError("qBittorrent lost the torrent")
        failed = [t for t in torrents.values() if t["state"] in _FAILED]
        if failed:
            raise JobError(f"qBittorrent: {failed[0]['name']}: {failed[0]['state']}")
        reannounce.look(torrents, time.monotonic())
        done = sum(t.get("completed", 0) for t in torrents.values())
        total = sum(t.get("size", 0) for t in torrents.values())
        moved = all(not Path(t["content_path"]).is_relative_to(hidden_folder(saves[h], h))
                    for h, t in torrents.items())
        if all(t["progress"] >= 1 and t["state"] not in _BUSY for t in torrents.values()) and moved:
            return
        speed = sum(t.get("dlspeed", 0) for t in torrents.values())
        if any(t["state"] == "moving" for t in torrents.values()):
            on_progress(None, "Moving into place...")
        else:
            on_progress(done / total if total else None,
                        f"qBittorrent: {format_size(done)} / {format_size(total)} ({format_size(speed)}/s)")
        if cancel.wait(POLL_S):
            raise Cancelled()


def _pause(client: Client, hashes: list[str], on_progress: Progress, cancel: threading.Event):
    """The job paused (a game runs): its torrents stopped until it is resumed (Cancelled meanwhile: left stopped)."""
    client.call("torrents/stop", hashes="|".join(hashes))
    on_progress(None, "Paused while a game runs")
    storage.wait_resumed(cancel)
    client.call("torrents/start", hashes="|".join(hashes))


def _cancel(client: Client, ported_hashes: list[str], present: list[str], saves: dict[str, Path]):
    try:
        if ported_hashes:
            client.call("torrents/delete", hashes="|".join(ported_hashes), deleteFiles="true")
        if present:
            client.call("torrents/stop", hashes="|".join(present))
            for h in present:
                shutil.rmtree(hidden_folder(saves[h], h), ignore_errors=True)
                client.call("torrents/setDownloadPath", id=h, path="")
    except (OSError, urllib.error.URLError) as e:
        log.warning(f"Couldn't undo the download in qBittorrent: {e}")
