#!/usr/bin/python
"""Keep the hard drives fast: their files in one piece, each item's files side by side.

A hard drive (spinning) jumps its head to each piece of a file, about 10 ms each: a file written into
a nearly full drive, whose free space is only small gaps, comes out in many pieces and is slow to read
(the desktop's SATA HDD, December 2026: files written at 74 GB free came out in 1 MB pieces, 60% slower).
A folder of many small files scattered across the disk costs a jump per file. Run each night by
x86-64-setup-hard-drive-upkeep.timer, on every machine, each drive at the same time as the others (separate
disks): it does something only where a hard drive is
mounted (the USB HDD goes from one machine to another). Lowest priority (nice, idle I/O class), and only
while the drive is otherwise idle; never past --until: a copy or an e4defrag under way then is stopped (how
long one takes can't be told beforehand: the same drive copied 58 GB in 27 min and 70 GB in 3.5 h).

The drives: every ext4 mount under ~/mnt whose disk the kernel says is rotational. On each:

1. Scattered items: an item is one entry two levels below a "*#content" folder at the drive's top (a
   game: play#digital#content/<platform>/<game>; a movie or a series: watch#content/<category>/<title>;
   an album: listen#content/<artist>/<album>), or one level below the top of a drive that is itself a
   platform folder (its marker file "consume#play#digital#content#<platform>"). An item whose files,
   read in path order, cost over 10 s of jumps between them, and over 5% of reading it (a huge game's
   few jumps are left), is rewritten in one go: copied into a hidden
   folder next to it (.<name>.upkeep), checked against the original (bytes and files, and the original
   unchanged meanwhile) and measured (PACKED: at most IMPROVED of the original's jumps), swapped by renaming (the original to .<name>.upkeep-old), then the old one
   deleted. Only with room for the copy and KEEP_FREE of the drive left over. A copy stopped by --until
   (or a crash) is kept and goes on the next night, before any other item (rsync skips what it has); one
   whose item is gone or no longer scattered is deleted. A run first finishes or undoes what an
   interrupted one left (recover()). A copy measured no better is deleted and its item left until it changes.
   The torrents of this machine's qBittorrent that hold
   some of it (seeding or queued) are stopped first, until their files are closed, and started again
   after (those it stopped, noted until then in a STOPPED file of the drive's: a run started again after a
   crash starts them).
2. Files in pieces: every file of 8 MB or more costing over 5% more to read than in one piece is put
   back in one piece by e4defrag (the kernel swaps its blocks for new ones at once: the file is never
   at risk, in use or not), worst first; not those of an item just rewritten (in one piece already).
   One e4defrag can't improve (no gap large enough yet) is left for a later night; one stopped by --until
   has done part of it (the kernel moves a file's blocks a stretch at a time), the rest is left too.

How a copy comes out packed: ext4 places each file of 64 KB or more by itself, anywhere on the disk a gap of
its size is (the desktop's USB HDD at 88%, December 2026: 13 GB of a game rewritten came out spread over 1.99 TB,
as scattered as before, night after night). During a copy the drive's allocator takes every file under 256 MB
from big chunks it sets aside for the CPU writing it (its "locality group": mb_stream_req and mb_group_prealloc
of /sys/fs/ext4/<disk>, put back after), and the copy runs on one CPU: the files come out in the order written,
side by side (600 files of it: 476 jumps over 1.7 TB before, 15 within 3 GB).

A folder of the drive also mounted elsewhere (a bind mount: the music library mounted at Proton Drive's folder, which
syncs it) has its items' files put in one piece (2.), never the items rewritten (1.): a rewrite's swap is, to the
Proton Drive client, the item deleted and made again, uploaded anew.

Never an item in use (open by any process: a game running, a copy) once its torrents are stopped. What was
measured is kept (STATE), by item and file, and measured again only once it changed. --report measures
and says what would be done, changing nothing. Everything goes to the journal.
"""

import argparse
import contextlib
import datetime
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

