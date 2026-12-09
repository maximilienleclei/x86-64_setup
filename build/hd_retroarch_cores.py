"""Download RetroArch's cores from libretro's buildbot (``config/emulator.toml``'s ``cores``).

The Android devices download theirs from the same buildbot, built from the
same commits the same night, so a save state made on either loads on the
other (as long as both took their cores around the same time). Each core is
kept in the persisted Paru cache with the buildbot index's checksum it was
downloaded for: while the index lists the same one it is not downloaded again,
and when the buildbot can't be reached the last good copy is used. The index
only tells a change: it can list a newer build than the archive it serves
(PPSSPP's on 2026-12-01), and the archive's own checksum (checked by zipfile)
already catches a broken download.
"""

import io
import logging
import struct
import time
import urllib.request
import zipfile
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


def _download(core: str) -> bytes:
    """The core ``core``; zipfile checks it against the archive's checksum."""
    name = f"{core}_libretro.so"
    with zipfile.ZipFile(io.BytesIO(_fetch(f"{BUILDBOT}/{name}.zip"))) as archive:
        return archive.read(name)


def _core(cache: Path, core: str, index: dict[str, int]) -> Path:
    """A good copy of ``core`` in ``cache``: the buildbot's current one when it can be had.

    ``<core>.so`` is the copy, ``<core>.index`` the index checksum it was
    downloaded for.
    """
    path, listed = cache / f"{core}.so", cache / f"{core}.index"
    crc = index.get(f"{core}_libretro.so.zip")
    if crc is not None:
        if path.is_file() and listed.is_file() and listed.read_text() == f"{crc:08x}":
            return path
        try:
            partial = cache / f"{core}.part"
            partial.write_bytes(_download(core))
            partial.replace(path)
            listed.write_text(f"{crc:08x}")
            return path
        except (OSError, zipfile.BadZipFile, KeyError) as error:
            logger.warning(f"Cannot download the {core} core: {error}")
    elif index:
        logger.warning(f"The buildbot has no {core} core any more")
    if not path.is_file():
        raise RuntimeError(f"No {core} core: not downloadable from {BUILDBOT} and none cached")
    logger.warning(f"Using the cached {core} core")
    return path


_PT_GNU_STACK = 0x6474E551
_PF_X = 1


def _without_executable_stack(data: bytes) -> bytes:
    """``data``, a 64-bit little-endian ELF library, no longer asking for an executable stack.

    glibc refuses to load a library that asks for one. The buildbot's melonDS
    does (2026-12-01), from an assembly file without a stack note, not
    because it runs code on its stack: Arch's build of the same code doesn't.
    """
    if data[:6] != b"\x7fELF\x02\x01":
        return data
    patched = bytearray(data)
    (phoff,) = struct.unpack_from("<Q", data, 0x20)
    phentsize, phnum = struct.unpack_from("<HH", data, 0x36)
    for header in range(phoff, phoff + phentsize * phnum, phentsize):
        kind, flags = struct.unpack_from("<II", data, header)
        if kind == _PT_GNU_STACK and flags & _PF_X:
            struct.pack_into("<I", patched, header + 4, flags & ~_PF_X)
    return bytes(patched)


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
        installed.write_bytes(_without_executable_stack(_core(cache, core, index).read_bytes()))
        installed.chmod(0o644)
    chroot(f"chown -R {username}:{username} {cache_path}")
