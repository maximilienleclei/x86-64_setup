#!/usr/bin/python
"""Move what a persisted home holds of an older layout to today's, at boot.

Run by mount-persisting-dirs.sh (build/c_mount_persisting_dirs.py) on
/persist/home/<user>, before the persisted folders are mounted and before its
cleanup, which deletes what is no longer configured: what this leaves where it
was would be deleted. So nothing is ever left there. What can't go where it
belongs (the place is taken) goes to LEFTOVERS, a persisted folder, and is said
in the journal. When it fails, the boot script skips its cleanup.

Proton Drive's folder is the home now (~/consume, ~/exist, ~/produce) and
Nextcloud's is ~/produce/artificial_sapience_research. Both stay kept where they
were, in /persist/home/<user>/cloud (config/base.toml persisting_moved, which
mounts them at their new place), so an image from before still finds them. What
this moves:
- this disk's own games, consume#play#digital#content/<platform>/<game>, into
  the game library's platform folder, consume/play/digital/content/<platform>/
  in Proton Drive's folder, where a game the cloud doesn't have stays on this
  machine (proton_drive_frozen). One the cloud has under that name (or one
  there already) is a LEFTOVER. Each game moved leaves qBittorrent a note
  (QBITTORRENT_MOVES, as Digital Play Interface's play/qbittorrent.py does), so
  a torrent of it keeps seeding;
- Nextcloud's settings: they name its folder, now at its new place; so do
  Ludusavi's its backups' (in Proton Drive's folder);
- the apps' links into Proton Drive (LINKS: a build on the layout before left
  them where their files were): to the same folder at its new place;
- what else is in cloud/ or cloud/Proton Drive/ besides the kept folders (a
  desktop Trash, a folder Proton Drive no longer has): a LEFTOVER, as nothing
  mounts it any more and the cleanup would delete it.

Done once: then none of these is there, and it does nothing.
"""

import json
import os
import sqlite3
import sys
import time
from pathlib import Path

PROTON_DRIVE = "cloud/Proton Drive"  # Where Proton Drive's folders are kept (persisting_moved)
SYNC_ONLY = ("consume", "exist", "produce")  # config/base.toml proton_drive_sync_only
NEXTCLOUD = "cloud/Nextcloud"  # Where Nextcloud's folder is kept
NEXTCLOUD_SHOWN = "produce/artificial_sapience_research"  # Where it is in the home
OLD_GAMES = "consume#play#digital#content"
LIBRARY = "consume/play/digital/content"  # In Proton Drive's folder
LEFTOVERS = "app/home-layout-leftovers"
PROTON_DRIVE_INDEX = "app/Proton Drive/data/sync-state.sqlite"
NEXTCLOUD_SETTINGS = "app/Nextcloud/.config/Nextcloud/nextcloud.cfg"
LUDUSAVI_SETTINGS = "app/Ludusavi/.config/ludusavi/config.yaml"
QBITTORRENT_MOVES = "app/qBittorrent/moves"  # config/app/qBittorrent/follow_moves.py
# build/ne_setup_app_data.py PROTON_DRIVE_LINKS: links in the apps' homes into Proton Drive's folder
LINKS = (
    "app/RetroArch/.config/retroarch/saves",
    "app/RetroArch/.config/retroarch/config",
    "app/RetroArch/.config/retroarch/shaders",
    "app/RetroArch/.config/retroarch/system/pcsx2/memcards",
    "app/RetroArch/.config/retroarch/system/pcsx2/bios",
    "app/RetroArch/.config/retroarch/system/Cemu",
    "app/RetroArch/.config/retroarch/system/rpcs3",
    "app/RetroArch/.config/retroarch/system/xemu",
    "app/RetroArch/.config/retroarch/system/Xenia-Edge",
    "app/qBittorrent/.local/share/qBittorrent/BT_backup",
)


def log(message: str) -> None:
    print(f"home layout: {message}", flush=True)


