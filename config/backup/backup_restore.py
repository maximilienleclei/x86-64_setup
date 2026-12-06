#!/usr/bin/env python3
"""Put /persist back from the nightly backups in Proton Drive (docs/RECIPES.md,
"Back up and restore /persist"), in one command:

    x86-64-setup-backup-restore              # this machine, the latest state
    x86-64-setup-backup-restore --list       # what it would use, nothing done
    x86-64-setup-backup-restore --until 2026-12-05 --host desktop

It takes the last full archive (at or before --until) and every daily one
after it, downloads them with the Proton Drive client (run it as the user,
signed in), and unpacks them in order into /persist through sudo. Then a
reboot shows the restored files. Meant for a fresh install, or a /persist
that lost files: what an archive holds replaces what is there, and a daily
archive also deletes what was deleted that day.
"""

import argparse
import json
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

FOLDER = "/my-files/produce/x86-64_setup/backup"
ARCHIVE = re.compile(r"^(?P<host>.+)-(?P<time>\d{4}-\d{2}-\d{2}_\d{4})-(?P<kind>full|incr)\.tar\.zst$")
WORK = Path("/var/tmp/x86-64-setup-restore")
PERSIST = "/persist"


def chosen(names: list[str], until: str | None = None) -> list[str]:
    """The archives to unpack, in order: the last full one at or before `until`
    (a date, or a date and time as in the names), then each daily one after it."""
    archives = sorted((ARCHIVE.match(n)["time"], n) for n in names if ARCHIVE.match(n))
    if until:
        bound = until if "_" in until else until + "_9999"
        archives = [(t, n) for t, n in archives if t <= bound]
    fulls = [i for i, (_, n) in enumerate(archives) if n.endswith("-full.tar.zst")]
    if not fulls:
        return []
    return [n for _, n in archives[fulls[-1]:]]


def drive(*args: str) -> str:
    return subprocess.run(["proton_drive", *args], check=True, capture_output=True, text=True).stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", default=socket.gethostname(), help="whose backups (default: this machine)")
    parser.add_argument("--until", help="the state of that day (YYYY-MM-DD, or YYYY-MM-DD_HHMM)")
    parser.add_argument("--list", action="store_true", help="show the archives it would use, and stop")
    parser.add_argument("--yes", action="store_true", help="no confirmation")
    options = parser.parse_args()

    remote = f"{FOLDER}/{options.host}"
    try:
        listing = {item["name"]: item for item in json.loads(drive("ls", remote, "--json"))}
    except subprocess.CalledProcessError as error:
        sys.exit(f"Could not list {remote}: {(error.stderr or '').strip() or 'no backup there'}")
    plan = chosen(list(listing), options.until)
    if not plan:
        sys.exit(f"No full archive in {remote}" + (f" up to {options.until}" if options.until else ""))
    total = sum(listing[name].get("size", 0) for name in plan)
    print(f"From {remote}, in order ({total / 1e9:.1f} GB):")
    for name in plan:
        print(f"  {name}")
    if options.list:
        return
    if not options.yes and input(f"Unpack these into {PERSIST}, replacing what is there? Type RESTORE: ") != "RESTORE":
        sys.exit("Nothing done")

    WORK.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(WORK).free < total * 1.1:
        sys.exit(f"Not enough room in {WORK} for {total / 1e9:.1f} GB of archives")
    try:
        for name in plan:
            local = WORK / name
            if not local.is_file() or local.stat().st_size != listing[name].get("size"):
                print(f"Downloading {name}")
                drive("download", f"{remote}/{name}", str(local))
        for name in plan:
            print(f"Unpacking {name}")
            unpack = subprocess.Popen(["zstd", "-dc", str(WORK / name)], stdout=subprocess.PIPE)
            subprocess.run(
                ["sudo", "tar", "--extract", "--file=-", "--listed-incremental=/dev/null",
                 "--xattrs", "--acls", "--numeric-owner", "-C", PERSIST],
                stdin=unpack.stdout, check=True,
            )
            unpack.stdout.close()
            if unpack.wait() != 0:
                sys.exit(f"Could not read {name}")
    finally:
        print(f"The archives stay in {WORK} until it is emptied: rm -r {WORK}")
    print(f"Restored {PERSIST} from {len(plan)} archive(s). Reboot to use it.")


if __name__ == "__main__":
    main()
