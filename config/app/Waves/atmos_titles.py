#!/usr/bin/python
"""Take "Dolby Atmos" out of the music library's track titles, after Waves has saved them.

Some releases on TIDAL name their Atmos tracks so ("Gone (Dolby Atmos)", "Song (Album
Version / Dolby Atmos)"), and Waves copies titles as they are; the Atmos and lossless
versions of one album, side by side in its folder, then carry different titles. Waves has
no setting for it: its launcher (config/app/Waves/Waves.sh) runs this once Waves has quit.

A track's file name holds its title, so only the files whose name says "Dolby Atmos" are
opened: their title tag loses it (in place: mutagen rewrites the tags, never the audio),
then the file is renamed to match. A name already taken is left alone.
"""

import re
import sys
from pathlib import Path

LIBRARY = Path("/home/max/consume/listen/content")
AUDIO = {".m4a", ".flac"}
_MARK = [
    re.compile(r"\s*[(\[]\s*Dolby Atmos\s*[)\]]", re.IGNORECASE),  # "Gone (Dolby Atmos)"
    re.compile(r"\s*(?:/|-|–)\s*Dolby Atmos(?=\s*[)\]])", re.IGNORECASE),  # "(Album Version / Dolby Atmos)"
    re.compile(r"\s*(?:-|–)\s*Dolby Atmos$", re.IGNORECASE),  # "Gone - Dolby Atmos"
]


def clean(title: str) -> str:
    for mark in _MARK:
        title = mark.sub("", title)
    return title.strip()


def retitle(track: Path) -> bool:
    """Its title tag without the mark; True when it changed."""
    if track.suffix.lower() == ".m4a":
        from mutagen.mp4 import MP4
        audio, key = MP4(track), "\xa9nam"
    else:
        from mutagen.flac import FLAC
        audio, key = FLAC(track), "title"
    titles = audio.tags.get(key, []) if audio.tags is not None else []
    cleaned = [clean(t) for t in titles]
    if cleaned == list(titles):
        return False
    audio.tags[key] = cleaned
    audio.save()
    return True


def main() -> int:
    if not LIBRARY.is_dir():
        return 0
    for track in sorted(LIBRARY.rglob("*")):
        if track.suffix.lower() not in AUDIO or "dolby atmos" not in track.stem.lower() or not track.is_file():
            continue
        try:
            retitle(track)
        except Exception as error:  # noqa: BLE001 - one bad file must not stop the rest
            print(f"Waves: left the title of {track} as it is: {error}", file=sys.stderr)
            continue
        renamed = track.with_name(clean(track.stem) + track.suffix)
        if renamed != track and not renamed.exists():
            track.rename(renamed)
    return 0


if __name__ == "__main__":
    sys.exit(main())
