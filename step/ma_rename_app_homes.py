"""Move ``~/app`` homes to their new names (``RENAMED_APP_HOMES``, config/apps.py).

~/app is the persisted folder itself (bind-mounted into the build), so this
moves the running system's data too. A link is left at the old name, so its
programs keep working until the reboot into the new system, whose
``x86-64-setup-remove-old-app-links.service`` removes the links.

Programs record their home's absolute path in links (Claude's and Codex's
binaries, steamcmd's ``.steam/root``) and files (venv scripts, install
records, steamcmd's library list): those inside the moved folder are
rewritten. Logs and session transcripts keep the old path.
"""

import logging
import os
import re
import shutil
from pathlib import Path

from config.apps import RENAMED_APP_HOMES
from util.shell import build_path, chroot, copy_project_file, write_file

logger = logging.getLogger(__name__)

OLD_NAMES_FILE = "/etc/x86-64-setup/renamed-app-homes"

# Folders whose files are records of the past, or too many to read.
_SKIPPED_DIRS = frozenset(
    {"logs", "sessions", "projects", "shell_snapshots", "file-history", "node_modules", "_logs", "tmp", "index-v2"}
)
_SKIPPED_SUFFIXES = (".jsonl", ".log", ".db", ".sqlite", ".sqlite3", ".gz", ".zip")
_MAX_REWRITTEN_SIZE = 4 * 1024 * 1024


def rename_app_homes(username: str) -> None:
    """Rename each old ``~/app`` home of this machine (see the module docstring)."""
    app_dir = build_path(f"/home/{username}/app")
    for old, new in RENAMED_APP_HOMES.items():
        _rename(app_dir, username, old, new)
    write_file(build_path(OLD_NAMES_FILE), "".join(f"{old}\n" for old in RENAMED_APP_HOMES))
    copy_project_file(
        "config/app_homes/remove_old_app_links.sh",
        build_path("/usr/local/bin/x86-64-setup-remove-old-app-links"),
        mode=0o755,
    )
    unit = "x86-64-setup-remove-old-app-links.service"
    copy_project_file(f"config/app_homes/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    chroot(f"systemctl enable {unit}")


def _rename(app_dir: Path, username: str, old: str, new: str) -> None:
    source, target = app_dir / old, app_dir / new
    if source.is_symlink() or not source.is_dir():
        return  # Done by an earlier build, or never used on this machine.
    owner = source.stat()
    if target.exists():
        if old == "steamcmd" and not (target / ".steam").exists():
            # SteamCMD is an older install of the program itself, unused:
            # steamcmd (its home, with the logins) takes its place.
            shutil.rmtree(target)
        elif old == "SyncthingTray":
            _merge(source, target)
            _link_old_name(source, new, owner)
            logger.info("Merged ~/app/%s into ~/app/%s", old, new)
            return
        else:
            raise RuntimeError(f"Cannot rename ~/app/{old}: ~/app/{new} exists too")
    source.rename(target)
    _repoint(target, f"/home/{username}/app/{old}", f"/home/{username}/app/{new}")
    _link_old_name(source, new, owner)
    logger.info("Renamed ~/app/%s to ~/app/%s", old, new)


def _merge(source: Path, target: Path) -> None:
    """Move what ``target`` lacks from ``source`` into it, then drop ``source``."""
    for path in sorted(source.rglob("*")):
        destination = target / path.relative_to(source)
        if path.is_dir() and not path.is_symlink():
            destination.mkdir(exist_ok=True)
            shutil.copystat(path, destination)
        elif not destination.exists() and not destination.is_symlink():
            os.rename(path, destination)
    shutil.rmtree(source)


def _link_old_name(source: Path, new: str, owner: os.stat_result) -> None:
    source.symlink_to(new)
    os.lchown(source, owner.st_uid, owner.st_gid)


def _repoint(root: Path, old: str, new: str) -> None:
    """Point the links and files under ``root`` that name ``old`` at ``new``."""
    pattern = re.compile(re.escape(old.encode()) + rb"(?![A-Za-z0-9_.+-])")
    for directory, dirs, files in os.walk(root):
        here = Path(directory)
        links = [d for d in dirs if (here / d).is_symlink()]  # Links to folders
        dirs[:] = [d for d in dirs if d not in _SKIPPED_DIRS and d not in links]
        for name in files + links:
            path = here / name
            if path.is_symlink():
                _repoint_link(path, old, new)
            elif not name.endswith(_SKIPPED_SUFFIXES) and path.is_file():
                _repoint_file(path, pattern, new.encode())


def _repoint_link(path: Path, old: str, new: str) -> None:
    link = os.readlink(path)
    if link != old and not link.startswith(old + "/"):
        return
    owner = path.lstat()
    path.unlink()
    path.symlink_to(new + link[len(old):])
    os.lchown(path, owner.st_uid, owner.st_gid)


def _repoint_file(path: Path, pattern: re.Pattern[bytes], new: bytes) -> None:
    if path.stat().st_size > _MAX_REWRITTEN_SIZE:
        return
    content = path.read_bytes()
    if b"\0" in content[:8192]:
        return
    rewritten = pattern.sub(new.replace(b"\\", b"\\\\"), content)
    if rewritten != content:
        with path.open("r+b") as file:  # In place: owner and mode stay
            file.write(rewritten)
            file.truncate()
