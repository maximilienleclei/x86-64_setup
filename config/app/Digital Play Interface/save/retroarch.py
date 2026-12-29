"""Per-ROM RetroArch save discovery (no Qt), and the history of each save: who wrote it, when.

Every machine plays from the same files (RetroArch's folder in Proton Drive),
and Proton Drive doesn't keep a file's modification time on the machines it
brings it to. So each change is recorded where it is made: when a game ends, the
machine adds the files it wrote to its history, .played/<host>.json in RetroArch's
folder (record_played()): each change's SHA-1, when, which machine. The Android
devices' saves come through the desktop's Syncthing, which records them as they
arrive (save/retroarch_watch.py, in .played/android.json). history() lists them all.
"""

import json
import re
import struct
import unicodedata
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from paths import RETROARCH_SAVES
from save.proton_drive import sha1 as _sha1

PLAYED_DIR = ".played"
# The PS2 cores' memory cards (ParaLLEl PS2, ARMSX2 on Android: Mcd001.ps2, Mcd002.ps2), every game's saves
PS2_CARDS = "system/pcsx2/memcards"
# The Wii U core's saves: in its console's storage, a folder per title (00050000/<title ID's low half>)
WII_U_SAVES = "saves/Cemu/mlc01/usr/save/00050000"
# A .wua (Cemu's ZArchive): its footer, at its end, locates its name table, which is not compressed;
# the title's folder in it is named <title ID>_v<version>
_ZARCHIVE_FOOTER = 144
_ZARCHIVE_MAGIC = 0x169F52D6
_WII_U_FOLDER = re.compile(rb"0005000[0-9a-f]([0-9a-f]{8})_v[0-9]+", re.IGNORECASE)
_WII_U_META = re.compile(rb"<title_id[^>]*>\s*0005000[0-9a-f]([0-9a-f]{8})\s*<", re.IGNORECASE)


@dataclass(frozen=True)
class SaveFile:
    path: Path
    modified: float   # When it was written: the record's time if a machine recorded it, else the file's
    label: str
    machine: str = ""  # The machine that wrote it ("" : not recorded)


_SAVE_EXTENSIONS = {".srm", ".sav", ".rtc", ".eep", ".fla", ".sra", ".mcr", ".ps2"}


def _key(name: str) -> str:
    # ROM filenames use a ratio colon where Windows forbids an ASCII colon.
    return unicodedata.normalize("NFKC", name).replace("∶", ":").casefold()


def wii_u_titles(game: Path) -> set[str]:
    """The low halves of the title IDs a Wii U game's file holds (its update's and DLC's share the
    game's): a .wua's folder names, an unpacked game's meta/meta.xml. Unreadable: none."""
    try:
        if game.is_dir():
            meta = game / "meta/meta.xml"
            if meta.is_file():
                return {m.decode().lower() for m in _WII_U_META.findall(meta.read_bytes())}
            return set().union(*(wii_u_titles(p) for p in game.glob("*.wua")))
        if game.suffix.lower() != ".wua":
            return set()
        with game.open("rb") as f:
            f.seek(-_ZARCHIVE_FOOTER, 2)
            footer = f.read(_ZARCHIVE_FOOTER)
            if struct.unpack(">I", footer[-4:])[0] != _ZARCHIVE_MAGIC:
                return set()
            names_offset, names_size = struct.unpack(">2Q", footer[32:48])
            f.seek(names_offset)
            names = f.read(min(names_size, 16 << 20))
        return {m.decode().lower() for m in _WII_U_FOLDER.findall(names)}
    except (OSError, struct.error):
        return set()


def find_saves(system: str, names: set[str], root: Path = RETROARCH_SAVES, games=()) -> list[SaveFile]:
    """Match exact ROM stems within its core; never count screenshots/configs.

    MAME NVRAM lives below mame/nvram/<romset>, rather than in a .srm.
    Shared memory cards and emulator-internal saves cannot safely be attributed
    to a title by filename and are left out, except the PS2 cores' cards (PS2_CARDS):
    every PS2 game saves on them, on every machine and Android device. A Wii U game's
    are found by its title ID instead (games: its files, wii_u_titles()): its folder of the
    core's storage, the save of each account and those they share.
    """
    names = {_key(name) for name in names}
    found = []
    core_folder = {"Dolphin": "dolphin-emu", "PCSX2": "ParaLLEl PS2"}.get(system, system)
    folder = root / "saves" / core_folder
    for path in folder.rglob("*") if folder.exists() else ():
        if not path.is_file():
            continue
        label = None
        if path.suffix.lower() in _SAVE_EXTENSIONS and _key(path.stem) in names:
            label = "Save" if path.suffix.lower() != ".rtc" else "Save clock"
        elif system == "MAME":
            parts = path.relative_to(folder).parts
            if len(parts) >= 4 and parts[:2] == ("mame", "nvram") and _key(parts[2]) in names:
                label = "Save (NVRAM)"
        if label:
            found.append(SaveFile(path, path.stat().st_mtime, label))
    if system == "Cemu":
        for title in sorted(set().union(*(wii_u_titles(Path(g)) for g in games))):
            for path in sorted((root / WII_U_SAVES / title / "user").rglob("*")):
                if path.is_file():
                    shared = path.relative_to(root / WII_U_SAVES / title / "user").parts[0] == "common"
                    found.append(SaveFile(path, path.stat().st_mtime, "Save (every account)" if shared else "Save"))
    if system == "PCSX2":
        for path in sorted((root / PS2_CARDS).glob("*.ps2")):
            if path.is_file():
                found.append(SaveFile(path, path.stat().st_mtime, "Memory card (every game)"))
    return sorted(found, key=lambda item: (-item.modified, str(item.path)))


