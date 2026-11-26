#!/usr/bin/python
"""Keep nothing of Dropbox on this machine: exclude every top-level entry.

Run by x86-64-setup-dropbox-exclude-all.service on the hosts listed in
step/n_setup_apps.py. Dropbox on Linux has no online-only files, so its
selective sync is used instead: every entry of the Dropbox folder is added to
the daemon's ignore set, which makes Dropbox delete the local copy and stop
syncing it. The folder is watched, so a folder created later (on another
device) is excluded as soon as Dropbox starts downloading it.

The daemon is reached through its command socket, the protocol of Dropbox's
own dropbox.py ("dropbox exclude add").
"""

import json
import os
import socket
import time

DROPBOX_HOME = "/home/max/app/Dropbox/.dropbox"
SOCKET = f"{DROPBOX_HOME}/command_socket"
INFO = f"{DROPBOX_HOME}/info.json"
POLL_SECONDS = 5
DROPBOX_OWN = {".dropbox", ".dropbox.cache"}  # the daemon's, never synced


def command(name: str, **args: list[str]) -> dict[str, list[str]]:
    """Send one command to the daemon and return its reply fields."""
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(30)
        sock.connect(SOCKET)
        with sock.makefile("rw", encoding="utf-8") as stream:
            stream.write(name + "\n")
            for key, values in args.items():
                stream.write("\t".join([key, *values]) + "\n")
            stream.write("done\n")
            stream.flush()
            lines = []
            while (line := stream.readline()) and line.rstrip("\n") != "done":
                lines.append(line.rstrip("\n"))
    if not lines or lines[0] != "ok":
        raise RuntimeError(f"Dropbox refused {name}: {lines}")
    reply = {}
    for line in lines[1:]:
        key, *values = line.split("\t")
        reply[key] = [value for value in values if value]
    return reply


def dropbox_folder() -> str | None:
    """The synced folder, once Dropbox has been signed in."""
    try:
        with open(INFO, encoding="utf-8") as file:
            return json.load(file)["personal"]["path"]
    except (OSError, ValueError, KeyError):
        return None


def exclude_new_entries(folder: str, refused: set[str]) -> None:
    """Add every top-level entry not yet in the ignore set.

    An entry the daemon does not take (``unrecognized``, for example a file
    still being created) is kept in ``refused`` and asked again only once it
    has been gone from the folder.
    """
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return
    entries = {
        os.path.join(folder, name)
        for name in names
        if name not in DROPBOX_OWN
    }
    refused &= entries
    if not entries - refused:
        return
    ignored = set(command("get_ignore_set").get("ignore_set", []))
    new = sorted(entries - ignored - refused)
    if new:
        print("Excluding " + ", ".join(new), flush=True)
        reply = command("ignore_set_add", paths=new)
        if unrecognized := reply.get("unrecognized"):
            print("Dropbox could not exclude " + ", ".join(unrecognized), flush=True)
            refused.update(unrecognized)


def main() -> None:
    refused: set[str] = set()
    while True:
        folder = dropbox_folder()
        if folder:
            try:
                exclude_new_entries(folder, refused)
            except (OSError, RuntimeError) as error:  # daemon not up yet
                print(f"Dropbox not reachable: {error}", flush=True)
                time.sleep(30)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
