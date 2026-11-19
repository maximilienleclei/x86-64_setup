"""Reuse Azahar's split packages for 30 days between successful Git checks."""

import json
import logging
import shlex
import time
from pathlib import Path

from util.shell import build_path, chroot

AZAHAR_PACKAGES = ("azahar-git", "libretro-azahar-git")
_MAX_AGE = 30 * 24 * 60 * 60
logger = logging.getLogger(__name__)


def _renamed_state(cache: Path, name: str) -> Path:
    """The cache's state file x86-64-setup-<name>; one written before the repo's
    rename (arch-setup-<name>) is renamed first, so the cache is still a hit.
    (Remove once every machine has built after the rename.)"""
    state = cache / f"x86-64-setup-{name}"
    old = cache / f"arch-setup-{name}"
    if not state.exists() and old.exists():
        old.replace(state)
    return state


def _cached_paths(cache: Path, now: float) -> list[Path] | None:
    try:
        state = json.loads(_renamed_state(cache, "monthly.json").read_text())
        age = now - state["checked_at"]
        if not 0 <= age < _MAX_AGE:
            return None
        paths = []
        for package in AZAHAR_PACKAGES:
            name = state["packages"][package]
            if not isinstance(name, str) or Path(name).name != name:
                return None
            path = cache / name
            if not path.is_file() or path.stat().st_size == 0:
                return None
            paths.append(path)
        return paths
    except (OSError, ValueError, KeyError, TypeError):
        return None


def install_azahar(username: str, paru_install) -> None:
    # This directory is already persisted by the normal Paru cache bind mount.
    target_cache = Path(f"/home/{username}/.cache/paru/clone/azahar-git")
    cache = build_path(str(target_cache))
    paths = _cached_paths(cache, time.time())
    if paths:
        logger.info("Reusing cached Azahar packages; Git checks occur every 30 days")
        # pacman can resolve repository dependencies, but cubeb is an AUR
        # runtime dependency and is absent from a fresh build root.
        paru_install(["cubeb"], username)
        command = "pacman -U --noconfirm " + " ".join(
            shlex.quote(str(target_cache / path.name)) for path in paths
        )
        # Never suppress dependency or archive errors, or advance the timestamp
        # simply because a cached package was installed again.
        chroot(command)
        return

    logger.info("Checking Azahar Git packages (monthly cache expired or unavailable)")
    paru_install(list(AZAHAR_PACKAGES), username)
    installed = chroot("pacman -Q " + " ".join(AZAHAR_PACKAGES))
    versions = dict(line.split() for line in installed.output.splitlines())
    packages = {}
    for package in AZAHAR_PACKAGES:
        # Select the version actually installed, never a stale archive based on
        # lexicographic order or filesystem timestamps. Exclude detached signatures.
        prefix = f"{package}-{versions[package]}-"
        candidates = [
            path for path in cache.iterdir()
            if path.name.startswith(prefix) and ".pkg.tar." in path.name
            and not path.name.endswith(".sig") and path.is_file()
        ]
        if len(candidates) != 1:
            logger.warning("No unambiguous cached archive for %s; leaving monthly timer unchanged", package)
            return
        packages[package] = candidates[0].name

    state = {"checked_at": time.time(), "packages": packages}
    temporary = cache / "x86-64-setup-monthly.json.tmp"
    temporary.write_text(json.dumps(state) + "\n")
    temporary.replace(cache / "x86-64-setup-monthly.json")
