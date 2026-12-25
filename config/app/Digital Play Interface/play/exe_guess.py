"""Which .exe starts a Windows game: guessed from its install folder, so Play
works without setting the game up first (play/config.py builds the config).

First what Ludusavi's manifest lists as the game's Windows launch file
("<base>/12 orbits.exe"), matched ignoring letter case (Windows does) and also
found one folder level deeper or more; else the folder's most likely .exe:
installers, crash reporters, redistributables... left out, the name closest to
the game's first. A game that talks to Steam through a steamshim.exe beside it (it connects to Steam, then
starts the game, which can't without it) starts from that, as Steam starts it.
Reads folders and a big file: never on the UI thread.
"""

import difflib
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path

from paths import CACHE_DIR, EXE_GUESS_SKIP_DIRS, LUDUSAVI_MANIFEST

log = logging.getLogger("play.exe_guess")

INDEX_FILE = CACHE_DIR / "exe_index.json"
SEARCH_DEPTH = 4  # Folder levels under the game's folder searched for .exe files

# Folders that never hold the game's own .exe (plus the private ones in EXE_GUESS_SKIP_DIRS)
SKIP_DIRS = {
    "_commonredist", "redist", "redistributables", "directx", "vcredist", "dotnet", "physx",
    "steamapps", "support", "__installer", "installers", "steam", "engine", "java",
}
# .exe files that aren't the game
SKIP_EXE = re.compile(
    r"unins|setup|install|redist|dxsetup|crash|report|helper|updater|update|config|settings|"
    r"benchmark|uploader|dotnet|prereq|cefprocess|webhelper|webbrowser|easyanticheat|battleye|"
    r"_be\.exe|touchup|oalinst|quicksfv|editor|server|dedicated|modtool|tool|cleanup|repair|"
    r"downloader|record|worker|python|java|intro",
    re.IGNORECASE,
)


