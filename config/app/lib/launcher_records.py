#!/usr/bin/python3 -I
"""What a publisher's launcher knows it installed, shared with the other machines through the drive the
games are on (the USB SSD goes from one machine to another): each game's record is kept beside its
folder, in the drive's .x86-64-setup-launchers/<launcher>/<game folder>/, and the newest copy of it,
this machine's or the drive's, ends up in both. Run by the launcher's script before it starts the app
(never while it runs: it writes its records itself).

    launcher-records epic <installations.jsonl> <game folder>...
    launcher-records ankama <zaap repositories folder> <game folder>=<its drive letter>...

Epic: its installations.jsonl, a header line then one line for each time it wrote a game's record (the
last one of a game, by writtenAt, is its record); a record names where the game is ("dir"), the same
path on every machine: the game's folder, or the one Epic makes in it, named after the game as Epic names
it (its folder picker gives the folder it installs in, not that folder's name). Ankama: one folder for each game's release (repositories/production/<game>/
<release>/: release.json and what goes with it), whose release.json names the game's drive letter
("location": "D:\\Dofus-dofus3"), the same on every machine (its script gives the letters).
"""

import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SHARED = ".x86-64-setup-launchers"
RUNNING = {"epic": ("EpicGamesLauncher",), "ankama": ("Ankama Launcher.exe",)}


def _kept(folder: Path, launcher: str) -> Path:
    """Where a game folder's record is kept on its drive."""
    return folder.parent / SHARED / launcher / folder.name


def running(launcher: str) -> bool:
    """The launcher's app runs on this machine (a process whose command line names it)."""
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            command = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if any(name in command for name in RUNNING[launcher]) and "launcher-records" not in command:
            return True
    return False


def _write(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


# --- Epic ---

def _epic_lines(records: Path) -> tuple[dict | None, list[dict]]:
    try:
        lines = [json.loads(line) for line in records.read_text().splitlines() if line.strip()]
    except (OSError, ValueError):
        return None, []
    header = lines[0] if lines and "installationId" not in lines[0] else None
    return header, [line for line in lines if "installationId" in line]


def _epic_latest(entries: list[dict]) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for entry in entries:
        known = latest.get(entry["installationId"])
        if known is None or entry.get("writtenAt", "") >= known.get("writtenAt", ""):
            latest[entry["installationId"]] = entry
    return latest


def _epic_in(entry: dict, folder: Path) -> bool:
    """The record is of a game in the folder: in it, or in the one Epic made in it."""
    where = Path(entry.get("dir", ""))
    return where == folder or where.parent == folder


def epic(records: Path, folders: list[Path]) -> list[str]:
    header, entries = _epic_lines(records)
    latest = _epic_latest(entries)
    said = []
    for folder in folders:
        kept_file = _kept(folder, "epic") / "installation.json"
        try:
            kept = json.loads(kept_file.read_text())
        except (OSError, ValueError):
            kept = None
        mine = next((e for e in latest.values() if _epic_in(e, folder)), None)
        if mine is not None and (kept is None or mine.get("writtenAt", "") > kept.get("writtenAt", "")):
            _write(kept_file, json.dumps(mine, indent=1) + "\n")
            said.append(f"{folder.name}: this machine's record kept on its drive")
        elif kept is not None and _epic_in(kept, folder) and "installationId" in kept and (
                mine is None or kept.get("writtenAt", "") > mine.get("writtenAt", "")):
            entries.append(kept)
            said.append(f"{folder.name}: the drive's record taken (installed on another machine)")
    if any("taken" in line for line in said):
        if records.exists():
            shutil.copy2(records, records.with_name(records.name + ".prev"))
        header = dict(header or {"version": 1})
        header["writtenAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        header["entries"] = len(entries)
        _write(records, "".join(json.dumps(line, separators=(",", ":")) + "\n" for line in [header, *entries]))
    return said


# --- Ankama ---

def _ankama_releases(repositories: Path) -> dict[str, Path]:
    """Each installed release's folder, by its drive letter ("D")."""
    found = {}
    for release in sorted(repositories.glob("*/*/*/release.json")):
        try:
            location = json.loads(release.read_text()).get("location", "")
        except (OSError, ValueError):
            continue
        if isinstance(location, str) and len(location) >= 2 and location[1] == ":":  # (false: not installed)
            found[location[0].upper()] = release.parent
    return found


def ankama(repositories: Path, folders: dict[Path, str]) -> list[str]:
    releases = _ankama_releases(repositories)
    said = []
    for folder, letter in folders.items():
        kept = _kept(folder, "ankama")
        kept_release = next(iter(sorted(kept.glob("*/*/*/release.json"))), None)
        mine = releases.get(letter.upper())
        mine_time = (mine / "release.json").stat().st_mtime if mine is not None else None
        kept_time = kept_release.stat().st_mtime if kept_release is not None else None
        if mine is not None and (kept_time is None or mine_time > kept_time):
            relative = mine.relative_to(repositories)
            shutil.rmtree(kept, ignore_errors=True)
            shutil.copytree(mine, kept / relative)
            said.append(f"{folder.name}: this machine's record kept on its drive")
        elif kept_release is not None and (mine_time is None or kept_time > mine_time):
            relative = kept_release.parent.relative_to(kept)
            if mine is not None:
                shutil.rmtree(mine)
            shutil.copytree(kept_release.parent, repositories / relative, dirs_exist_ok=True)
            said.append(f"{folder.name}: the drive's record taken (installed on another machine)")
    return said


def main(args: list[str]) -> int:
    if len(args) < 2 or args[0] not in RUNNING:
        print(__doc__, file=sys.stderr)
        return 2
    launcher, store = args[0], Path(args[1])
    if running(launcher):
        return 0
    if launcher == "epic":
        said = epic(store, [Path(a) for a in args[2:]])
    else:
        said = ankama(store, {Path(a.rsplit("=", 1)[0]): a.rsplit("=", 1)[1] for a in args[2:] if "=" in a})
    for line in said:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
