"""A Windows game's Steam app ID when the library has none (a game not bought on Steam: from Proton Drive, a
torrent...): the Steam copy it is says so in its folder (steam_appid.txt, steamapps/appmanifest_<id>.acf), else
library/steam_names.tsv (a game Steam sells under another name: Dark Souls, its Prepare To Die Edition or its
Remastered) or Ludusavi's manifest knows the game by name (play/exe_guess.py's index, "ids"), but only if Steam's
launch entries for
that ID name a program the folder has (a game of the same name may be another: the free Cave Story isn't Steam's
Cave Story+). Its launch config then has it, so it's
started as Steam starts it (play/steam_launch.py) and gets Steam's offline stand-in with its own ID.

Standard library only (no Qt). Reads folders: never on the UI thread.
"""

import csv
import os
import re
from functools import cache
from pathlib import Path

import paths

DEPTH = 3  # Folder levels looked in


def in_folder(folder: str | Path) -> int | None:
    """The Steam app ID a game's folder names: its steamapps/appmanifest_<id>.acf, else a steam_appid.txt."""
    folder = Path(folder)
    try:
        for f in (folder / "steamapps").iterdir():
            m = re.fullmatch(r"appmanifest_(\d+)\.acf", f.name, re.IGNORECASE)
            if m:
                return int(m.group(1))
    except OSError:
        pass
    base = len(folder.parts)
    for root, dirs, files in os.walk(folder):
        if len(Path(root).parts) - base >= DEPTH:
            dirs.clear()
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in files:
            if name.lower() == "steam_appid.txt":
                try:
                    text = (Path(root) / name).read_text(errors="replace").strip()
                except OSError:
                    continue
                if text.isdigit() and int(text) > 0:
                    return int(text)
    return None


@cache
def _other_names() -> dict[str, list[int]]:
    """library/steam_names.tsv: Game (games.tsv's name) -> its Steam apps, the likeliest first."""
    try:
        with open(paths.STEAM_NAMES, encoding="utf-8", newline="") as f:
            return {row["Game"]: [int(i) for i in row["Steam"].split(",") if i.strip().isdigit()]
                    for row in csv.DictReader(f, delimiter="\t")}
    except OSError:
        return {}


def candidates(names: list[str], index: dict) -> list[int]:
    """The Steam apps a game of one of these names may be: library/steam_names.tsv's, then Ludusavi's."""
    from play.exe_guess import _norm
    found = [i for n in names for i in _other_names().get(n, [])]
    ids = index.get("ids") or {}
    found += [ids[_norm(n)] for n in names if n and _norm(n) in ids]
    return list(dict.fromkeys(found))


def by_name(names: list[str], index: dict) -> int | None:
    """The likeliest Steam app of a game of one of these names (candidates())."""
    found = candidates(names, index)
    return found[0] if found else None


def of(names: list[str], folders: list[str], index: dict | None = None) -> tuple[int | None, int | None]:
    """A game's Steam app ID: from its folders (the copy to play first), else by name if its launch entries confirm
    it (play/steam_launch.py confirms()); and the ID by name whose launch entries aren't known yet, to ask Steam."""
    from play import steam_launch
    for folder in folders:
        found = in_folder(folder)
        if found:
            return found, None
    if index is None:
        from play.exe_guess import load_index
        index = load_index()
    unknown = None
    for candidate in candidates(names, index):
        sure = steam_launch.confirms(candidate, folders)
        if sure:
            return candidate, None
        if sure is None and unknown is None:
            unknown = candidate
    return None, unknown