MNT = Path("/home/max/mnt")
STATE = Path("/var/lib/x86-64-setup-hard-drive-upkeep/measured.json")
STOPPED = STATE.with_name("stopped_torrents")  # .<drive>.json: torrents a rewrite stopped, until it starts them again
QBITTORRENT = "http://127.0.0.1:8085"  # This machine's qBittorrent, its web interface (doc/RECIPES.md)
QBITTORRENT_PASSWORD = Path("/run/user/1000/x86-64-setup-qbittorrent")  # Its current run's (forwarded_port.py)
RELEASE_WAIT = 120              # How long a stopped torrent may take to close its files
MIN_FILE = 8 * 2**20            # Smaller files: one piece or not, a read is a jump anyway
SEEK_S = 0.010                  # A jump of a hard drive's head
READ_BPS = 150e6                # What it reads once there
# Below 5% slower, nobody tells the difference (a wait is felt from 10-20% longer, and a load is more than
# reading); lower would rewrite much more for nothing seen
FILE_SLOWER = 0.05              # A file costing more than this over one piece is put back in one
ITEM_JUMPS_S = 10.0             # An item whose jumps between its files cost more than this...
ITEM_JUMPS_SHARE = 0.05         # ...and more than this share of reading it is rewritten
JUMP_BLOCKS = 2048              # The next file starting more than this many 4 KB blocks (8 MB) away: a jump
KEEP_FREE = 0.05                # What a rewrite leaves free of the drive (the Digital Play Interface's too)
BUSY = 0.2                      # Over this share of the time busy, a drive isn't idle
CONTENT_MARKER = "consume#play#digital#content#"
IMPROVED = 0.5                  # A copy is swapped in with at most this share of the original's jumps
EXT4 = Path("/sys/fs/ext4")     # Each ext4 file system's allocator settings, by disk
PACKED = {"mb_stream_req": 65536, "mb_group_prealloc": 32768}  # During a copy (How a copy comes out packed)
ALLOCATOR_DEFAULTS = {"mb_stream_req": 16, "mb_group_prealloc": 512}  # The kernel's, at each mount


_printing = threading.Lock()


def log(message: str):
    prefix = f"[{threading.current_thread().name}] " if threading.current_thread() is not threading.main_thread() else ""
    with _printing:
        print(prefix + message, flush=True)


# --- The drives ---

def _rotational(device: str) -> bool:
    """/dev/sdc1 -> its disk's queue/rotational."""
    block = Path("/sys/class/block") / Path(device).name
    for queue in (block / "queue", block.resolve().parent / "queue"):
        try:
            return (queue / "rotational").read_text().strip() == "1"
        except OSError:
            continue
    return False


def hard_drives(mounts: str | None = None) -> list[Path]:
    """The ext4 mounts under MNT on a rotational disk."""
    if mounts is None:
        mounts = Path("/proc/self/mounts").read_text()
    found = []
    for line in mounts.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        device, target, fstype = parts[0], parts[1].replace("\\040", " "), parts[2]
        if fstype == "ext4" and Path(target).parent == MNT and device.startswith("/dev/") and _rotational(device):
            found.append(Path(target))
    return found


def items(drive: Path) -> list[Path]:
    """The drive's items: each entry two levels below a "*#content" folder at its top, or one level
    below its top if it is itself a platform folder (its marker file)."""
    try:
        top = sorted(os.scandir(drive), key=lambda e: e.name)
    except OSError:
        return []
    if any(e.name.startswith(CONTENT_MARKER) for e in top):
        return [Path(e.path) for e in top if not e.name.startswith(".") and not e.name.startswith(CONTENT_MARKER)]
    found = []
    for content in top:
        if not (content.name.endswith("#content") and content.is_dir(follow_symlinks=False)):
            continue
        for group in sorted(os.scandir(content.path), key=lambda e: e.name):
            if group.name.startswith(".") or not group.is_dir(follow_symlinks=False):
                continue
            found += [Path(group.path) / name for name in sorted(os.listdir(group.path)) if not name.startswith(".")]
    return found


def _unescaped(field: str) -> str:
    """A path of the kernel's mount lists, its octal escapes (blanks, backslash) undone."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def mounted_elsewhere(drive: Path, mountinfo: str | None = None) -> list[Path]:
    """The drive's folders also mounted elsewhere (bind mounts): from the kernel's list, the mounts of the
    drive's file system (its major:minor) whose root isn't the drive's top."""
    if mountinfo is None:
        mountinfo = Path("/proc/self/mountinfo").read_text()
    rows = []
    for line in mountinfo.splitlines():
        parts = line.split()
        if len(parts) >= 5:
            rows.append((parts[2], _unescaped(parts[3]), Path(_unescaped(parts[4]))))
    devices = {dev for dev, root, target in rows if target == drive and root == "/"}
    return sorted({drive / root.lstrip("/") for dev, root, target in rows if dev in devices and root != "/"})