def _read_records(record_file: Path) -> dict[str, list[dict]]:
    """A history file: relative path -> its changes ({"sha1", "time", "machine"}), oldest first.
    The file before histories held one change a file, its machine the file's name."""
    try:
        entries = json.loads(record_file.read_text())
    except (OSError, ValueError):
        return {}
    records = {}
    for rel, value in entries.items() if isinstance(entries, dict) else ():
        changes = value if isinstance(value, list) else [value]
        records[rel] = [dict(c, machine=c.get("machine") or record_file.stem) for c in changes if isinstance(c, dict)]
    return records


def _seconds(change: dict) -> float | None:
    try:
        return datetime.fromisoformat(change.get("time", "")).timestamp()
    except (TypeError, ValueError):
        return None


def sessions(changes: list[dict], gap_s: float) -> list[dict]:
    """A file's changes (oldest first) with each burst by one machine kept as its last change: one
    that follows the one before by the same machine within gap_s replaces it."""
    kept: list[dict] = []
    for change in changes:
        if kept and kept[-1].get("machine") == change.get("machine"):
            before, now = _seconds(kept[-1]), _seconds(change)
            if before is not None and now is not None and 0 <= now - before <= gap_s:
                kept[-1] = change
                continue
        kept.append(change)
    return kept


def record(changes: list[tuple[Path, str, str]], writer: str, root: Path = RETROARCH_SAVES,
           session_s: float = 0):
    """Add changes (file, the machine that wrote it, when: an ISO time) to the writer's history,
    .played/<writer>.json (no other machine writes it); a change it has already is not added again.
    session_s: a machine's changes of a file that follow each other within it are one, its last
    (sessions(): a device that writes its saves every few seconds while it plays)."""
    if not changes:
        return
    from save.backup import atomic_write
    record_file = root / PLAYED_DIR / f"{writer}.json"
    records = _read_records(record_file)
    added = False
    for path, machine, time in changes:
        entry = {"sha1": _sha1(path), "time": time, "machine": machine}
        rel = path.relative_to(root).as_posix()
        known = records.setdefault(rel, [])
        if not any(e.get("sha1") == entry["sha1"] and e.get("machine") == machine for e in known):
            known.append(entry)
            added = True
            if session_s:
                records[rel] = sessions(sorted(known, key=lambda e: e.get("time", "")), session_s)
    if added:
        atomic_write(record_file, json.dumps(records, indent=1, sort_keys=True))


def record_played(files: list[SaveFile], since: float, machine: str, root: Path = RETROARCH_SAVES):
    """This machine wrote the files modified since a game started (since: a time.time()):
    a change of each in its history."""
    record([(f.path, machine, datetime.fromtimestamp(f.modified).isoformat(timespec="seconds"))
            for f in files if f.modified >= since], machine, root)


def history(files: list[SaveFile], root: Path = RETROARCH_SAVES) -> list[SaveFile]:
    """Every change of the files every machine recorded (each one a SaveFile: when, by which
    machine), newest first. A file as it is now that no machine recorded (changed while nothing
    watched) is one more, by nobody ("": its time the file's)."""
    records: dict[str, list[dict]] = {}
    for record_file in (root / PLAYED_DIR).glob("*.json"):
        for rel, changes in _read_records(record_file).items():
            records.setdefault(rel, []).extend(changes)
    found = []
    for f in files:
        changes = records.get(f.path.relative_to(root).as_posix(), [])
        for change in changes:
            modified = _seconds(change)
            if modified is None:
                continue
            found.append(replace(f, modified=modified, machine=change["machine"]))
        if not any(c.get("sha1") == _sha1(f.path) for c in changes):
            found.append(f)
    return sorted(found, key=lambda item: (-item.modified, str(item.path)))
