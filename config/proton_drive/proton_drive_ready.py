#!/usr/bin/python
"""Proton Drive is ready: signed in, set up on this machine once, its folder there.

Run by x86-64-setup-proton-drive-ready.service, which the client's service
upholds; the services that use the folder start after it. It never gives up (a
first sign-in can take any time).

Proton Drive is a plain folder (the package has no FUSE helper), so whatever is
not hidden from this computer is downloaded. The folders listed in
/etc/x86-64-setup/proton-drive-excluded (the game library: more than the disk)
must never be, not even on the first sync, which the client starts on its own as
soon as it is signed in. So a fresh client starts paused
(x86-64-setup-proton-drive-first-run), and this, once signed in:

1. ignores the excluded folders (an ignored item is never downloaded) and
   resumes;
2. after the first full pass, which indexes them, hides them from this computer
   (Digital Play Interface includes games back one by one) and stops ignoring
   them;
3. records that it is done (MARKER), so it happens once per machine.

Every run also sets the ignore list: unlike the client's default, .git folders
sync (the repositories in produce/ are worked on in place).
"""

import http.client
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
FOLDER = HOME / "cloud/Proton Drive"
STATE = HOME / ".local/share/proton-drive-ubuntu"
MARKER = STATE / "x86-64-setup-excluded"
EXCLUDED_LIST = Path("/etc/x86-64-setup/proton-drive-excluded")
SOCKET = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "protondrive/control.sock"
# The client's default without .git: node_modules is rebuilt, backups (*~) stay here.
IGNORED = ["node_modules", "node_modules/**", "*~"]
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
    """One request on the daemon's control socket (the only way to its settings)."""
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
    result = subprocess.run(["protondrive", *args], capture_output=True, text=True, timeout=300)
    if result.returncode != 0:
        raise RuntimeError(f"protondrive {' '.join(args)}: {(result.stderr or result.stdout).strip()}")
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


def set_ignored(patterns: list[str]) -> None:
    control("POST", "/drive/settings", {"ignorePatterns": patterns})


def hidden() -> dict[str, str]:
    return {item["path"]: item["state"] for item in control("GET", "/availability/hidden")["items"]}


def exclude_once(paths: list[str]) -> None:
    """Steps 1-3 of the module docstring."""
    set_ignored([*IGNORED, *(pattern for path in paths for pattern in (path, f"{path}/**"))])
    protondrive("resume")
    first = wait_for("the first sync", lambda s: s.get("lastSyncAt") and s.get("state") == "idle")
    log(f"First sync done ({first['stats']['totalFiles']} files)")
    for path in paths:
        try:
            protondrive("hide", f"/my-files/{path}")
        except RuntimeError as e:
            log(f"Not hidden, left ignored: {e}")  # Not in Proton Drive (yet): stays out all the same
            continue
        while hidden().get(path) != "hidden":
            time.sleep(POLL_S)
        log(f"Hidden from this computer: {path}")
    set_ignored(ignore_list(paths))
    MARKER.write_text("\n".join(paths) + "\n")


def ignore_list(paths: list[str]) -> list[str]:
    """IGNORED, and the excluded folders that couldn't be hidden: they stay out all the same."""
    shown = hidden()
    return [*IGNORED, *(p for path in paths if path not in shown for p in (path, f"{path}/**"))]


def main() -> None:
    wait_for("sign-in (open Proton Drive, or run: protondrive auth login)", lambda s: s.get("loggedIn"))
    if not MARKER.exists():
        exclude_once(excluded())
    else:
        set_ignored(ignore_list(excluded()))
    while not (FOLDER / "consume").is_dir():
        time.sleep(POLL_S)
    log(f"Proton Drive is ready at {FOLDER}")


if __name__ == "__main__":
    main()