# --- Where the files are ---

def files_of(path: Path) -> list[Path]:
    """A folder's regular files in path order (what a game, a series or an album tends to read in turn);
    a file: itself."""
    if path.is_file() and not path.is_symlink():
        return [path]
    found = []
    for root, dirs, names in os.walk(path):
        dirs.sort()
        found += [Path(root) / n for n in sorted(names) if os.path.isfile(os.path.join(root, n))
                  and not os.path.islink(os.path.join(root, n))]
    return found


def extents(files: list[Path]) -> dict[Path, list[tuple[int, int]]]:
    """Each file's physical extents (first and last 4 KB block), contiguous ones merged (filefrag -v)."""
    found: dict[Path, list[tuple[int, int]]] = {}
    for i in range(0, len(files), 200):
        batch = files[i:i + 200]
        out = subprocess.run(["filefrag", "-v", "-b4096", *map(str, batch)], capture_output=True, text=True).stdout
        found.update(parse_filefrag(out))
    return found


def parse_filefrag(out: str) -> dict[Path, list[tuple[int, int]]]:
    found: dict[Path, list[tuple[int, int]]] = {}
    current = None
    for line in out.splitlines():
        if line.startswith("File size of "):
            name = line[len("File size of "):].rpartition(" is ")[0]
            current = found.setdefault(Path(name), [])
        elif current is not None and ".." in line and line.lstrip()[:1].isdigit():
            try:
                physical = line.split(":")[2]
                first, last = physical.split("..")
                first, last = int(first), int(last.strip() or first)
            except (IndexError, ValueError):
                continue
            if current and current[-1][1] + 1 == first:
                current[-1] = (current[-1][0], last)  # Contiguous with the one before: one piece
            else:
                current.append((first, last))
    return found


def file_slower(size: int, pieces: int) -> float:
    """What a file's pieces cost over reading it in one: a jump each but the first."""
    return (pieces - 1) * SEEK_S / (size / READ_BPS) if size else 0.0


def jumps(layout: list[list[tuple[int, int]]]) -> int:
    """Jumps between files read in turn: the next one starting far from where the one before ended."""
    count, end = 0, None
    for pieces in layout:
        if not pieces:
            continue
        if end is not None and abs(pieces[0][0] - end) > JUMP_BLOCKS:
            count += 1
        end = pieces[-1][1]
    return count


@dataclass
class Measure:
    signature: list               # [files, bytes, newest mtime ns]: changed, measured again
    jumps_s: float                # Jumps between its files, in seconds
    files: dict = field(default_factory=dict)  # Its files over FILE_SLOWER (str path -> [bytes, how much slower])
    unimproved: bool = False      # A copy of it came out no better: left until it changes

    @property
    def size(self) -> int:
        return self.signature[1]


def scattered_enough(m: "Measure") -> bool:
    """Worth rewriting: its jumps cost over ITEM_JUMPS_S, and over ITEM_JUMPS_SHARE of reading it."""
    return m.jumps_s > ITEM_JUMPS_S and m.jumps_s > ITEM_JUMPS_SHARE * m.size / READ_BPS


def signature(files: list[Path]) -> list:
    stats = [f.stat() for f in files]
    return [len(stats), sum(s.st_size for s in stats), max((s.st_mtime_ns for s in stats), default=0)]


def measure(item: Path) -> Measure:
    files = files_of(item)
    layout = extents(files)
    slow = {}
    for f in files:
        size = f.stat().st_size
        pieces = len(layout.get(f, []))
        if size >= MIN_FILE and file_slower(size, pieces) > FILE_SLOWER:
            slow[str(f)] = [size, round(file_slower(size, pieces), 4)]
    return Measure(signature(files), jumps([layout.get(f, []) for f in files]) * SEEK_S, slow)


