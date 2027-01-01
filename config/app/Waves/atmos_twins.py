#!/usr/bin/python
"""Which Dolby Atmos tracks of the music library are another version of a stereo track, and Jellyfin's view of them.

Waves saves an album's Dolby Atmos version and its lossless one side by side in one folder
(<Artist>/<Album>/<NN>. <Title>.m4a and .flac). A track in both versions is a pair of twins: the
.flac is what every Jellyfin client plays, the .m4a what legion's plays when the soundbar's rear
speakers are on (config/app/Jellyfin Desktop/atmos_proxy.py, which finds twins with twins() too).

Twins are matched inside the album's folder, in this order, each track paired once:
1. the same name (the .m4a and .flac of "07. Title");
2. the same title, whatever the track numbers (an edition with an extra track numbers the others
   differently), by its letters and digits alone ("T.G.I.F." and "T.G.I.F", which Waves saved
   without its last dot), when the title is in the folder once in each version (two "Intro"s on
   two discs pair only by name);
3. the same track number and length, within LENGTH_SECONDS ("Return Of The Moon Man" and
   "Return Of The Moon Man (Original Score)", one recording that TIDAL titles two ways).
An .m4a is a twin only if it is Dolby's (E-AC-3): an AAC one is a track of its own. A track in
one version only is not a twin, and stays listed.

Run as a script (by Waves's launcher once it has quit, config/app/Waves/Waves.sh), it writes in
each album folder with twins a .ignore that hides the .m4a twins from Jellyfin, which reads
.ignore files (Jellyfin 12: gitignore patterns, matched against the full path by the Ignore 0.2.1
library). A folder without twins gets none, and loses one this script wrote; any other .ignore
is someone's own and is left as it is. Written only when it changes: Proton Drive syncs it.
"""

import re
import sys
from pathlib import Path

LIBRARY = Path("/home/max/consume/listen/content")
IGNORE = ".ignore"
HEADER = "# The Dolby Atmos versions of the tracks beside them, left out of Jellyfin (config/app/Waves/atmos_twins.py)"
_NAME = re.compile(r"^((?:\d+-)?\d+)\. (.+)$")  # "1-07. Title" or "07. Title"
LENGTH_SECONDS = 2.0


def is_atmos(track: Path) -> bool:
    """An .m4a of Dolby audio (E-AC-3, which Waves's Atmos is)."""
    try:
        from mutagen.mp4 import MP4
        return MP4(track).info.codec == "ec-3"
    except Exception:  # noqa: BLE001 - not readable: not taken for a twin
        return False


def length(track: Path) -> float | None:
    """The track's length in seconds, None if it can't be read."""
    try:
        from mutagen import File
        return File(track).info.length
    except Exception:  # noqa: BLE001 - not readable: no length to pair it by
        return None


def _number(name: str) -> str | None:
    match = _NAME.match(Path(name).stem)
    return match.group(1) if match else None


def _title(name: str) -> str:
    stem = Path(name).stem
    match = _NAME.match(stem)
    return "".join(c for c in (match.group(2) if match else stem).casefold() if c.isalnum())


def twins(folder: Path) -> dict[str, str]:
    """The folder's pairs of twins: each .flac's name to its Atmos .m4a's."""
    try:
        names = [p.name for p in folder.iterdir() if p.is_file()]
    except OSError:
        return {}
    flacs = sorted(n for n in names if n.lower().endswith(".flac"))
    m4as = sorted(n for n in names if n.lower().endswith(".m4a"))
    if not flacs or not m4as:
        return {}
    pairs: dict[str, str] = {}

    def pair(matches) -> None:
        for m4a in [n for n in m4as if n not in pairs.values()]:
            flac = next((n for n in flacs if n not in pairs and matches(n, m4a)), None)
            if flac is not None:
                pairs[flac] = m4a

    pair(lambda flac, m4a: Path(flac).stem == Path(m4a).stem)
    flac_titles = [_title(n) for n in flacs]
    m4a_titles = [_title(n) for n in m4as]
    pair(lambda flac, m4a: _title(flac) == _title(m4a)
         and flac_titles.count(_title(m4a)) == 1 and m4a_titles.count(_title(m4a)) == 1)

    def same_length(flac: str, m4a: str) -> bool:
        a, b = length(folder / flac), length(folder / m4a)
        return a is not None and b is not None and abs(a - b) <= LENGTH_SECONDS

    pair(lambda flac, m4a: _number(flac) is not None and _number(flac) == _number(m4a) and same_length(flac, m4a))
    return {flac: m4a for flac, m4a in sorted(pairs.items()) if is_atmos(folder / m4a)}


def pattern(name: str) -> str:
    """A .ignore line matching the file name alone, in any folder below the .ignore.

    The Ignore library turns a pattern into a regular expression escaping only "." and "+", and a
    "?" or "*" there brings in a "/", after which it no longer anchors the name at a folder's start
    ("1-01. A.m4a" would hide "2-01. A.m4a" too). So every character but an ASCII letter, digit or
    space is written as the regular expression's \\uXXXX escape (UTF-16, as .NET's strings are):
    no glob or regex character is left, and the pattern matches (^|/)<name>(/.*)?$ exactly.
    """
    out = []
    for char in name:
        if char.isascii() and (char.isalnum() or char == " "):
            out.append(char)
        else:
            data = char.encode("utf-16-be")
            out.extend(f"\\u{data[i] << 8 | data[i + 1]:04X}" for i in range(0, len(data), 2))
    return "".join(out)


def ignore_text(pairs: dict[str, str]) -> str:
    # ".ignore" matches only the file itself: one valid pattern always there, since a .ignore
    # without any hides everything below it.
    lines = [HEADER, IGNORE] + [pattern(m4a) for m4a in sorted(pairs.values())]
    return "\n".join(lines) + "\n"


def update(folder: Path) -> None:
    """Write, rewrite or remove the folder's .ignore as its twins say."""
    ignore = folder / IGNORE
    try:
        current = ignore.read_text(encoding="utf-8")
    except FileNotFoundError:
        current = None
    if current is not None and not current.startswith(HEADER):
        return  # Someone's own
    pairs = twins(folder)
    if not pairs:
        if current is not None:
            ignore.unlink()
        return
    wanted = ignore_text(pairs)
    if current != wanted:
        temporary = folder / (IGNORE + ".new")
        temporary.write_text(wanted, encoding="utf-8")
        temporary.replace(ignore)


def main() -> int:
    if not LIBRARY.is_dir():
        return 0
    for artist in sorted(p for p in LIBRARY.iterdir() if p.is_dir()):
        for album in sorted(p for p in artist.iterdir() if p.is_dir()):
            try:
                update(album)
            except OSError as error:
                print(f"Waves: left the .ignore of {album} as it is: {error}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
