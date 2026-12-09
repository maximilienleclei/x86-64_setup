#!/usr/bin/env python3
"""A machine's state that a wipe or a reinstall would lose, kept in private/secrets/.

Some small files are a machine's identity or memory, and nothing in the build
makes them again: its SSH key, its Tailscale node, the desktop's Headscale
database, the device lists of Clipboard Sync and Pi Remote. On 2026-12-01 a
wiped /persist lost them all, and each had to be set up again by hand.

Each of them (machine_state in config/base.toml and the host's file) is copied
into private/secrets/state/<host>/ in the synced checkout: git-ignored, synced by
Proton Drive. /etc/x86-64-setup/machine-state lists them.

- restore (at boot, before the services that read them): a file this machine
  has not yet restored or kept as its own is put back from private/secrets/, the one
  there now moved aside (<path>.before-restore). That is the case after a
  reinstall, whose services made new ones before Proton Drive brought
  private/secrets/: the restore happens at the next boot. A file with nothing in
  private/secrets/ becomes this machine's own.
- save (when one of them changes: x86-64-setup-machine-state-save.path starts
  it, and it waits --after seconds for more changes, so a burst is saved once;
  a shutdown meanwhile ends the wait): each file restored or kept is copied into
  private/secrets/ when it changed. Never one of a fresh install while private/secrets/ has
  another: that one is put back at the next boot first.

What this machine did with each file is in /var/lib/x86-64-setup-machine-state
(persisted). Deleting a file's mark there and rebooting puts it back from
private/secrets/ again.
"""

import hashlib
import json
import os
import shutil
import signal
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

LIST = Path("/etc/x86-64-setup/machine-state")
MARKS = Path("/var/lib/x86-64-setup-machine-state")
META = "meta.json"


def log(message: str) -> None:
    print(message, flush=True)


def mark_path(marks: Path, path: str) -> Path:
    return marks / (path.strip("/").replace("/", "#") + ".mark")


def is_database(path: str) -> bool:
    return path.endswith((".sqlite", ".db"))


def snapshot(path: Path, into: Path) -> None:
    """A copy of the file as it is now: a database through SQLite's backup, consistent while in use."""
    if is_database(str(path)):
        source = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        target = sqlite3.connect(into)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
    else:
        shutil.copyfile(path, into)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class State:
    def __init__(self, host: str, secrets: Path, items: list[str], marks: Path = MARKS) -> None:
        self.secrets = secrets
        self.store = secrets / "state" / host
        self.items = items
        self.marks = marks

    def stored(self, path: str) -> Path:
        return self.store / path.strip("/")

    def meta(self) -> dict:
        try:
            return json.loads((self.store / META).read_text())
        except (OSError, ValueError):
            return {}

    def mark(self, path: str, how: str) -> None:
        self.marks.mkdir(parents=True, exist_ok=True)
        mark_path(self.marks, path).write_text(how + "\n")

    def marked(self, path: str) -> bool:
        return mark_path(self.marks, path).exists()

    def synced(self) -> bool:
        """private/secrets/ is here: Proton Drive brought it (not yet, just after a reinstall)."""
        return self.secrets.is_dir()

    def restore(self) -> None:
        if not self.synced():
            log(f"{self.secrets} is not here yet: nothing restored")
            return
        meta = self.meta()
        for path in self.items:
            if self.marked(path):
                continue
            stored, live = self.stored(path), Path(path)
            if not stored.is_file():
                self.mark(path, "own")  # Nothing kept of it: this machine's is the one
                continue
            if live.is_file() and digest(live) == digest(stored):
                self.mark(path, "restored")
                continue
            for suffix in ("", "-wal", "-shm") if is_database(path) else ("",):
                old = Path(path + suffix)
                if old.exists():
                    old.replace(Path(path + suffix + ".before-restore"))
            live.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            staged = live.with_name(live.name + ".restoring")
            shutil.copyfile(stored, staged)
            info = meta.get(path, {})
            os.chmod(staged, info.get("mode", 0o600))
            os.chown(staged, info.get("uid", live.parent.stat().st_uid), info.get("gid", live.parent.stat().st_gid))
            staged.replace(live)
            self.mark(path, "restored")
            log(f"Restored {path} from {stored}")

    def save(self) -> None:
        if not self.synced():
            return
        meta = self.meta()
        owner = self.secrets.stat()
        changed = False
        for path in self.items:
            stored, live = self.stored(path), Path(path)
            if not self.marked(path):
                if stored.is_file():
                    # A fresh install's: what private/secrets/ has is put back at the next boot
                    log(f"Not saved: {path} (private/secrets/ has this machine's, restored at the next boot)")
                    continue
                self.mark(path, "own")
            if not live.is_file():
                continue
            with tempfile.TemporaryDirectory() as work:
                copy = Path(work) / "copy"
                snapshot(live, copy)
                if stored.is_file() and digest(copy) == digest(stored):
                    continue
                self._mkdirs(stored.parent, owner)
                staged = stored.with_name(stored.name + ".saving")
                shutil.copyfile(copy, staged)
            os.chmod(staged, 0o600)
            os.chown(staged, owner.st_uid, owner.st_gid)
            staged.replace(stored)
            info = live.stat()
            meta[path] = {"mode": info.st_mode & 0o7777, "uid": info.st_uid, "gid": info.st_gid}
            changed = True
            log(f"Saved {path}")
        if changed:
            index = self.store / META
            staged = index.with_name(META + ".saving")
            staged.write_text(json.dumps(meta, indent=1, sort_keys=True) + "\n")
            os.chown(staged, owner.st_uid, owner.st_gid)
            staged.replace(index)

    def _mkdirs(self, folder: Path, owner: os.stat_result) -> None:
        missing = []
        while not folder.exists():
            missing.append(folder)
            folder = folder.parent
        for each in reversed(missing):
            each.mkdir(mode=0o700)
            os.chown(each, owner.st_uid, owner.st_gid)


def settle(seconds: float) -> None:
    """Waits for the rest of a burst of changes (the path unit starts a save at the first), so it is saved once. A
    stop (a shutdown) ends the wait at once and the save goes on; a stop during the save is let finish it."""
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    stopped.wait(seconds)


def main() -> None:
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    if mode not in ("restore", "save"):
        sys.exit("usage: x86-64-setup-machine-state restore|save [--after SECONDS]")
    if mode == "save" and sys.argv[2:3] == ["--after"]:
        settle(float(sys.argv[3]))
    listing = json.loads(LIST.read_text())
    state = State(listing["host"], Path(listing["secrets"]), listing["items"])
    getattr(state, mode)()


if __name__ == "__main__":
    main()