class Mover:
    def __init__(self, home: Path):
        self.home = home  # /persist/home/<user>
        self.user_home = f"/home/{home.name}"  # The home, mounted
        stat = home.stat()
        self.owner = (stat.st_uid, stat.st_gid)
        self.notes = 0

    def shown(self, path: Path) -> str:
        """Where a kept path is in the mounted home."""
        relative = path.relative_to(self.home).as_posix()
        if relative == PROTON_DRIVE or relative.startswith(PROTON_DRIVE + "/"):
            relative = relative[len(PROTON_DRIVE) + 1:]
        return f"{self.user_home}/{relative}"

    def mkdir(self, path: Path) -> None:
        """A folder and those above it, the user's (made as root at boot)."""
        missing = []
        while not path.exists():
            missing.append(path)
            path = path.parent
        for folder in reversed(missing):
            folder.mkdir()
            os.chown(folder, *self.owner)

    def leftover(self, source: Path) -> Path:
        target = self.home / LEFTOVERS / source.relative_to(self.home)
        while target.exists() or target.is_symlink():
            target = target.with_name(target.name + "~")
        self.mkdir(target.parent)
        source.rename(target)
        log(f"~/{source.relative_to(self.home)} can't go where it belongs: kept in ~/{target.relative_to(self.home)}")
        return target

    def move(self, source: Path, destination: Path) -> Path:
        """Where it went: destination, or LEFTOVERS when that is taken."""
        self.mkdir(destination.parent)
        if not destination.exists() and not destination.is_symlink():
            source.rename(destination)
            log(f"~/{source.relative_to(self.home)} -> {self.shown(destination)}")
            return destination
        return self.leftover(source)

    def note_for_qbittorrent(self, source: Path, destination: Path) -> None:
        """qBittorrent points a torrent of it at where it went, when it next runs."""
        notes = self.home / QBITTORRENT_MOVES
        self.mkdir(notes)
        self.notes += 1
        name = f"{time.strftime('%Y%m%d-%H%M%S')}-{self.notes:09d}-home-layout.json"
        hidden = notes / f".{name}"  # Complete before it shows: follow_moves.py reads *.json
        hidden.write_text(json.dumps({"src": self.shown(source), "dest": self.shown(destination)}, ensure_ascii=False))
        os.chown(hidden, *self.owner)
        hidden.rename(notes / name)


def cloud_has(home: Path):
    """Whether Proton Drive's index lists a path; None if it can't be read (then
    nothing is taken as new: a game goes to LEFTOVERS rather than maybe clash)."""
    index = home / PROTON_DRIVE_INDEX
    if not index.is_file():
        return None
    try:
        # Read-only, with its write-ahead log (the client isn't running at boot): what it last recorded
        db = sqlite3.connect(f"{index.as_uri()}?mode=ro", uri=True, timeout=10)
        db.execute("SELECT 1 FROM remote_nodes LIMIT 1")
    except sqlite3.Error:
        return None

    def has(relative: str) -> bool:
        return db.execute("SELECT 1 FROM remote_nodes WHERE relPath = ?", (relative,)).fetchone() is not None
    has.close = db.close
    return has


def move_games(mover: Mover) -> None:
    old = mover.home / OLD_GAMES
    if not old.is_dir():
        return
    library = mover.home / PROTON_DRIVE / LIBRARY
    has = cloud_has(mover.home) if library.is_dir() else None
    try:
        for platform in sorted(old.iterdir()):
            if not platform.is_dir() or platform.is_symlink():
                mover.leftover(platform)
                continue
            for game in sorted(platform.iterdir()):
                if has is None or has(f"{LIBRARY}/{platform.name}/{game.name}"):
                    went = mover.leftover(game)  # Unknown, or the cloud's under that name: never mixed with it
                else:
                    went = mover.move(game, library / platform.name / game.name)
                mover.note_for_qbittorrent(game, went)
            platform.rmdir()
    finally:
        if has is not None:
            has.close()
    old.rmdir()


def tell_apps(mover: Mover) -> None:
    """The apps' settings that name a folder of the layout before name it where it is now."""
    for relative, before, now in (
            (NEXTCLOUD_SETTINGS, f"{mover.user_home}/{NEXTCLOUD}", f"{mover.user_home}/{NEXTCLOUD_SHOWN}"),
            (LUDUSAVI_SETTINGS, f"{mover.user_home}/{PROTON_DRIVE}/", f"{mover.user_home}/")):
        settings = mover.home / relative
        if not settings.is_file():
            continue
        text = settings.read_text()
        new = text.replace(before, now)
        if new != text:
            settings.write_text(new)  # In place: its owner and mode stay
            log(f"~/{relative} names its folder where it is now")


def repoint_links(mover: Mover) -> None:
    before = f"{mover.user_home}/{PROTON_DRIVE}/"
    for relative in LINKS:
        link = mover.home / relative
        if link.is_symlink() and str(link.readlink()).startswith(before):
            target = f"{mover.user_home}/{str(link.readlink())[len(before):]}"
            staged = link.with_name(link.name + ".home-layout")
            staged.unlink(missing_ok=True)
            staged.symlink_to(target, target_is_directory=True)
            os.lchown(staged, *mover.owner)
            staged.rename(link)  # In one step: never missing
            log(f"~/{relative} -> {target}")


def set_aside_strays(mover: Mover) -> None:
    """What nothing mounts any more next to the kept folders goes to LEFTOVERS, before
    the cleanup would delete it."""
    for folder, kept in ((mover.home / "cloud", {Path(PROTON_DRIVE).name, Path(NEXTCLOUD).name}),
                         (mover.home / PROTON_DRIVE, set(SYNC_ONLY))):
        if folder.is_dir():
            for entry in sorted(folder.iterdir()):
                if entry.name not in kept:
                    mover.leftover(entry)


def main() -> None:
    mover = Mover(Path(sys.argv[1]))
    move_games(mover)
    tell_apps(mover)
    repoint_links(mover)
    set_aside_strays(mover)


if __name__ == "__main__":
    main()
