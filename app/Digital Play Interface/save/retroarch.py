"""Per-ROM RetroArch save and state discovery (no Qt), and which machine wrote each.

Every machine plays from the same files (RetroArch's folder in Proton Drive),
and Proton Drive doesn't keep a file's modification time on the machines it
brings it to. So when a game ends, the machine records the files it wrote:
.played/<host>.json in RetroArch's folder, each file's SHA-1 and when it was
written (record_played()). A file whose content a record has is that
machine's, from then (who_wrote()).
"""

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from paths import RETROARCH_SAVES

PLAYED_DIR = ".played"


@dataclass(frozen=True)
class SaveFile:
    path: Path
    modified: float   # When it was written: the record's time if a machine recorded it, else the file's
    label: str
    machine: str = ""  # The machine that wrote it ("" : not recorded)


_STATE = re.compile(r"^(.*)\.state(\d*|\.auto)(\.bak)?$", re.IGNORECASE)
_SAVE_EXTENSIONS = {".srm", ".sav", ".rtc", ".eep", ".fla", ".sra", ".mcr", ".ps2"}


def _key(name: str) -> str:
    # ROM filenames use a ratio colon where Windows forbids an ASCII colon.
    return unicodedata.normalize("NFKC", name).replace("∶", ":").casefold()


def find_saves(system: str, names: set[str], root: Path = RETROARCH_SAVES) -> list[SaveFile]:
    """Match exact ROM stems within its core; never count screenshots/configs.

    MAME NVRAM lives below mame/nvram/<romset>, rather than in a .srm.
    Shared memory cards and emulator-internal saves cannot safely be attributed
    to a title by filename and are left out.
    """
    names = {_key(name) for name in names}
    found = []
    for kind in ("saves", "states"):
        core_folder = {"Dolphin": "dolphin-emu", "PCSX2": "LRPS2"}.get(system, system)
        folder = root / kind / core_folder
        if not folder.exists():
            continue
        for path in folder.rglob("*"):
            if not path.is_file():
                continue
            label = None
            if kind == "states":
                match = _STATE.fullmatch(path.name)
                if match and _key(match[1]) in names:
                    slot = match[2]
                    label = "Auto state" if slot == ".auto" else f"State {slot or '0'}"
                    if match[3]:
                        label += " (bak)"
            elif path.suffix.lower() in _SAVE_EXTENSIONS and _key(path.stem) in names:
                label = "Save" if path.suffix.lower() != ".rtc" else "Save clock"
            elif system == "MAME":
                parts = path.relative_to(folder).parts
                if len(parts) >= 4 and parts[:2] == ("mame", "nvram") and _key(parts[2]) in names:
                    label = "Save (NVRAM)"
            if label:
                found.append(SaveFile(path, path.stat().st_mtime, label))
    return sorted(found, key=lambda item: (-item.modified, str(item.path)))


_hashes: dict[tuple[str, int, int], str] = {}  # (path, size, mtime_ns) -> SHA-1: each content read once


def _sha1(path: Path) -> str:
    stat = path.stat()
    key = (str(path), stat.st_size, stat.st_mtime_ns)
    if key not in _hashes:
        digest = hashlib.sha1()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
        _hashes[key] = digest.hexdigest()
    return _hashes[key]


def record_played(files: list[SaveFile], since: float, machine: str, root: Path = RETROARCH_SAVES):
    """This machine wrote the files modified since a game started (since: a time.time()):
    recorded in its own .played/<host>.json (no other machine writes it)."""
    written = [f for f in files if f.modified >= since]
    if not written:
        return
    from save.backup import atomic_write
    record_file = root / PLAYED_DIR / f"{machine}.json"
    try:
        records = json.loads(record_file.read_text())
    except (OSError, ValueError):
        records = {}
    for f in written:
        records[f.path.relative_to(root).as_posix()] = {
            "sha1": _sha1(f.path), "time": datetime.fromtimestamp(f.modified).isoformat(timespec="seconds")}
    atomic_write(record_file, json.dumps(records, indent=1, sort_keys=True))


def who_wrote(files: list[SaveFile], root: Path = RETROARCH_SAVES) -> list[SaveFile]:
    """files, each with the machine whose record has its content and the time it was
    written there (unchanged when none has); newest first."""
    records = {}  # Relative path -> [(machine, sha1, time)]
    for record_file in (root / PLAYED_DIR).glob("*.json"):
        try:
            entries = json.loads(record_file.read_text())
        except (OSError, ValueError):
            continue
        for rel, entry in entries.items() if isinstance(entries, dict) else ():
            if isinstance(entry, dict):
                records.setdefault(rel, []).append((record_file.stem, entry.get("sha1"), entry.get("time", "")))
    found = []
    for f in files:
        candidates = records.get(f.path.relative_to(root).as_posix())
        if candidates:
            sha1 = _sha1(f.path)
            matches = [(time, machine) for machine, digest, time in candidates if digest == sha1]
            if matches:
                time, machine = max(matches)
                try:
                    f = replace(f, machine=machine, modified=datetime.fromisoformat(time).timestamp())
                except ValueError:
                    f = replace(f, machine=machine)
        found.append(f)
    return sorted(found, key=lambda item: (-item.modified, str(item.path)))
