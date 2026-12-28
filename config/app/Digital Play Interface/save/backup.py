"""Each game's save backup in Proton Drive: the newest one wins.

A game's folder (paths.SAVE_BACKUPS/<save_name>, synced to every machine) holds
Ludusavi's own backup of its saves and:
  backup.json            that backup: an ID, the machine that made it, when, the
                         play session it's from, how many files and bytes it
                         holds (restored only once they are all here: Proton
                         Drive may bring backup.json first)
  machine_<host>.json    the backup this machine's saves match (its ID)
  needs_backup_<host>    this machine is playing the game, or played it and hasn't
                         backed it up since: the session's ID
  status_history_<host>.json   what was done to the saves here, finished events
                         only: Synced (one per play session: its latest
                         backup), Restored, Failed. The backup table shows this
                         machine's, with every other machine's Synced
One file per machine for what is the machine's own, so two machines never
write the same file.

The rule: when a game ends, its saves are backed up and that backup becomes
the backup (newer than any other). A machine whose saves don't match the
backup restores it before the game is played - once Proton Drive is done
syncing it. Saves played here and not backed up yet win over the backup: they
are newer, and backed up first.

Folders from before this rule (a session tree: session/<id>/, current_<host>.json,
history_<host>.json) are read as the newest machine's session being the backup,
and converted the next time the game is backed up or restored (convert()).
Reading is instant (small JSON files: fine on the UI thread); converting moves
files: not on the UI thread.
"""

import json
import os
import shutil
import socket
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto
from pathlib import Path

from .ludusavi import sanitize_game_title

BACKUP_FILE = "backup.json"
EVENTS = ("Synced", "Restored", "Failed")  # What the history keeps
MAX_HISTORY = 15  # As many as the backup table shows
OLD_SESSIONS = "session"
OLD_DISCARDED = "discarded"


def atomic_write(path: Path, data: str | bytes):
    """Write data to a file atomically using a temp file + rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "wb" if isinstance(data, bytes) else "w"
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, mode) as f:
            f.write(data)
        os.rename(tmp_path, path)
    except BaseException:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def machine_name() -> str:
    return socket.gethostname()


class SyncState(Enum):
    NO_BACKUP = auto()     # Nothing backed up, nothing played here
    SYNCED = auto()        # This machine's saves are the backup
    LOCAL_NEWER = auto()   # Played here, not backed up yet: backed up next
    BACKUP_NEWER = auto()  # Another machine's backup is newer: restored before playing


@dataclass(frozen=True)
class Backup:
    id: str
    machine: str
    time: str             # ISO date and time
    old_session: str = ""  # From before this rule: its session's folder, under session/
    files: int | None = None  # Ludusavi's files and their bytes (None: not recorded)
    size: int | None = None
    session: str = ""  # The play session it was backed up from ("": not recorded)


_OWN_PREFIXES = ("machine_", "needs_backup_", "status_history_", "current_", "history_")


def _ludusavi_files(folder: Path) -> list[Path]:
    """Ludusavi's backup in a game's folder: all but this module's own files."""
    found = []
    for item in folder.iterdir() if folder.is_dir() else ():
        if item.name in (BACKUP_FILE, OLD_SESSIONS, OLD_DISCARDED) or item.name.startswith(_OWN_PREFIXES) \
                or item.name.endswith(".tmp"):
            continue
        found += [path for path in (item.rglob("*") if item.is_dir() else [item]) if path.is_file()]
    return found


