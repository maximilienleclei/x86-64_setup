#!/usr/bin/python
"""Keep folders of Proton Drive out of the hourly snapshots of /persist (config/setup/persist_snapshot/).

A btrfs snapshot never holds a subvolume inside the one it is taken of, so a folder made a subvolume of its own
is left out. The game and music libraries are (config/base.toml, proton_drive_unsnapshotted): a deleted, moved
or unsynced game or album otherwise keeps its room for the 48 hours the snapshots are kept, and comes back from
Proton Drive, Steam or a download anyway. A folder another drive is mounted at (the desktop's music) is in no
snapshot already: it is not in this machine's list.

A new machine's folder is made one before the first sync (proton_drive_ready.py, ensure_own_subvolumes()).
An existing one is turned into one by this command (x86-64-setup-proton-drive-unsnapshot), once per machine:

1. Proton Drive is stopped (its client, which would otherwise take the folder gone for a while for a mass
   deletion), and nothing in the folder may be open (a game, a player, qBittorrent, a copy).
2. The folder is renamed aside, outside what syncs (beside the synced folders in /persist, never seen by the
   client), a subvolume is made in its place, and everything is copied into it with reflinks (no room taken:
   the same data), dates and modes kept: to the client each file is the one it has a record of (it tells a
   change by size and modification time).
3. Every file, folder and link is compared (path, kind, size, modification time, mode, link target); only then
   is the old one deleted. Any difference: the subvolume goes and the old folder is put back.
4. Proton Drive is started again.

A run interrupted midway is put right by the next one: an old folder left aside with nothing in its place goes
back. Runs as the user (btrfs lets an owner make a subvolume).
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

HOME = Path.home()  # Runs as the user
LIST = Path("/etc/x86-64-setup/proton-drive-unsnapshotted")
CLIENT = "proton_drive.service"
ASIDE = ".unsnapshot-old"  # Beside the synced folders in /persist, never seen by the client
SUBVOLUME_INODE = 256     # A btrfs subvolume's root


def log(message: str):
    print(message, flush=True)


def is_subvolume(path: Path) -> bool:
    try:
        return path.is_dir() and os.stat(path).st_ino == SUBVOLUME_INODE
    except OSError:
        return False


def create_subvolume(path: Path):
    subprocess.run(["btrfs", "subvolume", "create", str(path)], check=True, capture_output=True)


def copy_tree(source: Path, dest: Path):
    """Everything in source into dest, dates and modes kept, by reflinks only (no room taken; never a plain copy)."""
    subprocess.run(["cp", "-a", "--reflink=always", f"{source}/.", f"{dest}/"], check=True)


def persisted(path: Path, mountinfo: str | None = None) -> Path:
    """Where a path of the home is in /persist: the home's folders are bind mounts of /persist's (impermanence),
    and a rename can't leave its subvolume. /persist is @persist's mount."""
    if mountinfo is None:
        mountinfo = Path("/proc/self/mountinfo").read_text()
    mounts = []
    for line in mountinfo.splitlines():
        fields = line.split()
        if len(fields) > 4:
            mounts.append((fields[4].replace("\\040", " "), fields[3].replace("\\040", " "), fields[2]))
    target, root, device = max(((t, r, d) for t, r, d in mounts if path == Path(t) or Path(t) in path.parents),
                               key=lambda m: len(m[0]))
    persist = next(Path(t) for t, r, d in mounts if d == device and r == "/@persist")
    return persist / Path(root).relative_to("/@persist") / path.relative_to(target)


def listing(folder: Path) -> dict[str, tuple]:
    """Everything in a folder: path -> (kind, size, modification time ns, mode, link target)."""
    found = {}
    for root, dirs, files in os.walk(folder):
        for name in dirs + files:
            path = Path(root) / name
            st = path.lstat()
            kind = "link" if path.is_symlink() else "folder" if path.is_dir() else "file"
            found[str(path.relative_to(folder))] = (
                kind, st.st_size if kind == "file" else 0, st.st_mtime_ns if kind != "folder" else 0,
                st.st_mode, os.readlink(path) if kind == "link" else None)
    return found


def open_under(folder: Path) -> list[str]:
    """Processes with a file of the folder open."""
    target, found = str(folder), []
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                link = os.readlink(f"/proc/{pid}/fd/{fd}")
                if link == target or link.startswith(target + "/"):
                    found.append(Path(f"/proc/{pid}/comm").read_text().strip())
                    break
        except OSError:
            continue
    return found


def client_active() -> bool:
    return subprocess.run(["systemctl", "--user", "is-active", "--quiet", CLIENT]).returncode == 0


def client(action: str):
    subprocess.run(["systemctl", "--user", action, CLIENT], check=True)


def unsnapshot(view: Path, real: Path, aside: Path) -> str:
    """Make real (view, as the home shows it) a subvolume of its own, through aside. Returns what was done."""
    if not aside.exists() and is_subvolume(real):
        return "already out of the snapshots"
    if aside.exists():  # An interrupted run
        if not real.exists() or (is_subvolume(real) and not any(real.iterdir())):
            if real.exists():
                real.rmdir()
            aside.rename(real)
            log(f"{view}: put back from an interrupted run")
        else:
            raise RuntimeError(f"{aside} is left from an interrupted run, and {real} is there too: look at both")
    users = open_under(view)
    if users:
        raise RuntimeError(f"{view} is in use by {', '.join(sorted(set(users)))}: close it first")
    before = listing(real)
    aside.parent.mkdir(parents=True, exist_ok=True)
    real.rename(aside)
    try:
        create_subvolume(real)
        shutil.copystat(aside, real)
        copy_tree(aside, real)
        after = listing(real)
        if after != before:
            missing = len(set(before) - set(after))
            differ = sum(1 for k in before if k in after and before[k] != after[k])
            raise RuntimeError(f"the copy differs ({missing} missing, {differ} different)")
    except BaseException:
        if real.exists():
            shutil.rmtree(real, ignore_errors=True)  # (A subvolume's contents; the empty subvolume goes by rmdir)
            if real.exists():
                real.rmdir()
        aside.rename(real)
        raise
    shutil.rmtree(aside)
    return f"out of the snapshots ({len(before)} files and folders)"


def main(argv: list[str]) -> int:
    paths = argv or [line.strip() for line in LIST.read_text().splitlines() if line.strip()]
    was_running = client_active()
    if was_running:
        log("Stopping Proton Drive meanwhile")
        client("stop")
    failed = False
    try:
        for relative in paths:
            view = HOME / relative
            real = persisted(view)
            top = persisted(HOME / Path(relative).parts[0])
            aside = top.parent / ASIDE / relative
            try:
                log(f"{view}: {unsnapshot(view, real, aside)}")
            except (OSError, RuntimeError, subprocess.CalledProcessError) as e:
                log(f"{view}: not done: {e}")
                failed = True
    finally:
        if was_running:
            client("start")
            log("Proton Drive started again")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
