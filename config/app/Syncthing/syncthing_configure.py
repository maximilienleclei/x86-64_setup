#!/usr/bin/python
"""Give Syncthing its devices and shared folders, and its tray icon the connection.

Run at login by x86-64-setup-syncthing-configure.service. Only adds what is
missing and corrects the devices' names and the folders' paths: nothing is removed but the
folders of RETIRED_FOLDERS, so a device or folder added by hand stays. On a fresh install this restores the desktop's
side; its device ID comes back with its key (machine_state in
config/host/desktop/desktop.toml), so the devices know it still.

The devices (name -> device ID) are in private/secrets/syncthing_devices.json of the
checkout: git-ignored (the repository is public), synced by Proton Drive.
"""

import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from contextlib import closing
from pathlib import Path

HOME = Path("/home/max")
SYNCTHING_CONFIG = HOME / "app/Syncthing/config.xml"
TRAY_CONFIG = HOME / "app/Syncthing/.config/syncthingtray.ini"
DEVICES_FILE = HOME / "produce/x86-64_setup/private/secrets/syncthing_devices.json"
CLOUD = HOME  # Proton Drive's folder
LIBRARY = CLOUD / "consume/play/digital/content"
LIBRARY_IGNORES = Path("/usr/local/share/x86-64-setup/syncthing/content.stignore")
# The platforms it sends only as far as this machine keeps them (android_platforms_chosen)
LIBRARY_CHOSEN = Path("/usr/local/share/x86-64-setup/syncthing/content.chosen")
# Syncthing shares each folder through its view, where the names Android's storage refuses
# (":"...) show as look-alikes (colon_view.py, x86-64-setup-syncthing-view@.service):
# VIEW_DIR/<the folder's name>
VIEW_DIR = HOME / "app/Syncthing/view"
VIEW_COMMAND = "/usr/local/bin/x86-64-setup-syncthing-view"


def view_of(real: Path) -> Path:
    return VIEW_DIR / real.name


def realize_names(real: Path) -> None:
    """Names a device made with look-alikes before the view, given the real characters: the
    view then shows them as the devices have them (nothing seen as deleted or new)."""
    subprocess.run([VIEW_COMMAND, "--realize", str(real)], check=True)
PROTON_DRIVE_INDEX = HOME / "app/Proton Drive/data/sync-state.sqlite"  # The client's index of the cloud
# Folder ID (also its label) -> path, type. The same paths are bound into
# x86-64-setup-syncthing.service.
FOLDERS = {
    # RetroArch's folder on each Android device: saves, its settings
    # (config: core options, overrides, remaps, shader presets), shaders and
    # BIOS files (system); IGNORES leaves out what each device has of its
    # own. The desktop only passes them on: its own RetroArch keeps its
    # settings in its app home.
    "consume#play#digital#app#RetroArch": (
        CLOUD / "consume/play/digital/app/RetroArch",
        "sendreceive",
    ),
    # Eden's (the Switch's) folder, the one its wrapper keeps in Proton Drive
    # (config/app/lib/standalone_emulator.sh): nand (saves, the users they belong to, the
    # firmware) and keys. An Android device's Eden keeps its NAND in it (AArch64_setup's
    # tablet.md), so the saves go both ways.
    "consume#play#digital#app#Eden": (
        CLOUD / "consume/play/digital/app/Eden",
        "sendreceive",
    ),
    # The game library's platforms the devices emulate (LIBRARY_IGNORES, built from
    # config/host/desktop/desktop.toml's android_platforms, and of android_platforms_chosen the games
    # kept here): sent to them, nothing taken back.
    # The ID is from when they were a folder of their own: the devices know it.
    "consume#play#digital#content": (LIBRARY, "sendonly"),
    # Files dropped for every device go through Clipboard Sync now (Share -> Copy
    # everywhere), not a shared folder.
}
# Folder ID -> the devices (their names) it goes to; a folder not here goes to every
# device. The Switch is played on the tablet only (AArch64_setup's tablet.md): offered
# to the others, Eden's folder would wait on each one, never accepted.
FOLDER_DEVICES = {"consume#play#digital#app#Eden": {"tablet"}}
# Folder ID -> the ignore file (.stignore) written at its top before it is
# added, so that its first scan already leaves those files out.
IGNORES = {
    "consume#play#digital#app#RetroArch": Path(
        "/usr/local/share/x86-64-setup/syncthing/RetroArch.stignore"
    ),
    "consume#play#digital#content": LIBRARY_IGNORES,
    "consume#play#digital#app#Eden": Path("/usr/local/share/x86-64-setup/syncthing/Eden.stignore"),
}
# Seconds between full scans. Through a view Syncthing hears of no change made below it
# (Proton Drive bringing a PC's save, RetroArch or Eden here): it finds them by scanning,
# which compares sizes and times only. The library barely changes: Syncthing's hour.
RESCAN_SECONDS = {"consume#play#digital#app#RetroArch": 60, "consume#play#digital#app#Eden": 60}
# Folder IDs no longer used: taken out of Syncthing's configuration (their
# files stay): RetroArch's five folders (in consume/play/digital/self, then
# in RetroArch), replaced by the whole RetroArch folder, and that folder's ID
# before it moved to consume/play/digital/app; on the devices too.
RETIRED_FOLDERS = {
    f"consume#play#digital#{place}RetroArch#{name}"
    for place in ("self#", "")
    for name in ("saves", "states", "config", "shaders", "system")
} | {"consume#play#digital#RetroArch"}