class Measured:
    """What was measured, kept between runs (STATE): by item path."""

    def __init__(self, path: Path = STATE):
        self.path = path
        self._lock = threading.Lock()
        try:
            self.items = {k: Measure(**v) for k, v in json.loads(path.read_text()).items()}
        except (OSError, ValueError, TypeError):
            self.items = {}

    def get(self, item: Path) -> Measure:
        """Measured again if it changed since (or never was)."""
        files = files_of(item)
        known = self.items.get(str(item))
        if known is not None and known.signature == signature(files):
            return known
        fresh = measure(item)
        with self._lock:
            self.items[str(item)] = fresh
        return fresh

    def forget(self, item: Path):
        with self._lock:
            self.items.pop(str(item), None)

    def save(self):
        with self._lock:
            text = json.dumps({k: vars(v) for k, v in self.items.items()})
            self.path.parent.mkdir(parents=True, exist_ok=True)
            staged = self.path.with_name(self.path.name + ".new")
            staged.write_text(text)
            staged.replace(self.path)


# --- Is it free to work on ---

def in_use(path: Path) -> bool:
    """A file of it open by some process (a game, a torrent seeding, a copy)."""
    target = str(path)
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            fds = os.listdir(f"/proc/{pid}/fd")
        except OSError:
            continue
        for fd in fds:
            try:
                link = os.readlink(f"/proc/{pid}/fd/{fd}")
            except OSError:
                continue
            if link == target or link.startswith(target + "/"):
                return True
    return False


def _disk_of(path: Path) -> str | None:
    """The block device a path is on, as /proc/diskstats names it."""
    dev = os.stat(path).st_dev
    try:
        return Path(f"/sys/dev/block/{os.major(dev)}:{os.minor(dev)}").resolve().name
    except OSError:
        return None


def busy(drive: Path, seconds: float = 10) -> float:
    """The share of the time its disk was busy over a few seconds."""
    name = _disk_of(drive)

    def ticks():
        for line in Path("/proc/diskstats").read_text().splitlines():
            parts = line.split()
            if len(parts) > 12 and parts[2] == name:
                return int(parts[12])
        return None
    before = ticks()
    time.sleep(seconds)
    after = ticks()
    return (after - before) / (seconds * 1000) if before is not None and after is not None else 0.0


class Idle:
    """Whether a drive is otherwise idle, looked at again once a minute at most (a look takes 10 s)."""

    def __init__(self, drive: Path, every: float = 60):
        self.drive, self.every, self._at, self._idle = drive, every, None, True

    def __call__(self) -> bool:
        if self._at is None or time.monotonic() - self._at > self.every:
            self._idle = busy(self.drive) <= BUSY
            self._at = time.monotonic()
        return self._idle


def room(drive: Path, size: int) -> bool:
    """A copy of size fits with KEEP_FREE of the drive left over."""
    usage = shutil.disk_usage(drive)
    return usage.free - size >= KEEP_FREE * usage.total


# --- This machine's qBittorrent ---

class QBittorrent:
    """Its web interface, logged in once (repeated refused logins get 127.0.0.1 banned). qBittorrent keeps
    only its newest logins (15): one unused while an item is copied may be gone, so a refused request (403)
    logs in once more and is sent again."""

    def __init__(self, password: str):
        self.password = password
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        self._lock = threading.Lock()  # One request at a time (the drives' threads share it)
        self._request("auth/login", username="admin", password=password)

    def _request(self, route: str, **fields) -> str:
        data = urllib.parse.urlencode(fields).encode() if fields else None
        request = urllib.request.Request(f"{QBITTORRENT}/api/v2/{route}", data, {"Referer": QBITTORRENT})
        with self.opener.open(request, timeout=30) as response:
            return response.read().decode()

    def call(self, route: str, **fields) -> str:
        with self._lock:
            try:
                return self._request(route, **fields)
            except urllib.error.HTTPError as error:
                if error.code != 403:
                    raise
                self._request("auth/login", username="admin", password=self.password)
                return self._request(route, **fields)

    def holding(self, item: Path) -> list[str]:
        """The torrents not stopped that hold some of the item (its own, or a pack it is part of)."""
        found = []
        for t in json.loads(self.call("torrents/info")):
            content = Path(t["content_path"])
            if t["state"].startswith("stopped") or not (content == item or item in content.parents
                                                        or content in item.parents):
                continue
            found.append(t["hash"])
        return found

    def stop(self, hashes: list[str]):
        self.call("torrents/stop", hashes="|".join(hashes))

    def start(self, hashes: list[str]):
        self.call("torrents/start", hashes="|".join(hashes))


def qbittorrent() -> "QBittorrent | None":
    """This machine's qBittorrent if it runs (None: it doesn't, or doesn't answer)."""
    try:
        return QBittorrent(QBITTORRENT_PASSWORD.read_text().strip())
    except (OSError, urllib.error.URLError):
        return None


