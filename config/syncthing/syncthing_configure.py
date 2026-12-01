#!/usr/bin/python
"""Give Syncthing its devices and shared folders, and its tray icon the connection.

Run at login by x86-64-setup-syncthing-configure.service. Only adds what is
missing and corrects the devices' names and the folders' paths: nothing is removed but the
folders of RETIRED_FOLDERS, so a device or folder added by hand stays. On a fresh install this restores the desktop's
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
TRAY_CONFIG = HOME / "app/Syncthing/.config/syncthingtray.ini"
DEVICES_FILE = (
    HOME / "cloud/Proton Drive/produce/x86-64_setup/secrets/syncthing_devices.json"
)
CLOUD = HOME / "cloud/Proton Drive"
# Folder ID (also its label) -> path, type. The same paths are bound into
# x86-64-setup-syncthing.service.
FOLDERS = {
    "consume#play#digital#RetroArch#saves": (
        CLOUD / "consume/play/digital/RetroArch/saves",
        "sendreceive",
    ),
    "consume#play#digital#RetroArch#states": (
        CLOUD / "consume/play/digital/RetroArch/states",
        "sendreceive",
    ),
    "consume#play#digital#content": (
        CLOUD / "consume#play#digital#content",
        "sendonly",
    ),
    # The Android devices' RetroArch settings: core options, overrides,
    # remaps and shader presets (each one's config directory), the shaders
    # those presets load, and the BIOS files. The desktop only passes them
    # on: its own RetroArch keeps its settings in its app home.
    "consume#play#digital#RetroArch#config": (
        CLOUD / "consume/play/digital/RetroArch/config",
        "sendreceive",
    ),
    "consume#play#digital#RetroArch#shaders": (
        CLOUD / "consume/play/digital/RetroArch/shaders",
        "sendreceive",
    ),
    "consume#play#digital#RetroArch#system": (
        CLOUD / "consume/play/digital/RetroArch/system",
        "sendreceive",
    ),
    # Files dropped for every device go through Clipboard Sync now (Share -> Copy
    # everywhere), not a shared folder.
}
# Folder IDs no longer used: taken out of Syncthing's configuration (their
# files stay). The RetroArch folders were in consume/play/digital/self until
# 2026-11-30; the folders above replace them, on the devices too.
RETIRED_FOLDERS = {
    f"consume#play#digital#self#RetroArch#{name}"
    for name in ("saves", "states", "config", "shaders", "system")
}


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


def apply_folders(api, devices: dict[str, str], folders=None, retired=None) -> None:
    folders = FOLDERS if folders is None else folders
    retired = RETIRED_FOLDERS if retired is None else retired
    known = {folder["id"]: folder for folder in api("GET", "config/folders")}
    # First, so that a folder replacing one at the same path is added alone.
    for folder_id in sorted(retired & known.keys()):
        print(f"Removing retired folder {folder_id}")
        api("DELETE", f"config/folders/{urllib.parse.quote(folder_id, safe='')}")
        del known[folder_id]
    for folder_id, (path, kind) in folders.items():
        wanted = list(devices.values())  # Every device gets every folder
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
        # Moved: only to a folder that has Syncthing's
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
