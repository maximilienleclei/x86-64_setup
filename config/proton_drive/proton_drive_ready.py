#!/usr/bin/python
"""Proton Drive is ready: signed in, set up on this machine, its folder there.

Run by x86-64-setup-proton-drive-ready.service, which the client's service
upholds; the services that use the folder start after it. It never gives up (a
first sign-in can take any time). Run again hourly (--hide-new, by
x86-64-setup-proton-drive-hide-new.timer) for what appeared meanwhile.

Proton Drive is a plain folder (the package has no FUSE helper), synced both
ways. /etc/x86-64-setup/proton-drive-excluded is this machine's
selective sync: each line a Proton Drive path, where "*" stands for any name at
that level ("consume/play/digital/content/*/*": each game of the library).
Whatever a line matches is hidden from this computer, as a selective-sync exclusion is:
never downloaded, never even listed. Each match is hidden once, when it is first
seen: what is kept here (Digital Play Interface keeps a game by unhiding and
pinning it), or unhidden by hand later, stays so.

None of it may be downloaded, not even by the first sync, which the client starts
on its own as soon as it is signed in. So a fresh client starts paused
(x86-64-setup-proton-drive-first-run), and this, once signed in, ignores what the
lines match (an ignored item is never downloaded, but the folders above it are
still listed, so the matches get known), resumes, and after the first full pass
hides the matches and stops ignoring them. SEEN records each match handled, so
it is never hidden again. A machine set up before hiding (only online-only then,
OLD_MARKER) gets its matches hidden once, without a new first sync.

Every run also sets the ignore list, the client's default: a repository's
files sync, its .git doesn't. Each machine keeps its own .git, and commits go
between machines through the repository's remote (git fetch, then git reset
origin/main, which leaves the files as they are). A .git synced too changed
under git on every machine at once: each git command on one of them rewrote
.git/index and its siblings everywhere, and made conflict copies.
"""

import http.client
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
FOLDER = HOME / "cloud/Proton Drive"
STATE = HOME / ".local/share/proton-drive-ubuntu"
SEEN = STATE / "x86-64-setup-excluded.v2"  # Matches handled: never hidden again
OLD_MARKER = STATE / "x86-64-setup-excluded"  # Before hiding: the excluded paths were only made online-only
INDEX = STATE / "ubuntu-sync-state.sqlite"
EXCLUDED_LIST = Path("/etc/x86-64-setup/proton-drive-excluded")
SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "protondrive/control.sock"
# The client's default: .git stays on each machine (see above), node_modules is rebuilt,
# backups (*~) stay here, and the machines' backups are only in Proton Drive: sent
# one way by config/backup/backup_upload.py, never synced either way.
BACKUP_FOLDER = "x86-64_setup backups"
IGNORED = [".git", ".git/**", "node_modules", "node_modules/**", "*~", BACKUP_FOLDER, f"{BACKUP_FOLDER}/**"]
POLL_S = 2


def log(message: str) -> None:
    print(message, file=sys.stderr, flush=True)


class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: Path):
        super().__init__("localhost", timeout=60)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self._path))


def control(method: str, route: str, body: dict | None = None) -> dict:
    """One request on the daemon's control socket (the only way to its settings).
    Just started, the daemon can answer its status before the socket is there
    (or listening): waited for, as a sign-in is."""
    while True:
        try:
            return _control_once(method, route, body)
        except (FileNotFoundError, ConnectionRefusedError):
            time.sleep(POLL_S)


def _control_once(method: str, route: str, body: dict | None) -> dict:
    connection = _UnixConnection(SOCKET)
    try:
        payload = json.dumps(body) if body is not None else None
        headers = {"Content-Type": "application/json"} if payload else {}
        connection.request(method, route, payload, headers)
        response = connection.getresponse()
        answer = json.loads(response.read() or b"{}")
    finally:
        connection.close()
    if response.status != 200:
        raise RuntimeError(f"{method} {route}: {answer.get('error', response.status)}")
    return answer