def _stopped(path: Path) -> list[str]:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return []


def _note_stopped(path: Path, hashes: list[str]):
    path.parent.mkdir(parents=True, exist_ok=True)
    if hashes:
        path.write_text(json.dumps(hashes))
    else:
        path.unlink(missing_ok=True)


def stopped_file(drive: Path, base: Path = STOPPED) -> Path:
    return base.with_name(f"{base.name}.{drive.name}.json")


def restart_stopped(client: "QBittorrent | None", base: Path = STOPPED) -> list[str]:
    """What an interrupted run stopped (on any drive): started again."""
    if client is None:
        return []
    started = []
    for path in sorted(base.parent.glob(f"{base.name}.*.json")):
        hashes = _stopped(path)
        if hashes:
            client.start(hashes)
            started += hashes
        _note_stopped(path, [])
    return started


def released(item: Path, wait: float = RELEASE_WAIT) -> bool:
    """Its files closed within wait seconds."""
    end = time.monotonic() + wait
    while in_use(item):
        if time.monotonic() >= end:
            return False
        time.sleep(2)
    return True


# --- The work ---

def run_until(cmd: list[str], until: datetime.datetime | None) -> int | None:
    """cmd run to its end (its exit code), or stopped at until (None): it and the processes it started (rsync's
    own), which are gone when this returns (or the service would end with one still writing, killed by systemd)."""
    process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    timeout = None if until is None else max(0.0, (until - datetime.datetime.now()).total_seconds())
    try:
        return process.wait(timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(30)
        except subprocess.TimeoutExpired:
            pass
        for _ in range(60):  # The rest of its group, a write under way finished (30 s at most)
            try:
                os.killpg(process.pid, signal.SIGKILL if process.poll() is not None else signal.SIGTERM)
            except ProcessLookupError:
                break
            time.sleep(0.5)
        process.wait()
        return None


def _allocator(path: Path) -> Path | None:
    """The ext4 allocator settings of the file system path is on (None: not ext4)."""
    folder = EXT4 / (_disk_of(path) or "-")
    return folder if all((folder / name).exists() for name in PACKED) else None


def _set_allocator(folder: Path, values: dict):
    for name, value in values.items():
        (folder / name).write_text(f"{value}\n")


@contextlib.contextmanager
def packed(path: Path):
    """The file system path is on, set meanwhile to write files side by side (How a copy comes out packed)."""
    folder = _allocator(path)
    if folder is None:
        yield
        return
    before = {name: int((folder / name).read_text()) for name in PACKED}
    _set_allocator(folder, PACKED)
    try:
        yield
    finally:
        _set_allocator(folder, before)


def _one_cpu() -> list[str]:
    """A command's prefix running it on one CPU (its files written from one locality group)."""
    return ["taskset", "-c", str(min(os.sched_getaffinity(0)))]


def defrag(file: Path, until: datetime.datetime | None = None) -> bool | None:
    """e4defrag on one file; True: it is in fewer pieces now; None: stopped at until."""
    before = len(extents([file]).get(file, []))
    if run_until(["e4defrag", str(file)], until) is None:
        return None
    return len(extents([file]).get(file, [])) < before


def _hidden(item: Path, suffix: str) -> Path:
    return item.parent / f".{item.name}.{suffix}"


def _tree(path: Path) -> tuple[int, int]:
    files = files_of(path)
    return len(files), sum(f.stat().st_size for f in files)


PARTLY_COPIED = "copied in part, the rest left for the next night"
UNIMPROVED = "a copy no better (its jumps as many), left as it is until it changes"


def copied(item: Path) -> int:
    """What a copy stopped before has of it already (bytes)."""
    container = _hidden(item, "upkeep")
    return _tree(container)[1] if container.exists() else 0


def rewrite(item: Path, until: datetime.datetime | None = None, was: float | None = None) -> str:
    """Copy it in one go next to itself (or go on with a copy stopped before), check, swap, delete the old
    one. Returns what happened. was: the original's jumps (s); the copy then swapped in only with at most
    IMPROVED of them."""
    container = _hidden(item, "upkeep")
    old = _hidden(item, "upkeep-old")
    before = signature(files_of(item))
    container.mkdir(exist_ok=True)
    kept = False
    try:
        # --delete: what the original lost since a copy stopped before goes from the copy too
        with packed(item.parent):
            code = run_until([*_one_cpu(), "rsync", "-a", "--delete", "--no-inc-recursive", str(item),
                              f"{container}/"], until)
        if code is None:
            kept = True
            return PARTLY_COPIED
        copy = container / item.name
        if code != 0 or not copy.exists():
            return f"copy failed (rsync exit {code})"
        if not item.exists() or signature(files_of(item)) != before or in_use(item):
            return "the original changed or was opened meanwhile"
        if _tree(copy) != _tree(item):
            return "the copy differs from the original"
        now = None
        if was is not None:
            now = measure(copy).jumps_s
            if now > IMPROVED * was:
                return UNIMPROVED
        item.rename(old)
        copy.rename(item)
    finally:
        if container.exists() and not kept:
            shutil.rmtree(container, ignore_errors=True)
    _delete(old)
    return "rewritten" if now is None else f"rewritten ({was:.0f} s of jumps, {now:.0f} s now)"


def _delete(path: Path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)


def recover(drive: Path) -> list[str]:
    """What an interrupted run left: an old copy is deleted if its item is there (the swap was done), else
    put back; then a copy under way is kept to go on with, unless its item is gone. The drive's allocator
    left set for a copy (packed()) is put back."""
    done = []
    folder = _allocator(drive)
    if folder is not None and all(int((folder / n).read_text()) == v for n, v in PACKED.items()):
        _set_allocator(folder, ALLOCATOR_DEFAULTS)
        done.append("put the drive's allocator back as the kernel sets it")
    for parent in {i.parent for i in items(drive)} | {drive}:
        try:
            names = os.listdir(parent)
        except OSError:
            continue
        for name in sorted(names, key=lambda n: not n.endswith(".upkeep-old")):  # The old ones first
            path = parent / name
            if name.startswith(".") and name.endswith(".upkeep"):
                if not (parent / name[1:-len(".upkeep")]).exists():
                    _delete(path)
                    done.append(f"deleted the copy of an item gone: {path}")
            elif name.startswith(".") and name.endswith(".upkeep-old"):
                item = parent / name[1:-len(".upkeep-old")]
                if item.exists():
                    _delete(path)
                    done.append(f"deleted the old copy of {item}")
                else:
                    path.rename(item)
                    done.append(f"put back {item}")
    return done


# --- A night ---

def plan(drive: Path, measured: Measured, until: datetime.datetime | None) -> tuple[list, list]:
    """(files to put in one piece, items to rewrite), worst first."""
    files, scattered = [], []
    saved = time.monotonic()
    synced = mounted_elsewhere(drive)
    for folder in synced:
        log(f"{folder}: mounted elsewhere too (Proton Drive syncs it): its items are never rewritten, only their files put in one piece")
    for item in items(drive):
        if until is not None and datetime.datetime.now() >= until:
            break
        if time.monotonic() - saved > 60:  # Kept as it goes: an interrupted night isn't measured again
            measured.save()
            saved = time.monotonic()
        try:
            m = measured.get(item)
        except OSError as e:
            log(f"{item}: not measured: {e}")
            continue
        files += [(slower, Path(f), size) for f, (size, slower) in m.files.items()]
        if scattered_enough(m) and not m.unimproved and not any(item == f or f in item.parents for f in synced):
            scattered.append((m.jumps_s, item, m.size))
    return sorted(files, reverse=True, key=lambda x: x[0]), sorted(scattered, reverse=True, key=lambda x: x[0])


def run(report: bool, until: datetime.datetime | None, state: Path = STATE):
    drives = hard_drives()
    if not drives:
        log("No hard drive mounted")
        return
    measured = Measured(state)
    stopped = state.with_name(STOPPED.name)
    client = None if report else qbittorrent()
    if not report:
        for h in restart_stopped(client, stopped):
            log(f"started again a torrent an interrupted run had stopped: {h}")
    threads = [threading.Thread(target=_drive, name=drive.name, args=(drive, report, until, measured, client,
                                                                     stopped_file(drive, stopped)))
               for drive in drives]
    try:
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        measured.save()


def _drive(drive: Path, report: bool, until, measured: Measured, client, stopped: Path):
    """One drive's night (in a thread of its own: the drives are separate disks)."""
    try:
        if not report:
            for line in recover(drive):
                log(line)
        files, scattered = plan(drive, measured, until)
        measured.save()
        if not report:
            for line in drop_copies(drive, measured):
                log(line)
        log(f"{len(files)} files in pieces ({sum(s for *_, s in files) / 1e9:.0f} GB), "
            f"{len(scattered)} scattered items ({sum(s for *_, s in scattered) / 1e9:.0f} GB)")
        for slower, f, size in files[:40]:
            log(f"  file {slower * 100:5.1f}% slower  {size / 1e9:6.1f} GB  {f}")
        for jumps_s, item, size in scattered[:40]:
            log(f"  item {jumps_s:6.0f} s of jumps  {size / 1e9:6.1f} GB  {item}")
        if not report:
            _work(drive, files, scattered, measured, until, client, stopped)
    except Exception as e:  # One drive's failure never stops the other's night
        log(f"stopped: {type(e).__name__}: {e}")


def drop_copies(drive: Path, measured: Measured) -> list[str]:
    """The copies stopped before whose item isn't scattered any more (as measured): deleted."""
    done = []
    for item in items(drive):
        container, known = _hidden(item, "upkeep"), measured.items.get(str(item))
        if container.exists() and known is not None and not scattered_enough(known):
            _delete(container)
            done.append(f"deleted the copy of an item no longer scattered: {container}")
    return done


def _work(drive: Path, files: list, scattered: list, measured: Measured, until, client=None,
          stopped: Path | None = None):
    """The scattered items first (a rewrite puts their files in one piece too), then the files in pieces
    outside the items just rewritten."""
    def time_left() -> bool:
        return until is None or datetime.datetime.now() < until
    idle = Idle(drive)

    def wait_idle() -> bool:
        """Waits while the drive is busy; False: no time left."""
        while not idle():
            if not time_left():
                return False
            time.sleep(30)
        return time_left()
    stopped = stopped or stopped_file(drive)
    rewritten: list[Path] = []
    begun = sorted(scattered, key=lambda s: not _hidden(s[1], "upkeep").exists())  # A copy stopped before first
    for jumps_s, item, size in begun:
        if not wait_idle():
            return
        if not item.exists():
            continue
        if not room(drive, size - copied(item)):
            log(f"{item}: no room to rewrite it ({size / 1e9:.0f} GB and {KEEP_FREE:.0%} of the drive free needed)")
            continue
        holding = client.holding(item) if client is not None else []
        if holding:
            _note_stopped(stopped, holding)
            client.stop(holding)
        try:
            if not released(item, RELEASE_WAIT if holding else 0):
                log(f"{item}: in use, left for another night")
                continue
            result = rewrite(item, until, jumps_s)
        finally:
            if holding:
                try:
                    client.start(holding)
                    _note_stopped(stopped, [])
                except OSError as e:  # Still noted: the next run starts them; what was done is kept
                    log(f"{item}: its torrents not started again ({type(e).__name__}: {e}), left to the next run")
        log(f"{item}: {result}" + (f" ({len(holding)} torrent(s) stopped meanwhile)" if holding else ""))
        if result == PARTLY_COPIED:  # The night is over; the item is as it was
            return
        if result == UNIMPROVED and str(item) in measured.items:
            measured.items[str(item)].unimproved = True  # Kept with its signature: tried again once it changes
            continue
        measured.forget(item)
        if result.startswith("rewritten"):
            rewritten.append(item)
    all_items = items(drive)
    for _, f, _ in files:
        if not f.exists() or any(f.is_relative_to(item) for item in rewritten):
            continue
        if not wait_idle():
            return
        done = defrag(f, until)
        if done is None:
            log(f"{f}: stopped at --until, left for the next night")
            return
        log(f"{f}: {'in one piece now' if done else 'not improved (no gap large enough yet)'}")
        measured.forget(next((i for i in all_items if f.is_relative_to(i)), f))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report", action="store_true", help="measure and say what would be done, change nothing")
    parser.add_argument("--until", help="stop at this time (HH:MM), a copy or an e4defrag under way too")
    parser.add_argument("--state", type=Path, default=STATE, help=f"where measurements are kept (default {STATE})")
    args = parser.parse_args(argv)
    until = None
    if args.until:
        hour, minute = map(int, args.until.split(":"))
        until = datetime.datetime.now().replace(hour=hour, minute=minute, second=0, microsecond=0)
        if until <= datetime.datetime.now():
            until += datetime.timedelta(days=1)
    run(args.report, until, args.state)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
