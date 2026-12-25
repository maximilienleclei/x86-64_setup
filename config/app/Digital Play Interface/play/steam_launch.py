"""How Steam starts a Steam game: its launch entries on Steam (the program, its arguments, the folder it runs in),
so Play starts a game as Steam would instead of guessing (play/exe_guess.py: only for a game Steam doesn't know).

Kept for every machine (paths.STEAM_LAUNCHES), so a game starts right offline too: all the library's Steam games
asked at once (fetch_all(), python -m play.steam_launch), then updated from every steamcmd `app_info_print` the
interface runs anyway (play/storage.py: its update and size checks). A game Steam lists no Windows entry for is
kept as such (an empty list), the guess then used.

Standard library only (no Qt). Reads the disk, and steamcmd in fetch_all(): never on the UI thread.
"""

import json
import logging
import re
import shlex
from dataclasses import replace
from pathlib import Path, PureWindowsPath

import paths

log = logging.getLogger("play.steam_launch")

# Launch entries that aren't the game: Steam's own kinds of them; a VR one's last (a VR-only game has only such)
NOT_THE_GAME = {"server", "editor", "manual", "safemode"}
VR = {"vr", "othervr", "openvr", "oculus", "osvr"}
BATCH = 50  # Games asked of one steamcmd


def entries(info: str, app_id: int) -> list[dict] | None:
    """A game's Windows launch entries from steamcmd's `app_info_print` output, the likeliest first: the default one,
    then an unnamed one, then the others; 64-bit before 32-bit; one for the game's own branch (BetaKey "default" or
    "public") first, then one for no branch, one for another branch last (some games list only such). Each:
    {"executable", "arguments", "workingdir"} (Windows paths, from the game's folder). None: the output hasn't the
    game."""
    from play.storage import _parse_vdf
    m = re.search(rf'^"{app_id}"\s*$', info, re.MULTILINE)
    if m is None:
        return None
    app = _parse_vdf(info[m.start():]).get(str(app_id), {})
    launch = (app.get("config") or {}).get("launch") if isinstance(app, dict) else None
    if not isinstance(launch, dict):
        return []  # (Steam lists none)
    found = []
    for key, entry in launch.items():
        if not isinstance(entry, dict) or not entry.get("executable"):
            continue
        config = entry.get("config") if isinstance(entry.get("config"), dict) else {}
        oslist = str(config.get("oslist", "windows")).lower()
        kind = str(entry.get("type", "default")).lower()
        branch = str(config.get("BetaKey") or config.get("betakey") or "").lower()
        if "windows" not in oslist or kind in NOT_THE_GAME:
            continue
        rank = (0 if branch in ("default", "public") else 1 if not branch else 2,
                0 if kind == "default" else 1 if kind == "none" else 3 if kind in VR else 2,
                0 if str(config.get("osarch", "64")) == "64" else 1,
                int(key) if str(key).isdigit() else 99)
        found.append((rank, {"executable": _unescape(entry["executable"]),
                             "arguments": _unescape(entry.get("arguments", "")),
                             "workingdir": _unescape(entry.get("workingdir", ""))}))
    return [e for _, e in sorted(found, key=lambda f: f[0])]


def _unescape(value) -> str:
    """A KeyValues value as written: \\" a quote, \\\\ a backslash."""
    return re.sub(r'\\(["\\])', r"\1", str(value))


def _load() -> dict:
    try:
        data = json.loads(paths.STEAM_LAUNCHES.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def known(app_id: int | None) -> list[dict] | None:
    """A game's launch entries as kept (entries()); None: never asked."""
    return _load().get(str(app_id)) if app_id else None


def remember(info: str | None, app_ids: list[int]):
    """The launch entries of these games that the output has, kept (in one write)."""
    if not info:
        return
    data, changed = _load(), False
    for app_id in app_ids:
        found = entries(info, app_id)
        if found is not None and data.get(str(app_id)) != found:
            data[str(app_id)] = found
            changed = True
    if changed:
        from save.backup import atomic_write  # (Atomically: synced by Proton Drive)
        atomic_write(paths.STEAM_LAUNCHES, json.dumps(data, indent=1, sort_keys=True) + "\n")


def fetch_all(app_ids: list[int], account: str | None = None) -> int:
    """These games' launch entries asked of steamcmd and kept, BATCH at a time (as the account, then anonymously
    for those it didn't answer). Returns how many are kept now."""
    from play import storage
    for who in ([account, None] if account else [None]):
        missing = [i for i in app_ids if known(i) is None]
        for start in range(0, len(missing), BATCH):
            batch = missing[start:start + BATCH]
            remember(storage._app_info(batch, who), batch)
            log.info(f"Steam launch entries: {start + len(batch)}/{len(missing)} asked")
    return sum(known(i) is not None for i in app_ids)


def _find(folder: Path, windows_path: str) -> Path | None:
    """A path of the game's (Windows': backslashes, any letter case) in folder, if it's there."""
    current = folder
    for part in PureWindowsPath(windows_path.replace("/", "\\")).parts:
        if part in (".", ""):
            continue
        try:
            current = next(c for c in current.iterdir() if c.name.lower() == part.lower())
        except (OSError, StopIteration):
            return None
    return current


def confirms(app_id: int, folders: list[str]) -> bool | None:
    """The game in folders is Steam's app_id: a program its launch entries name is there. None: not known yet."""
    found = known(app_id)
    if found is None:
        return None
    return any((p := _find(Path(f), e["executable"])) is not None and p.is_file() for e in found for f in folders)


def apply(config, folders: list[str]):
    """config started as Steam starts the game, if Steam lists how and the program is in one of folders (the copy
    to play first): its program, arguments and folder. A program picked by hand elsewhere, or a game Steam doesn't
    know: config as it is."""
    if config is None or not config.steam_app_id or not config.executable_path:
        return config
    exe = Path(config.executable_path)
    if exe.is_file() and not any(exe.is_relative_to(f) for f in folders):
        return config  # (Picked by hand: kept)
    for entry in known(config.steam_app_id) or []:
        for folder in map(Path, folders):
            program = _find(folder, entry["executable"])
            if program is None or not program.is_file():
                continue
            workdir = _find(folder, entry["workingdir"]) if entry.get("workingdir") else None
            return replace(config, executable_path=str(program), arguments=entry.get("arguments") or None,
                           working_dir=str(workdir) if workdir and workdir.is_dir() else None)
    return config


def arguments(text: str | None) -> list[str]:
    """Steam's arguments string as the program gets them."""
    try:
        return shlex.split(text or "", posix=True)
    except ValueError:
        return (text or "").split()


if __name__ == "__main__":  # Every Windows Steam game of the library asked now: python -m play.steam_launch
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    from collections import defaultdict
    from library.registry import get_all_games
    from play import steam_id
    from play.exe_guess import load_index
    index = load_index()
    by_account = defaultdict(set)
    for game in get_all_games():
        if game.platform != "Windows":
            continue
        if game.steam_app_id:
            by_account[game.steam_account or None].add(game.steam_app_id)
        else:  # A Steam game not bought there (Proton Drive, a torrent...): Ludusavi's ID for it
            found = steam_id.by_name([game.name, game.title], index)
            if found:
                by_account[None].add(found)
    total = sum(fetch_all(sorted(ids), account) for account, ids in by_account.items())
    print(f"{total} of {sum(map(len, by_account.values()))} Steam games kept")
