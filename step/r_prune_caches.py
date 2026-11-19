"""Prune the persistent package caches at the end of a successful build.

Every cache below lives in ``@persist`` and is shared by all builds, so nothing
in it is ever removed by rebuilding the image. Pruning keeps everything the
next build can reuse:

* pacman's cache: the two newest versions of every package (one to roll back).
* Patched package builds: the entry this build used and the newest other one.
* Paru's AUR checkouts: the git checkout, VCS mirrors, the sources the current
  recipe lists, the built archives of installed versions and the archives the
  AUR and Azahar caches point to. Old archives, sources of old versions and
  makepkg's extracted ``src``/``pkg`` trees are removed.
"""

import json
import logging
import shlex
import shutil
from pathlib import Path

from util.shell import CommandError, build_path, chroot, run_cmd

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
    clone_root = f"/home/{username}/.cache/paru/clone"
    root = build_path(clone_root)
    if not root.is_dir():
        return
    installed = _installed_versions()
    for checkout in sorted(path for path in root.iterdir() if path.is_dir()):
        if not (checkout / ".git").exists():
            continue
        tracked = _tracked_files(checkout)
        keep = tracked | _recipe_files(checkout) | _state_archives(checkout)
        for name in ("src", "pkg"):
            shutil.rmtree(checkout / name, ignore_errors=True)
        for path in checkout.iterdir():
            # Directories are the git metadata and VCS source mirrors.
            if not path.is_file() or path.name in keep or path.name.startswith("."):
                continue
            if _is_package_archive(path.name):
                if _archive_is_installed(path.name, installed):
                    continue
            elif path.name.startswith("x86-64-setup-"):
                continue  # cache state of step/ha_azahar_cache.py, step/hb_aur_cache.py
            path.unlink()


def _installed_versions() -> dict[str, str]:
    result = chroot("pacman -Q")
    return dict(line.split() for line in result.output.splitlines() if line.strip())


def _tracked_files(checkout: Path) -> set[str]:
    # The checkout belongs to the user; this runs as root on the host.
    result = run_cmd(
        f"git -c safe.directory='*' -C {shlex.quote(str(checkout))} ls-files"
    )
    return {line for line in result.output.splitlines() if "/" not in line}


def _recipe_files(checkout: Path) -> set[str]:
    """Files the current recipe downloads or ships (from ``.SRCINFO``)."""
    try:
        lines = (checkout / ".SRCINFO").read_text().splitlines()
    except OSError:
        # Without the recipe nothing can be told apart: keep every source.
        return {path.name for path in checkout.iterdir() if not _is_package_archive(path.name)}
    files = set()
    for line in lines:
        key, separator, value = line.strip().partition(" = ")
        if not separator:
            continue
        if key == "source" or key.startswith("source_"):
            files.add(_source_filename(value))
        elif key in ("install", "changelog"):
            files.add(value)
    return files


def _source_filename(source: str) -> str:
    """The local file name makepkg uses for a ``source`` entry."""
    if "::" in source:
        return source.split("::", 1)[0]
    url = source.split("#", 1)[0].rstrip("/")
    return url.rsplit("/", 1)[-1]


def _state_archives(checkout: Path) -> set[str]:
    """Archives the AUR and Azahar caches will install without rebuilding."""
    names = set()
    for state_file in checkout.glob("x86-64-setup-*.json"):
        try:
            state = json.loads(state_file.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(state.get("archive"), str):
            names.add(state["archive"])
        packages = state.get("packages")
        if isinstance(packages, dict):
            names.update(name for name in packages.values() if isinstance(name, str))
    return {name for name in names if Path(name).name == name} | {
        f"{name}.sig" for name in names
    }


def _is_package_archive(name: str) -> bool:
    return ".pkg.tar" in name


def _archive_is_installed(name: str, installed: dict[str, str]) -> bool:
    """Whether ``name-version-arch.pkg.tar.*`` (or its .sig) is installed."""
    stem = name.split(".pkg.tar", 1)[0]
    parts = stem.rsplit("-", 3)
    if len(parts) != 4:
        return True  # unknown layout: keep it
    package, version, release, _arch = parts
    current = installed.get(package)
    if current is None:
        return False
    # File names may carry the epoch (1:2.0-1) or omit it.
    return f"{version}-{release}" in (current, current.split(":", 1)[-1])