def protondrive(*args: str) -> str:
    result = subprocess.run(["proton_drive", *args], capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError(f"proton_drive {' '.join(args)}: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def status() -> dict | None:
    """The daemon's status, None while it doesn't answer (starting, stopped)."""
    try:
        return json.loads(protondrive("status", "--json"))
    except (RuntimeError, ValueError, subprocess.TimeoutExpired):
        return None


def wait_for(what: str, condition) -> dict:
    said = False
    while True:
        answer = status()
        if answer is not None and condition(answer):
            return answer
        if not said:
            log(f"Waiting for Proton Drive: {what}")
            said = True
        time.sleep(POLL_S)


def excluded() -> list[str]:
    if not EXCLUDED_LIST.is_file():
        return []
    return [line.strip().strip("/") for line in EXCLUDED_LIST.read_text().splitlines() if line.strip()]


def glob_escape(path: str) -> str:
    """A path as an ignore pattern that matches it only (they are globs: "[Archived]" is one)."""
    return "".join(f"\\{c}" if c in "[]?{}!()\\" else c for c in path)  # (* is kept: "any name at that level")


def entry_patterns(entry: str) -> list[str]:
    """What the first sync ignores for a line: what it matches, and what is in that."""
    at = glob_escape(entry)
    return [at, f"{at}/**"]


def set_ignored(patterns: list[str]) -> None:
    control("POST", "/drive/settings", {"ignorePatterns": patterns})


def hidden() -> dict[str, str]:
    return {item["path"]: item["state"] for item in control("GET", "/availability/hidden")["items"]}


def _index() -> sqlite3.Connection:
    return sqlite3.connect(f"{INDEX.as_uri()}?mode=ro", uri=True, timeout=30)


def matches(entry: str) -> list[str]:
    """What Proton Drive has that a line matches, as the client's index knows it (levels: name, or * for any)."""
    found = [""]
    with _index() as db:
        for name in entry.split("/"):
            below = []
            for parent in found:
                rows = db.execute(
                    "SELECT relPath, name FROM remote_nodes WHERE parentUid = "
                    "(SELECT uid FROM remote_nodes WHERE relPath = ?)", (parent,))
                below += [rel for rel, child in rows if name in ("*", child)]
            found = below
    return found


def kept_here(path: str) -> bool:
    """Kept here by its own mark (Digital Play Interface pins a game it keeps): not the whole drive's."""
    with _index() as db:
        row = db.execute(
            "SELECT availability.pin FROM availability JOIN remote_nodes"
            " ON remote_nodes.uid = availability.nodeUid WHERE remote_nodes.relPath = ?", (path,)).fetchone()
    return bool(row) and row[0] == "pinned"


def hide(path: str) -> bool:
    try:
        protondrive("hide", f"/my-files/{path}")
    except RuntimeError as e:
        log(f"Not hidden: {e}")
        return False
    while hidden().get(path) != "hidden":
        time.sleep(POLL_S)
    log(f"Hidden from this computer: {path}")
    return True


def seen() -> set[str]:
    return set(SEEN.read_text().split("\n")) - {""} if SEEN.exists() else set()


def hide_new(entries: list[str]) -> list[str]:
    """Hides each match not seen before, unless it is kept here; records what was handled. Returns the matches
    that couldn't be hidden (Proton Drive didn't answer, say): left ignored, so not downloaded meanwhile."""
    handled = seen()
    already = hidden()
    failed = []
    for entry in entries:
        for path in matches(entry):
            if path in handled:
                continue
            if path in already or kept_here(path) or hide(path):
                handled.add(path)
            else:
                failed.append(path)
    SEEN.write_text("".join(f"{path}\n" for path in sorted(handled)))
    return failed


def first_sync(entries: list[str]) -> None:
    """The module docstring's first sync."""
    set_ignored([*IGNORED, *(pattern for entry in entries for pattern in entry_patterns(entry))])
    protondrive("resume")
    first = wait_for("the first sync", lambda s: s.get("lastSyncAt") and s.get("state") == "idle")
    log(f"First sync done ({first['stats']['totalFiles']} files)")
    set_ignored([*IGNORED, *(p for path in hide_new(entries) for p in entry_patterns(path))])


def main() -> None:
    wait_for("sign-in (open Proton Drive, or run: proton_drive auth login)", lambda s: s.get("loggedIn"))
    entries = excluded()
    if not SEEN.exists() and not OLD_MARKER.exists():
        first_sync(entries)
    else:
        set_ignored([*IGNORED, *(p for path in hide_new(entries) for p in entry_patterns(path))])
    if "--hide-new" in sys.argv[1:]:
        return
    while not (FOLDER / "consume").is_dir():
        time.sleep(POLL_S)
    log(f"Proton Drive is ready at {FOLDER}")


if __name__ == "__main__":
    main()
