"""Move ``~/app`` homes to their new names (``RENAMED_APP_HOMES``, config/apps.py).

~/app is the persisted folder itself (bind-mounted into the build), so this
moves the running system's data too. A link is left at the old name, so its
programs keep working until the reboot into the new system, whose
``x86-64-setup-remove-old-app-links.service`` removes the links.

Programs record their home's absolute path in links (Claude's and Codex's
binaries, steamcmd's ``.steam/root``) and files (venv scripts, install
records, steamcmd's library list, the library path of llama.cpp's binaries):
those inside the moved folder are rewritten. Logs and session transcripts
keep the old path. A new name may be a path ("local_ai_inference/llama.cpp").
"""

import logging
import os
import re
import shlex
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
    # Every folder follows every rename: local_ai_inference's records name llama.cpp.
    home_app = f"/home/{username}/app"  # ~/app as its programs see it
    paths = {f"{home_app}/{old}": f"{home_app}/{new}" for old, new in RENAMED_APP_HOMES.items()}
    for old, new in RENAMED_APP_HOMES.items():
        _rename(app_dir, old, new, paths, home_app)
    write_file(build_path(OLD_NAMES_FILE), "".join(f"{old}\n" for old in RENAMED_APP_HOMES))
    copy_project_file(
        "config/setup/app_homes/remove_old_app_links.sh",
        build_path("/usr/local/bin/x86-64-setup-remove-old-app-links"),
        mode=0o755,
    )
    unit = "x86-64-setup-remove-old-app-links.service"
    copy_project_file(f"config/setup/app_homes/{unit}", build_path(f"/etc/systemd/system/{unit}"))
    chroot(f"systemctl enable {unit}")


def _rename(app_dir: Path, old: str, new: str, paths: dict[str, str], home_app: str) -> None:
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
    if not target.parent.exists():
        target.parent.mkdir(parents=True)
        os.chown(target.parent, owner.st_uid, owner.st_gid)
    source.rename(target)
    _repoint(target, f"{home_app}/{new}", paths)
    _link_old_name(source, new, owner)
    logger.info("Renamed ~/app/%s to ~/app/%s", old, new)


def _merge(source: Path, target: Path) -> None:
    """Move what ``target`` lacks from ``source`` into it, then drop ``source``."""
    for path in sorted(source.rglob("*")):
        destination = target / path.relative_to(source)
        if path.is_dir() and not path.is_symlink():
            if not destination.exists():
                destination.mkdir()
                # Made by root here: the owner too, not only the mode, or the user's programs can't write in it
                owner = path.stat()
                os.chown(destination, owner.st_uid, owner.st_gid)
                shutil.copystat(path, destination)
        elif not destination.exists() and not destination.is_symlink():
            os.rename(path, destination)
    shutil.rmtree(source)


def _link_old_name(source: Path, new: str, owner: os.stat_result) -> None:
    source.symlink_to(new)
    os.lchown(source, owner.st_uid, owner.st_gid)


def _repoint(root: Path, new: str, paths: dict[str, str]) -> None:
    """Point the links and files under ``root`` (now at ``new``) that name an
    old path of ``paths`` at its new one."""
    olds = sorted(paths, key=len, reverse=True)
    pattern = re.compile(b"(" + b"|".join(re.escape(o.encode()) for o in olds) + rb")(?![A-Za-z0-9_.+-])")
    binaries: list[str] = []
    for directory, dirs, files in os.walk(root):
        here = Path(directory)
        links = [d for d in dirs if (here / d).is_symlink()]  # Links to folders
        dirs[:] = [d for d in dirs if d not in _SKIPPED_DIRS and d not in links]
        for name in files + links:
            path = here / name
            if path.is_symlink():
                _repoint_link(path, paths)
            elif _is_linked_binary(path, pattern):
                binaries.append(new + "/" + str(path.relative_to(root)))
            elif not name.endswith(_SKIPPED_SUFFIXES) and path.is_file():
                _repoint_file(path, pattern, paths)
    for binary in binaries:
        _repoint_library_path(binary, paths)


def _moved(path: str, paths: dict[str, str]) -> str:
    """``path`` at its new place, when it is under an old one."""
    for old in sorted(paths, key=len, reverse=True):
        if path == old or path.startswith(old + "/"):
            return paths[old] + path[len(old):]
    return path


def _is_linked_binary(path: Path, pattern: re.Pattern[bytes]) -> bool:
    """An executable or shared library (not an object file) that names an old path."""
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as file:
        header = file.read(18)
    if header[:4] != b"\x7fELF" or header[16] not in (2, 3):  # ET_EXEC, ET_DYN
        return False
    return pattern.search(path.read_bytes()) is not None


def _repoint_library_path(binary: str, paths: dict[str, str]) -> None:
    """Rewrite the library search path (RUNPATH) of ``binary`` (its path in the new system)."""
    quoted = shlex.quote(binary)
    # The output may start with arch-chroot's own notes: the path is the last line.
    current = (chroot(f"patchelf --print-rpath {quoted}").output.strip().splitlines() or [""])[-1]
    wanted = ":".join(_moved(entry, paths) for entry in current.split(":"))
    if wanted == current:
        return
    chroot(f"patchelf --set-rpath {shlex.quote(wanted)} {quoted}")


def _repoint_link(path: Path, paths: dict[str, str]) -> None:
    link = os.readlink(path)
    moved = _moved(link, paths)
    if moved == link:
        return
    owner = path.lstat()
    path.unlink()
    path.symlink_to(moved)
    os.lchown(path, owner.st_uid, owner.st_gid)


def _repoint_file(path: Path, pattern: re.Pattern[bytes], paths: dict[str, str]) -> None:
    if path.stat().st_size > _MAX_REWRITTEN_SIZE:
        return
    content = path.read_bytes()
    if b"\0" in content[:8192]:
        return
    rewritten = pattern.sub(lambda match: paths[match.group(1).decode()].encode(), content)
    if rewritten != content:
        with path.open("r+b") as file:  # In place: owner and mode stay
            file.write(rewritten)
            file.truncate()
