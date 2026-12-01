"""Download RetroArch's cores from libretro's buildbot (``config/emulator.toml``'s ``cores``).

The Android devices download theirs from the same buildbot, built from the
same commits the same night, so a save state made on either loads on the
other (as long as both took their cores around the same time). Each core is
checked against the buildbot's index (the CRC-32 of the core) and kept in the
persisted Paru cache: an unchanged core is not downloaded again, and when the
buildbot can't be reached the last good copy is used.
"""

import io
import logging
import shutil
import time
import urllib.request
import zipfile
import zlib
from pathlib import Path

from util.shell import build_path, chroot

logger = logging.getLogger(__name__)

BUILDBOT = "https://buildbot.libretro.com/nightly/linux/x86_64/latest"
CORE_DIR = "/usr/lib/libretro"
_ATTEMPTS = 3
_TIMEOUT = 120  # Seconds; MAME's archive is over 100 MB


def _cache_path(username: str) -> str:
    """Inside the persisted Paru cache, so a rebuild does not download it again."""
    return f"/home/{username}/.cache/paru/clone/x86-64-setup-libretro-cores"


def _fetch(url: str) -> bytes:
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "x86-64-setup"})
            with urllib.request.urlopen(request, timeout=_TIMEOUT) as response:
                return response.read()
        except OSError:
            if attempt == _ATTEMPTS:
                raise
            time.sleep(5 * attempt)
    raise AssertionError("unreachable")


def _index() -> dict[str, int]:
    """Archive name -> CRC-32 of the core inside it, from the buildbot's index."""
    index = {}
    for line in _fetch(f"{BUILDBOT}/.index-extended").decode().splitlines():
        fields = line.split()
        if len(fields) == 3:
            index[fields[2]] = int(fields[1], 16)
    return index


def _download(core: str, crc: int) -> bytes:
    """The core ``core``, checked against ``crc``."""
    name = f"{core}_libretro.so"
    with zipfile.ZipFile(io.BytesIO(_fetch(f"{BUILDBOT}/{name}.zip"))) as archive:
        data = archive.read(name)
    if zlib.crc32(data) != crc:
        raise ValueError(f"{name}: its CRC-32 is not the buildbot index's")
    return data


def _cached(cache: Path, core: str) -> list[Path]:
    """The cached copies of ``core``, newest first."""
    return sorted(cache.glob(f"{core}-*.so"), key=lambda path: path.stat().st_mtime, reverse=True)


def _core(cache: Path, core: str, index: dict[str, int]) -> Path:
    """A good copy of ``core`` in ``cache``: the buildbot's current one when it can be had."""
    crc = index.get(f"{core}_libretro.so.zip")
    if crc is not None:
        path = cache / f"{core}-{crc:08x}.so"
        try:
            if not path.is_file() or zlib.crc32(path.read_bytes()) != crc:
                partial = path.with_suffix(".part")
                partial.write_bytes(_download(core, crc))
                partial.replace(path)
            for old in _cached(cache, core):
                if old != path:
                    old.unlink()
            return path
        except (OSError, ValueError, zipfile.BadZipFile, KeyError) as error:
            logger.warning(f"Cannot download the {core} core: {error}")
    elif index:
        logger.warning(f"The buildbot has no {core} core any more")
    cached = _cached(cache, core)
    if not cached:
        raise RuntimeError(f"No {core} core: not downloadable from {BUILDBOT} and none cached")
    logger.warning(f"Using the cached {core} core {cached[0].name}")
    return cached[0]


def install_retroarch_cores(cores: list[str], username: str) -> None:
    """Put each core of ``cores`` in /usr/lib/libretro."""
    if not cores:
        return
    cache_path = _cache_path(username)
    cache = build_path(cache_path)
    cache.mkdir(parents=True, exist_ok=True)
    try:
        index = _index()
    except OSError as error:
        logger.warning(f"Cannot read the buildbot's index, using the cached cores: {error}")
        index = {}
    target = build_path(CORE_DIR)
    target.mkdir(parents=True, exist_ok=True)
    for core in cores:
        installed = target / f"{core}_libretro.so"
        shutil.copyfile(_core(cache, core, index), installed)
        installed.chmod(0o644)
    chroot(f"chown -R {username}:{username} {cache_path}")
