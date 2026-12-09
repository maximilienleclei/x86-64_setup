"""Prune the persistent package caches at the end of a successful build.

Every cache below lives in ``@persist`` and is shared by all builds, so nothing
in it is ever removed by rebuilding the image. Pruning keeps everything the
next build can reuse:

* pacman's cache: the two newest versions of every package (one to roll back).
* Patched package builds: the entry this build used and the newest other one.
* The AUR checkouts that earlier builds left in ``~/.cache/paru/clone``: removed
  whole, since nothing is installed from the AUR any more. The build cache's
  own folders (``x86-64-setup-*``: recipes, releases, RetroArch cores) are not
  checkouts and stay.
"""

import logging
import shutil
from pathlib import Path

from util.shell import CommandError, build_path, chroot

logger = logging.getLogger(__name__)

_PATCHED_CACHE = "/var/cache/pacman/pkg/arch-setup-patched"
_PATCHED_STATE = "/var/lib/arch-setup"
_PATCHED_ENTRIES_KEPT = 2


def r_prune_caches(username: str) -> None:
    """Remove cache contents that no future build can reuse (best effort)."""
    for prune in (_prune_pacman_cache, _prune_patched_cache):
        _best_effort(prune)
    _best_effort(lambda: _prune_aur_checkouts(username))


def _best_effort(prune) -> None:
    # A cache that was not pruned only costs disk space; never fail a build
    # that already succeeded because of it.
    try:
        prune()
    except (CommandError, OSError, ValueError) as error:
        logger.warning("Cache pruning skipped: %s", error)


def _prune_pacman_cache() -> None:
    chroot("pacman -S --needed --noconfirm pacman-contrib")
    # Without --min-atime/--min-mtime paccache only looks at the top level of
    # the cache, so the patched package entries in subdirectories are safe.
    chroot("paccache --remove --keep 2")


def _prune_patched_cache() -> None:
    root = build_path(_PATCHED_CACHE)
    if not root.is_dir():
        return
    for package in sorted(path for path in root.iterdir() if path.is_dir()):
        current = _current_patched_key(package.name)
        entries = []
        for entry in package.iterdir():
            if entry.name.startswith(".publish."):
                # Staging directory of an interrupted publish.
                shutil.rmtree(entry)
            elif entry.is_dir():
                entries.append(entry)
        # Order by the archive's own time: removing ``previous`` below changes
        # the directory's modification time.
        newest = sorted(entries, key=_entry_time, reverse=True)
        kept = {entry.name for entry in newest[:_PATCHED_ENTRIES_KEPT]}
        if current:
            kept.add(current)
        for entry in entries:
            if entry.name not in kept:
                shutil.rmtree(entry)
            else:
                # The entry replaced when a corrupt archive was rebuilt.
                shutil.rmtree(entry / "previous", ignore_errors=True)


def _entry_time(entry: Path) -> float:
    archive = entry / "package.pkg.tar"
    return (archive if archive.is_file() else entry).stat().st_mtime


def _current_patched_key(package: str) -> str | None:
    """The cache key recorded by this build's helper (``source|patch|version|key``)."""
    try:
        fields = build_path(f"{_PATCHED_STATE}/{package}.state").read_text().strip().split("|")
    except OSError:
        return None
    return fields[3] if len(fields) >= 4 and fields[3] else None


def _prune_aur_checkouts(username: str) -> None:
    root = build_path(f"/home/{username}/.cache/paru/clone")
    if not root.is_dir():
        return
    for checkout in sorted(path for path in root.iterdir() if path.is_dir()):
        if (checkout / ".git").exists():
            shutil.rmtree(checkout)