def _contents(folder: Path) -> tuple[int, int]:
    """(files, bytes) of Ludusavi's backup in a game's folder."""
    files = _ludusavi_files(folder)
    return len(files), sum(path.stat().st_size for path in files)


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class BackupStore:
    def __init__(self, base: Path, machine: str):
        self._base = base
        self._machine = machine

    def folder(self, title: str) -> Path:
        return self._base / sanitize_game_title(title)

    # --- What is there ---

    def backup(self, title: str) -> Backup | None:
        """The game's backup, None if it has none."""
        data = _read_json(self.folder(title) / BACKUP_FILE)
        if data and data.get("id"):
            return Backup(data["id"], data.get("machine", ""), data.get("time", ""),
                          files=data.get("files"), size=data.get("bytes"), session=data.get("session", ""))
        return self._old_backup(title)

    def matched_id(self, title: str) -> str | None:
        """ID of the backup this machine's saves match."""
        data = _read_json(self.folder(title) / f"machine_{self._machine}.json")
        if data and data.get("backup"):
            return data["backup"]
        old = _read_json(self.folder(title) / f"current_{self._machine}.json")  # (Before this rule)
        return old.get("current_session_id") if old else None

    def state(self, title: str) -> SyncState:
        if self.needs_backup(title):
            return SyncState.LOCAL_NEWER
        backup = self.backup(title)
        if backup is None:
            return SyncState.NO_BACKUP
        return SyncState.SYNCED if backup.id == self.matched_id(title) else SyncState.BACKUP_NEWER

    # --- After a backup or a restore (worker threads) ---

    def backed_up(self, title: str) -> Backup:
        """Ludusavi just backed this machine's saves up into the folder: they are the backup."""
        folder = self.folder(title)
        files, size = _contents(folder)
        backup = Backup(str(uuid.uuid4()), self._machine, datetime.now().isoformat(timespec="seconds"),
                        files=files, size=size, session=self.session(title))
        atomic_write(folder / BACKUP_FILE, json.dumps(
            {"id": backup.id, "machine": backup.machine, "time": backup.time, "session": backup.session,
             "files": files, "bytes": size}, indent=2))
        self._matched(title, backup.id)
        return backup

    def all_here(self, title: str, backup: Backup) -> bool:
        """Whether all of the backup's files are on this machine (Proton Drive may still be
        bringing them). A backup that didn't record them (converted): taken as there."""
        if backup.files is None:
            return True
        return _contents(self.folder(title)) == (backup.files, backup.size)

    def backup_files(self, title: str) -> list[Path]:
        """The backup's files: Ludusavi's and backup.json (what other machines need)."""
        folder = self.folder(title)
        return [*_ludusavi_files(folder), folder / BACKUP_FILE]

    def recorded(self, title: str, backup_id: str, status: str) -> bool:
        """Whether the history has this event of that backup."""
        return any(e.get("backup") == backup_id and e["status"] == status for e in self.load_status_history(title))

    def restored(self, title: str, backup: Backup):
        """This machine's saves were restored from backup."""
        self._matched(title, backup.id)

    def _matched(self, title: str, backup_id: str):
        atomic_write(self.folder(title) / f"machine_{self._machine}.json",
                     json.dumps({"backup": backup_id}, indent=2))

    # --- Played here, not backed up yet ---

    def _flag(self, title: str) -> Path:
        return self.folder(title) / f"needs_backup_{self._machine}.flag"

    def needs_backup(self, title: str) -> bool:
        return self._flag(title).exists()

    def set_needs_backup(self, title: str, session: str = ""):
        """Played here (session: the play session's ID, kept until it's backed up)."""
        atomic_write(self._flag(title), session)

    def session(self, title: str) -> str:
        """The play session being backed up ("" if none recorded)."""
        try:
            return self._flag(title).read_text().strip()
        except OSError:
            return ""

    def clear_needs_backup(self, title: str):
        self._flag(title).unlink(missing_ok=True)

    # --- The backup table's history ---

    def _history_path(self, title: str) -> Path:
        return self.folder(title) / f"status_history_{self._machine}.json"

    def load_status_history(self, title: str) -> list[dict]:
        """The events, oldest first (entries of steps in progress, from before: left out)."""
        try:
            history = json.loads(self._history_path(title).read_text())
        except (OSError, ValueError):
            return []
        if not isinstance(history, list):
            return []
        return [e for e in history if isinstance(e, dict) and e.get("status") in EVENTS]

    def table_history(self, title: str) -> list[dict]:
        """The backup table's events, oldest first: this machine's, and every other
        machine's Synced (its own Restored and Failed are about what happened there)."""
        events = self.load_status_history(title)
        for path in self.folder(title).glob("status_history_*.json"):
            host = path.name[len("status_history_"):-len(".json")]
            if host == self._machine:
                continue
            try:
                theirs = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if isinstance(theirs, list):
                events += [{**e, "machine": e.get("machine") or host} for e in theirs
                           if isinstance(e, dict) and e.get("status") == "Synced"]
        return sorted(events, key=lambda e: e.get("timestamp", ""))[-MAX_HISTORY:]

    def record_event(self, title: str, status: str, machine: str = "", backup_id: str = "",
                     session: str = "", timestamp: str = "") -> bool:
        """An event (EVENTS) in the history: machine, whose saves it's about; backup_id,
        the backup it's about (recorded once); session: a Synced replaces the one
        before it of the same play session. Keeps the MAX_HISTORY latest. Whether
        it was recorded."""
        history = self.load_status_history(title)
        if backup_id and any(e.get("backup") == backup_id and e["status"] == status for e in history):
            return False
        entry = {"timestamp": timestamp or datetime.now().isoformat(timespec="seconds"), "status": status,
                 "machine": machine, "backup": backup_id, "session": session}
        last = history[-1] if history else None
        if status == "Synced" and session and last and last["status"] == "Synced" and last.get("session") == session:
            history[-1] = entry
        else:
            history.append(entry)
        history.sort(key=lambda e: e.get("timestamp", ""))
        atomic_write(self._history_path(title), json.dumps(history[-MAX_HISTORY:], indent=1))
        return True

    # --- Folders from before this rule ---

    def _old_backup(self, title: str) -> Backup | None:
        """The newest machine's session, as the backup (its folder must be there)."""
        folder = self.folder(title)
        newest = None
        for current in folder.glob("current_*.json"):
            session_id = (_read_json(current) or {}).get("current_session_id")
            history = _read_json(folder / current.name.replace("current_", "history_", 1)) or {}
            session = (history.get("sessions") or {}).get(session_id or "")
            if session and (newest is None or session.get("timestamp", "") > newest.get("timestamp", "")):
                newest = session
        if newest is not None:
            if not (folder / OLD_SESSIONS / newest["session_id"]).is_dir():
                return None  # (Proton Drive hasn't brought it yet)
            return Backup(newest["session_id"], newest.get("machine_name", ""),
                          newest.get("timestamp", ""), old_session=newest["session_id"])
        return None

    def convert(self, title: str):
        """Turn a folder from before this rule into this one: the newest session's
        files become Ludusavi's backup in the folder, the session tree goes.
        Nothing to do for a folder already converted."""
        backup = self.backup(title)
        if backup is None or not backup.old_session:
            return
        folder = self.folder(title)
        session = folder / OLD_SESSIONS / backup.old_session
        for item in session.iterdir():
            dest = folder / item.name
            if dest.is_dir():
                shutil.rmtree(dest)
            elif dest.exists():
                dest.unlink()
            item.rename(dest)
        matched = self.matched_id(title)
        atomic_write(folder / BACKUP_FILE, json.dumps(
            {"id": backup.id, "machine": backup.machine, "time": backup.time}, indent=2))
        if matched:  # This machine's own, kept in the new file: current_*.json goes
            self._matched(title, matched)
        for host_file in folder.glob("current_*.json"):
            host = host_file.name[len("current_"):-len(".json")]
            other = (_read_json(host_file) or {}).get("current_session_id")
            if other and not (folder / f"machine_{host}.json").exists():
                atomic_write(folder / f"machine_{host}.json", json.dumps({"backup": other}, indent=2))
        for name in (OLD_SESSIONS, OLD_DISCARDED):
            shutil.rmtree(folder / name, ignore_errors=True)
        for pattern in ("current_*.json", "history_*.json"):
            for old in folder.glob(pattern):
                old.unlink(missing_ok=True)