def _norm(name: str) -> str:
    """Lowercase letters and digits only ("Marvel’s Spider-Man" ~ "marvels spider man")."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


# --- Ludusavi's manifest, as a small index (it takes ~10 s to read) ---


def _windows_launch_paths(entry: dict) -> list[str]:
    """The entry's "<base>/..." .exe launch paths for Windows, relative to the game's folder."""
    paths = []
    for path, specs in (entry.get("launch") or {}).items():
        if not path.startswith("<base>/") or not path.lower().endswith(".exe"):
            continue
        whens = [w for spec in (specs or [{}]) for w in ((spec or {}).get("when") or [{}])]
        if any(w.get("os") in (None, "windows") for w in whens):
            paths.append(path[len("<base>/"):])
    return paths


def build_index(manifest: dict) -> dict:
    """{"steam": {APPID: [paths]}, "name": {normalized name: [paths]}} of every
    manifest game with a Windows launch path; "ids": {normalized name: APPID} of every one on Steam
    (play/steam_id.py)."""
    index = {"steam": {}, "name": {}, "ids": {}}
    for name, entry in manifest.items():
        if not isinstance(entry, dict):
            continue
        steam_id = (entry.get("steam") or {}).get("id")
        if steam_id:
            index["ids"].setdefault(_norm(name), int(steam_id))
        paths = _windows_launch_paths(entry)
        if not paths:
            continue
        index["name"].setdefault(_norm(name), paths)
        steam_id = (entry.get("steam") or {}).get("id")
        if steam_id:
            index["steam"].setdefault(str(steam_id), paths)
    return index


def load_index(manifest_file: Path = LUDUSAVI_MANIFEST, index_file: Path = INDEX_FILE) -> dict:
    """The index, rebuilt when the manifest changed since (or there's no manifest: empty).
    Rebuilt in another process: parsing the manifest (17 MB) holds Python's lock for
    ~10 s, and the interface's window waited for it from any thread. Here only if that
    process can't."""
    try:
        stamp = manifest_file.stat().st_mtime
    except OSError:
        return {"steam": {}, "name": {}, "ids": {}}
    cached = _cached(index_file, stamp)
    if cached is not None:
        return cached
    log.info("Indexing Ludusavi's manifest (launch files)")
    try:
        subprocess.run([sys.executable, "-m", "play.exe_guess", str(manifest_file), str(index_file)],
                       cwd=Path(__file__).resolve().parent.parent, check=True, timeout=600)
        cached = _cached(index_file, stamp)
        if cached is not None:
            return cached
        log.warning("Indexing Ludusavi's manifest in another process left no index: indexing it here")
    except (OSError, subprocess.SubprocessError) as e:
        log.warning(f"Couldn't index Ludusavi's manifest in another process ({e}): indexing it here")
    return _write_index(manifest_file, index_file)


def _cached(index_file: Path, stamp: float) -> dict | None:
    try:
        cached = json.loads(index_file.read_text())
    except (OSError, ValueError):
        return None
    return cached if cached.get("manifest_mtime") == stamp and "ids" in cached else None


def _write_index(manifest_file: Path, index_file: Path) -> dict:
    """Parses the manifest and keeps its index (written whole, never half: the
    interface may be reading it)."""
    import yaml
    stamp = manifest_file.stat().st_mtime
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    with open(manifest_file, encoding="utf-8") as f:
        index = build_index(yaml.load(f, Loader=loader) or {})
    index["manifest_mtime"] = stamp
    try:
        index_file.parent.mkdir(parents=True, exist_ok=True)
        part = index_file.with_name(f"{index_file.name}.{os.getpid()}.part")
        part.write_text(json.dumps(index))
        part.replace(index_file)
    except OSError as e:
        log.warning(f"Couldn't keep the exe index: {e}")
    return index


def manifest_paths(index: dict, steam_id: int | None, names: list[str]) -> list[str]:
    """The launch paths Ludusavi lists for a game: by Steam ID, else by name."""
    if steam_id and str(steam_id) in index["steam"]:
        return index["steam"][str(steam_id)]
    for name in names:
        if _norm(name) in index["name"]:
            return index["name"][_norm(name)]
    return []


# --- The game's folder ---


def _find_ignoring_case(folder: Path, relative: str) -> Path | None:
    current = folder
    for part in relative.split("/"):
        try:
            current = next(c for c in current.iterdir() if c.name.lower() == part.lower())
        except (OSError, StopIteration):
            return None
    return current if current.is_file() else None


def _skip_dirs() -> set[str]:
    """SKIP_DIRS and the folder names in EXE_GUESS_SKIP_DIRS (one per line), lowercase."""
    try:
        private = {line.strip().lower() for line in EXE_GUESS_SKIP_DIRS.read_text().splitlines()}
    except OSError:
        private = set()
    return SKIP_DIRS | (private - {""})


def exes_under(folder: Path, depth: int = SEARCH_DEPTH) -> list[Path]:
    """Every .exe under folder, down to depth levels, but in skipped and hidden folders."""
    found = []
    skip = _skip_dirs()
    for root, dirs, files in os.walk(folder):
        level = len(Path(root).relative_to(folder).parts)
        dirs[:] = sorted(d for d in dirs if d.lower() not in skip and not d.startswith(".")) \
            if level < depth else []
        if any(f.lower() == "era.vbi" for f in files):  # An Xbox One game's own files: what runs it is beside them
            dirs.clear()
            continue
        found += [Path(root) / f for f in sorted(files) if f.lower().endswith(".exe")]
    return found


def _likeliest(exes: list[Path], folder: Path, names: list[str]) -> Path | None:
    """The .exe most likely to be the game: not an installer & co., name closest to
    the game's, then nearest the folder's top, then biggest."""
    candidates = [e for e in exes if not SKIP_EXE.search(e.name)]

    def score(exe: Path):
        similarity = max(difflib.SequenceMatcher(None, _norm(exe.stem), _norm(n)).ratio() for n in names)
        try:
            size = exe.stat().st_size
        except OSError:
            size = 0
        return (similarity, -len(exe.relative_to(folder).parts), size)

    return max(candidates, key=score, default=None)


def _guess_in(folder: Path, names: list[str], listed: list[str]) -> Path | None:
    for relative in listed:
        found = _find_ignoring_case(folder, relative)
        if found:
            return found
    exes = exes_under(folder)
    for relative in listed:  # Listed, but deeper in the folder (in the manifest's order)
        wanted = relative.rsplit("/", 1)[-1].lower()
        found = next((exe for exe in exes if exe.name.lower() == wanted), None)
        if found:
            return found
    return _likeliest(exes, folder, names)


def guess_exe(folders: list[str | Path], names: list[str], steam_id: int | None = None,
              index: dict | None = None) -> str | None:
    """The .exe that starts the game, in the first of its install folders that has
    one (a copy may be incomplete); names: its games.tsv name, title... None if
    there's none."""
    index = index if index is not None else load_index()
    listed = manifest_paths(index, steam_id, names)
    for folder in folders:
        found = _guess_in(Path(folder), names, listed)
        if found:
            return str(_through_shim(found))
    return None


def _through_shim(exe: Path) -> Path:
    """The steamshim.exe beside exe, if there's one (it starts the game: play/exe_guess.py's docstring), else exe."""
    try:
        shim = next((f for f in exe.parent.iterdir() if f.name.lower() == "steamshim.exe"), None)
    except OSError:
        shim = None
    return shim or exe


if __name__ == "__main__":  # load_index's other process: <manifest> <index file>
    _write_index(Path(sys.argv[1]), Path(sys.argv[2]))
