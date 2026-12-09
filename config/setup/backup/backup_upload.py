#!/usr/bin/python
"""Send the archives of x86-64-setup-backup-pack to Proton Drive; keep a week.

Run in the desktop session, where Proton Drive is signed in: started by the
nightly pack when the session runs, and once Proton Drive is ready (at login). The archives go to "produce/x86-64_setup/backup/<host>/"
in Proton Drive with the client's own upload, one way: that folder is in the
client's ignore list (config/app/Proton Drive/system/proton_drive_ready.py), so the sync
never downloads it and never mirrors a deletion into it.

Kept: every archive of the last 7 days, and the last full archive before them
with what follows it, so each kept archive can be restored. Older ones go to the
Proton Drive Trash, and only after this run sent everything it had.
"""

import datetime
import json
import re
import socket
import subprocess
import sys
from pathlib import Path

OUTGOING = Path("/var/tmp/x86-64-setup-backup")
STATE = Path("/var/lib/x86-64-setup-backup")
UPLOADED = STATE / "uploaded"
ALERT = STATE / "alert"
FOLDER = "produce/x86-64_setup/backup"  # In the drive; its folders are made if missing
KEEP_DAYS = 7
ARCHIVE = re.compile(r"^(?P<host>.+)-(?P<time>\d{4}-\d{2}-\d{2}_\d{4})-(?P<kind>full|incr)\.tar\.zst$")


def drive(*args: str) -> str:
    return subprocess.run(["proton_drive", *args], check=True, capture_output=True, text=True).stdout


def children(remote: str) -> list[str]:
    return [item["name"] for item in json.loads(drive("ls", remote, "--json"))]


def ensure_folder(parent: str, name: str) -> str:
    if name not in children(parent):
        drive("mkdir", parent, name)
    return f"{parent}/{name}"


def archive_time(name: str) -> datetime.datetime:
    return datetime.datetime.strptime(ARCHIVE.match(name)["time"], "%Y-%m-%d_%H%M")


def to_delete(names: list[str], now: datetime.datetime, keep_days: int = KEEP_DAYS) -> list[str]:
    """The archives a week of backups no longer needs (names sort by time)."""
    archives = sorted(name for name in names if ARCHIVE.match(name))
    cutoff = now - datetime.timedelta(days=keep_days)
    older_fulls = [
        i for i, name in enumerate(archives)
        if ARCHIVE.match(name)["kind"] == "full" and archive_time(name) < cutoff
    ]
    if not older_fulls:
        return []
    # The last full archive before the cutoff is the base of what follows it.
    return archives[: older_fulls[-1]]


def warn(message: str) -> None:
    print(message, file=sys.stderr)
    subprocess.run(["notify-send", "--urgency=critical", "Backup", message], check=False)


def main() -> None:
    if ALERT.is_file():
        warn(ALERT.read_text().strip())
    pending = sorted(OUTGOING.glob("*.tar.zst")) if OUTGOING.is_dir() else []
    remote = "/my-files"
    for name in [*FOLDER.split("/"), socket.gethostname()]:
        remote = ensure_folder(remote, name)
    for archive in pending:
        drive("upload", str(archive), remote)
        with UPLOADED.open("a") as log:
            log.write(f"{archive.name}\n")
        archive.unlink()
        print(f"Sent {archive.name}")
    for name in to_delete(children(remote), datetime.datetime.now()):
        drive("trash", f"{remote}/{name}")
        print(f"Moved {name} to the Proton Drive Trash")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        warn(f"Backup not sent: {' '.join(error.cmd[:2])} failed: {error.stderr.strip()[-300:]}")
        sys.exit(1)