# The devices are on Proton VPN (with its lockdown) or away: they dial the
# desktop at its public address (port 22000, forwarded by headscale_ddns.py),
# not the other way round. Each is found by discovery and its own dialing.
DIAL = ["dynamic"]
SERVER = "http://127.0.0.1:8384"
START_WAIT = 60  # Seconds Syncthing has to start


class Api:
    """Syncthing's REST API."""

    def __init__(self, server: str, key: str) -> None:
        self.server = server
        self.key = key

    def __call__(self, method: str, path: str, body: object = None) -> object:
        request = urllib.request.Request(
            f"{self.server}/rest/{path}",
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"X-API-Key": self.key, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            text = response.read()
        return json.loads(text) if text.strip() else None


def wait_for_syncthing(config: Path, server: str) -> Api:
    """Return the API once Syncthing has written its key and answers."""
    deadline = time.monotonic() + START_WAIT
    while True:
        try:
            key = ElementTree.parse(config).findtext("gui/apikey") or ""
            api = Api(server, key)
            api("GET", "system/ping")
            return api
        except (OSError, ElementTree.ParseError, urllib.error.URLError) as error:
            if time.monotonic() > deadline:
                sys.exit(f"Syncthing does not answer: {error}")
            time.sleep(1)


def apply_devices(api, devices: dict[str, str]) -> None:
    known = {device["deviceID"]: device for device in api("GET", "config/devices")}
    for name, device_id in devices.items():
        if device_id not in known:
            print(f"Adding device {name}")
            api("POST", "config/devices", {"deviceID": device_id, "name": name})  # Addresses: dynamic, the default
            continue
        changes = {}
        if known[device_id]["name"] != name:
            print(f"Renaming device {known[device_id]['name']} to {name}")
            changes["name"] = name
        if known[device_id].get("addresses", DIAL) != DIAL:
            print(f"Leaving {name} to dial in (no address of its own)")
            changes["addresses"] = DIAL
        if changes:
            api("PATCH", f"config/devices/{device_id}", changes)


def write_ignores(folder: Path, source: Path) -> None:
    """The folder's .stignore is the repository's (a change made there wins)."""
    if not source.is_file() or not folder.is_dir():
        return
    target = folder / ".stignore"
    if not target.is_file() or target.read_text() != source.read_text():
        print(f"Writing {target}")
        target.write_text(source.read_text())


def every_sent_folder_here(folder: Path, source: Path | None, index: Path | None = None,
                           chosen: Path | None = None) -> bool:
    """Each folder an ignore file sends ("!/name" lines) holds every entry Proton Drive's
    index lists in it: Proton Drive has brought them (it keeps them whole:
    proton_drive_always). Unknown (no index, a folder it doesn't list): no.
    The chosen platforms (chosen: one per line) are sent as far as kept here: not checked."""
    if source is None or not source.is_file():
        return False
    names = [line[2:].strip() for line in source.read_text().splitlines() if line.startswith("!/")]
    chosen = LIBRARY_CHOSEN if chosen is None else chosen
    partial = set(chosen.read_text().splitlines()) if chosen.is_file() else set()
    if not [name for name in names if name not in partial]:
        return False
    names = [name for name in names if name not in partial]
    index = index or PROTON_DRIVE_INDEX
    try:
        with closing(sqlite3.connect(f"{index.as_uri()}?mode=ro", uri=True, timeout=10)) as db:
            for name in names:
                relative = folder.relative_to(CLOUD) / name
                parent = db.execute("SELECT uid FROM remote_nodes WHERE relPath = ?", (relative.as_posix(),)).fetchone()
                if parent is None or not (folder / name).is_dir():
                    return False
                entries = {row[0] for row in db.execute("SELECT name FROM remote_nodes WHERE parentUid = ?", parent)}
                if not entries <= set(os.listdir(folder / name)):
                    return False
    except (sqlite3.Error, ValueError, OSError):
        return False
    return True


def apply_folders(api, devices: dict[str, str], folders=None, retired=None, ignores=None, views=None,
                  realize=None) -> None:
    """folders: their real paths; Syncthing has each one's view (views(real))."""
    views = view_of if views is None else views
    realize = realize_names if realize is None else realize
    folders = FOLDERS if folders is None else folders
    retired = RETIRED_FOLDERS if retired is None else retired
    ignores = IGNORES if ignores is None else ignores
    for folder_id, source in ignores.items():
        if folder_id in folders:
            write_ignores(folders[folder_id][0], source)
    known = {folder["id"]: folder for folder in api("GET", "config/folders")}
    # First, so that a folder replacing one at the same path is added alone.
    for folder_id in sorted(retired & known.keys()):
        print(f"Removing retired folder {folder_id}")
        api("DELETE", f"config/folders/{urllib.parse.quote(folder_id, safe='')}")
        del known[folder_id]
    for folder_id, (path, kind) in folders.items():
        names = FOLDER_DEVICES.get(folder_id)
        wanted = [device for name, device in devices.items() if names is None or name in names]
        if folder_id not in known:
            if not path.is_dir():  # Proton Drive has not synced it yet: next login
                print(f"Not adding {folder_id} yet: {path} does not exist")
                continue
            print(f"Adding folder {folder_id}")
            realize(path)
            api("POST", "config/folders", {
                "id": folder_id,
                "label": folder_id,
                "path": str(views(path)),
                "type": kind,
                "devices": [{"deviceID": device} for device in wanted],
                **({"rescanIntervalS": RESCAN_SECONDS[folder_id]} if folder_id in RESCAN_SECONDS else {}),
            })
            continue
        rescan = RESCAN_SECONDS.get(folder_id)
        if rescan is not None and known[folder_id].get("rescanIntervalS") != rescan:
            print(f"Scanning {folder_id} every {rescan} s")
            api("PATCH", f"config/folders/{urllib.parse.quote(folder_id, safe='')}", {"rescanIntervalS": rescan})
        # Moved: only to a folder that has Syncthing's marker, hence is the synced one,
        # or to one whose sent files are all here (every_sent_folder_here): for a
        # folder that only sends, a file not here yet would be deleted on the devices.
        shown = views(path)
        if known[folder_id].get("path", str(shown)) != str(shown):
            source = ignores.get(folder_id)
            if not (path / ".stfolder").is_dir() and kind == "sendonly" and every_sent_folder_here(path, source):
                (path / ".stfolder").mkdir(exist_ok=True)
            if (path / ".stfolder").is_dir():
                # Paused first: a name realized under a running Syncthing would be sent as deleted
                api("PATCH", f"config/folders/{urllib.parse.quote(folder_id, safe='')}", {"paused": True})
                realize(path)  # Before Syncthing looks through the view: the devices' names as they were
                print(f"Moving {folder_id} to {shown}")
                api(
                    "PATCH",
                    f"config/folders/{urllib.parse.quote(folder_id, safe='')}",
                    {"path": str(shown), "paused": False},
                )
            else:
                print(f"Not moving {folder_id} to {shown} yet: what it sends isn't all here")
        # The existing entries are sent back whole: they hold each device's
        # own settings.
        # A device of ours the folder doesn't go to is taken off it (this one's own
        # entry and devices added by hand stay).
        unwanted = set(devices.values()) - set(wanted)
        shared = known[folder_id]["devices"]
        kept = [device for device in shared if device["deviceID"] not in unwanted]
        present = {device["deviceID"] for device in kept}
        missing = [device for device in wanted if device not in present]
        if missing or len(kept) != len(shared):
            print(f"Sharing {folder_id} with {len(missing)} more device(s), "
                  f"{len(shared) - len(kept)} fewer")
            api(
                "PATCH",
                f"config/folders/{urllib.parse.quote(folder_id, safe='')}",
                {"devices": kept + [{"deviceID": device} for device in missing]},
            )


def write_tray_connection(path: Path, server: str, key: str) -> None:
    """Connect the tray icon, unless its settings already hold this key."""
    if path.exists() and key in path.read_text():
        return
    print("Writing the tray's connection")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Readable by its owner only: the key controls Syncthing.
    path.unlink(missing_ok=True)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT, 0o600), "w") as file:
        file.write(
            "[tray]\n"
            "connections\\size=1\n"
            "connections\\1\\label=desktop\n"
            f"connections\\1\\syncthingUrl={server}\n"
            f"connections\\1\\apiKey=@ByteArray({key})\n"
            "connections\\1\\autoConnect=true\n"
        )


def main() -> None:
    api = wait_for_syncthing(SYNCTHING_CONFIG, SERVER)
    write_tray_connection(TRAY_CONFIG, SERVER, api.key)
    if not DEVICES_FILE.is_file():
        print(f"No devices: {DEVICES_FILE} does not exist (yet)")
        return
    devices = json.loads(DEVICES_FILE.read_text())
    apply_devices(api, devices)
    apply_folders(api, devices)


if __name__ == "__main__":
    main()
