"""A Windows game's Steam app ID when the library has none (a game not bought on Steam: from Proton Drive, a
torrent...): the Steam copy it is says so in its folder (steam_appid.txt, steamapps/appmanifest_<id>.acf), else
Ludusavi's manifest knows the game by name (play/exe_guess.py's index, "ids"), but only if Steam's launch entries for
that ID name a program the folder has (a game of the same name may be another: the free Cave Story isn't Steam's
Cave Story+). Its launch config then has it, so it's
started as Steam starts it (play/steam_launch.py) and gets Steam's offline stand-in with its own ID.

Standard library only (no Qt). Reads folders: never on the UI thread.
"""

import os
import re
from pathlib import Path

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


def by_name(names: list[str], index: dict) -> int | None:
    """The Steam app ID Ludusavi's manifest gives a game of one of these names."""
    from play.exe_guess import _norm
    ids = index.get("ids") or {}
    return next((ids[_norm(n)] for n in names if n and _norm(n) in ids), None)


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
    candidate = by_name(names, index)
    if candidate is None:
        return None, None
    sure = steam_launch.confirms(candidate, folders)
    return (candidate if sure else None), (candidate if sure is None else None)
