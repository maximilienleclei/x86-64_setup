#!/usr/bin/python
"""Take the edition labels out of the music library's album and track titles, after Waves.

TIDAL names some releases and tracks with what they are rather than what they're called:
"Gone (Dolby Atmos)", "Girls (Explicit Version)", "Man On The Moon (Album Version (Explicit) /
Dolby Atmos)", "After Hours (Deluxe)". Waves copies titles as they are, so the Atmos and
lossless versions of one album, side by side in its folder, carry different names. Waves has
no setting for it: its launcher (config/app/Waves/Waves.sh) runs this once Waves has quit.

A label (MARK) is a part of a bracket that holds one of the keywords: Dolby Atmos, MQA,
Explicit, Deluxe, Album Version, Anniversary, Bonus, Expanded, Édition ultime; or is just "Main".
A part is a whole bracket, or one piece of it between "/", ",", " - "; a final " - " part of
the title counts too, and a final " édition ultime" in no bracket ("Civilisation édition
ultime"). So "(5 Year Anniversary Edition)" goes, and "(Acoustic Demo - Dolby Atmos)" becomes
"(Acoustic Demo)". What names another recording ("Demo", "Remix", "Live", "og version", a year)
or the "Original" of a remastered album stays.

Names hold the titles (<Artist>/<Album>/<NN>. <Title>.<ext>), so only what a name says is
labelled is opened. An album folder so named gets the album tag of each of its tracks
cleaned and is renamed; when the clean name is a folder already (its other edition), its
files move in, a file whose name is taken there staying where it was (a cover.jpg already
there is kept, the other one deleted). A track so named gets its title tag cleaned, then the
file renamed, unless that name is taken. Tags are rewritten in place (mutagen), never the audio.
"""

import re
import sys
from pathlib import Path

LIBRARY = Path("/home/max/consume/listen/content")
AUDIO = {".m4a", ".flac"}
KEYWORD = r"(?:Dolby Atmos|MQA|Explicit|Deluxe|Album Version|Anniversary|Bonus|Expanded|[ÉE]dition ultime)"
_PART = r"(?:(?!\s[-–]\s)[^()\[\]/,])"  # A character of one part of a bracket
MARK = rf"(?:{_PART}*?\b{KEYWORD}\b{_PART}*?|Main)"
_SEP = r"(?:/|,|\s[-–]\s)"
_LABELS = [
    re.compile(rf"\s*[(\[]\s*{MARK}\s*[)\]]", re.IGNORECASE),  # "Gone (Dolby Atmos)"
    re.compile(rf"\s*{_SEP}\s*{MARK}(?=\s*[)\]])", re.IGNORECASE),  # "(Album Version / Dolby Atmos)"
    re.compile(rf"(?<=[(\[])\s*{MARK}\s*{_SEP}\s*", re.IGNORECASE),  # "(Explicit - Remastered)"
    re.compile(rf"\s+[-–]\s+{MARK}$", re.IGNORECASE),  # "Gone - Dolby Atmos"
    re.compile(r"\s+[ÉE]dition ultime$", re.IGNORECASE),  # "Civilisation édition ultime", in no bracket
]
_LABELLED = re.compile(KEYWORD + '|Main', re.IGNORECASE)


def clean(title: str) -> str:
    while True:
        cleaned = title
        for label in _LABELS:
            cleaned = label.sub("", cleaned)
        cleaned = re.sub(r"\s*[(\[]\s*[)\]]", "", cleaned).strip()  # A bracket left empty
        if cleaned == title:
            return cleaned
        title = cleaned


def labelled(name: str) -> bool:
    return bool(_LABELLED.search(name)) and clean(name) != name


def _tags(track: Path):
    if track.suffix.lower() == ".m4a":
        from mutagen.mp4 import MP4
        return MP4(track), {"title": "\xa9nam", "album": "\xa9alb"}
    from mutagen.flac import FLAC
    return FLAC(track), {"title": "title", "album": "album"}


def retag(track: Path, field: str) -> bool:
    """Its title or album tag without the labels; True when it changed."""
    audio, keys = _tags(track)
    if audio.tags is None:
        return False
    values = list(audio.tags.get(keys[field], []))
    cleaned = [clean(v) for v in values]
    if cleaned == values:
        return False
    audio.tags[keys[field]] = cleaned
    audio.save()
    return True


def _retag(track: Path, field: str) -> bool:
    try:
        retag(track, field)
        return True
    except Exception as error:  # noqa: BLE001 - one bad file must not stop the rest
        print(f"Waves: left the {field} of {track} as it is: {error}", file=sys.stderr)
        return False


def tidy_album(folder: Path) -> None:
    for track in sorted(folder.iterdir()):
        if track.suffix.lower() in AUDIO:
            _retag(track, "album")
    target = folder.with_name(clean(folder.name))
    if not target.exists():
        folder.rename(target)
        return
    for item in sorted(folder.iterdir()):
        there = target / item.name
        if not there.exists():
            item.rename(there)
        elif item.name.lower().startswith("cover."):
            item.unlink()  # The album's cover, there already
    if not any(folder.iterdir()):
        folder.rmdir()


def tidy_track(track: Path) -> None:
    if not _retag(track, "title"):
        return
    renamed = track.with_name(clean(track.stem) + track.suffix)
    if renamed != track and not renamed.exists():
        track.rename(renamed)


def main() -> int:
    if not LIBRARY.is_dir():
        return 0
    for artist in sorted(p for p in LIBRARY.iterdir() if p.is_dir()):
        for album in sorted(p for p in artist.iterdir() if p.is_dir()):
            if labelled(album.name):
                tidy_album(album)
    for track in sorted(LIBRARY.rglob("*")):
        if track.suffix.lower() in AUDIO and labelled(track.stem) and track.is_file():
            tidy_track(track)
    return 0


if __name__ == "__main__":
    sys.exit(main())
