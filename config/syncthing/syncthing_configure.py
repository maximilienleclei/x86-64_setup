#!/usr/bin/python
"""Give Syncthing its devices and shared folders, and its tray icon the connection.

Run at login by x86-64-setup-syncthing-configure.service. Only adds what is
missing and corrects the devices' names and the folders' paths: nothing is removed, so a device or
folder added by hand stays. On a fresh install this restores the desktop's
side; its device ID is new then (the private key is in no backup), so each
device still has to be told the new ID.

The devices (name -> device ID) are in secrets/syncthing_devices.json of the
checkout: git-ignored (the repository is public), synced by Proton Drive.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from pathlib import Path

HOME = Path("/home/max")
SYNCTHING_CONFIG = HOME / "app/Syncthing/config.xml"
TRAY_CONFIG = HOME / "app/SyncthingTray/.config/syncthingtray.ini"
DEVICES_FILE = (
    HOME / "cloud/Proton Drive/produce/x86-64_setup/secrets/syncthing_devices.json"
)
CLOUD = HOME / "cloud/Proton Drive"
# Folder ID (also its label) -> path, type. The same paths are bound into
# x86-64-setup-syncthing.service.
FOLDERS = {
    "consume#play#digital#self#RetroArch#saves": (
        CLOUD / "consume/play/digital/self/RetroArch/saves",
        "sendreceive",
    ),
    "consume#play#digital#self#RetroArch#states": (
        CLOUD / "consume/play/digital/self/RetroArch/states",
        "sendreceive",
    ),
    "consume#play#digital#content": (
        CLOUD / "consume#play#digital#content",
        "sendonly",
    ),
    # Drop a file on one device, find it on all of them (KDE Connect only
    # shares the clipboard with the phones). The computers get it through
    # Proton Drive itself.
    "Syncthing": (CLOUD / "Syncthing", "sendreceive"),
}
# The Pixel's other profiles (phone-<profile ID>) have no RetroArch: they get
# only the Syncthing folder. Every other device gets every folder.
PROFILE_PREFIX = "phone-"
PROFILE_FOLDERS = {"Syncthing"}


def shares(name: str, folder_id: str) -> bool:
    """Whether the device with this name gets this folder."""
    return not name.startswith(PROFILE_PREFIX) or folder_id in PROFILE_FOLDERS

# Devices that are on the Headscale tailnet are dialed there first (direct and
# encrypted, at home or away; the phones use the desktop as exit node), then
# by discovery. The 100.64.x addresses only exist inside the tailnet.
# The Pixel's profiles share one network stack, so each listens on its own
# port (22100 + profile ID), set in its Syncthing-Fork; the others use 22000.
TAILNET = {
    "s9": "100.64.0.5",
    "s10": "100.64.0.6",
    "tablet": "100.64.0.7",
    "phone-10": "100.64.0.8",
    "phone-13": "100.64.0.9",
    "phone-22": "100.64.0.10",
    "phone-31": "100.64.0.11",
    "phone-26": "100.64.0.13",
    "phone-24": "100.64.0.12",
    "phone-29": "100.64.0.14",
    "phone-0": "100.64.0.15",
    "tv": "100.64.0.17",  # On Tailscale with lockdown: the home network is blocked
}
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


def addresses(name: str) -> list[str] | None:
    """Where Syncthing dials the device: its tailnet address, then discovery."""
    if name not in TAILNET:
        return None
    port = 22100 + int(name[len(PROFILE_PREFIX):]) if name.startswith(PROFILE_PREFIX) else 22000
    return [f"tcp://{TAILNET[name]}:{port}", "dynamic"]


def apply_devices(api, devices: dict[str, str]) -> None:
    known = {device["deviceID"]: device for device in api("GET", "config/devices")}
    for name, device_id in devices.items():
        wanted = addresses(name)
        if device_id not in known:
            print(f"Adding device {name}")
            device = {"deviceID": device_id, "name": name}
            if wanted:
                device["addresses"] = wanted
            api("POST", "config/devices", device)
            continue
        changes = {}
        if known[device_id]["name"] != name:
            print(f"Renaming device {known[device_id]['name']} to {name}")
            changes["name"] = name
        if wanted and known[device_id].get("addresses") != wanted:
            print(f"Dialing {name} at {wanted[0]} first")
            changes["addresses"] = wanted
        if changes:
            api("PATCH", f"config/devices/{device_id}", changes)


def apply_folders(api, devices: dict[str, str], folders=None) -> None:
    folders = FOLDERS if folders is None else folders
    known = {folder["id"]: folder for folder in api("GET", "config/folders")}
    for folder_id, (path, kind) in folders.items():
        wanted = [device for name, device in devices.items() if shares(name, folder_id)]
        if folder_id not in known:
            if not path.is_dir():  # Proton Drive has not synced it yet: next login
                print(f"Not adding {folder_id} yet: {path} does not exist")
                continue
            print(f"Adding folder {folder_id}")
            api("POST", "config/folders", {
                "id": folder_id,
                "label": folder_id,
                "path": str(path),
                "type": kind,
                "devices": [{"deviceID": device} for device in wanted],
            })
            continue
        # Moved (from ~/cloud/Dropbox): only to a folder that has Syncthing's
        # marker, hence is the synced one.
        if known[folder_id].get("path", str(path)) != str(path) and (path / ".stfolder").is_dir():
            print(f"Moving {folder_id} to {path}")
            api(
                "PATCH",
                f"config/folders/{urllib.parse.quote(folder_id, safe='')}",
                {"path": str(path)},
            )
        # The existing entries are sent back whole: they hold each device's
        # own settings.
        shared = known[folder_id]["devices"]
        present = {device["deviceID"] for device in shared}
        missing = [device for device in wanted if device not in present]
        if missing:
            print(f"Sharing {folder_id} with {len(missing)} more device(s)")
            api(
                "PATCH",
                f"config/folders/{urllib.parse.quote(folder_id, safe='')}",
                {"devices": shared + [{"deviceID": device} for device in missing]},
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
