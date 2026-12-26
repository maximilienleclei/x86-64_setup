"""Gets a game's prefix ready for the Proton build it is about to play with: run in the game's command, before it.

    proton_prefix.py     (env: PROTONPATH, WINEPREFIX)

A newer build upgrades a prefix by itself, but an older one can't always play in what a newer one made. So before
another build gets the prefix, Windows' own part of it (SYSTEM) is copied to ~/app/Proton/prefix_kept/<game>/<build>;
going back to a build puts its copy back. Only that part, both ways: the user's folders, the programs and user.reg
(where Unity games keep their progress) stay as they are, so going back never brings older saves with it.
Copies share their blocks with the originals (btrfs reflinks): made at once, next to no room.
A game's first start makes its (empty) prefix folder, as Steam makes a game's compatdata: Proton started without
umu (a Steam game, play/config.py) fills it but won't make it.
Standard library only: runs in the game's command. Whatever goes wrong, the game starts."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from play.proton import version_in, version_key  # noqa: E402

# Windows' own part of a prefix. config_info last: it names the build, so a copy put back halfway is put back again
SYSTEM = ("drive_c/windows", "system.reg", "userdef.reg", "tracked_files", "installscripts.json", "version",
          "config_info")
KEPT_BUILDS = 3
STAGING = ".proton_prefix.partial"


def _copy(source: Path, target: Path):
    target.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cp", "-a", "--reflink=auto", "--", str(source), str(target)], check=True)


def _remove(path: Path):
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _copy_system(source: Path, target: Path):
    _remove(target)
    for name in SYSTEM:
        if (source / name).exists():
            _copy(source / name, target / name)


def _put_back(kept: Path, prefix: Path):
    staging = prefix / STAGING
    _copy_system(kept, staging)
    for name in SYSTEM:
        _remove(prefix / name)
        if (staging / name).exists():
            (prefix / name).parent.mkdir(parents=True, exist_ok=True)
            (staging / name).rename(prefix / name)
    _remove(staging)


def prepare(prefix: Path, version: str, kept_root: Path):
    """prefix is about to be used with version (a build's folder name); kept_root: the game's kept copies."""
    last = version_in(prefix)
    half_done = (prefix / STAGING).exists()  # Stopped while putting a copy back: what's there isn't last's
    if not last or (last == version and not half_done):
        return
    if not half_done:
        print(f"Proton: {last} -> {version}, keeping Windows' own files of {last}", flush=True)
        partial = kept_root / f".{last}.partial"
        _copy_system(prefix, partial)
        _remove(kept_root / last)
        partial.rename(kept_root / last)
    kept = kept_root / version
    # Not when going to a newer build: it upgrades what's there (its copy may be older than installers run since)
    if (kept / "config_info").is_file() and (half_done or version_key(version) < version_key(last)):
        print(f"Proton: Windows' own files of {version} put back (saves stay as they are)", flush=True)
        _put_back(kept, prefix)
    elif half_done:
        _remove(prefix / STAGING)
    others = sorted((d for d in kept_root.iterdir() if d.name not in (last, version)), key=lambda d: version_key(d.name))
    for old in others[:max(0, len(others) - (KEPT_BUILDS - 2))]:
        _remove(old)


def main() -> int:
    try:
        prefix, build = Path(os.environ["WINEPREFIX"]), Path(os.environ["PROTONPATH"])
        prefix.mkdir(parents=True, exist_ok=True)
        prepare(prefix, build.name, prefix.parent.with_name("prefix_kept") / prefix.name)
    except Exception as e:  # noqa: BLE001 (Never keep the game from starting)
        print(f"Proton prefix: {e}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
