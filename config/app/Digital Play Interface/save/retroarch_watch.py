"""The Android devices' RetroArch saves, recorded in the saves' history as they arrive (the desktop).

The Android devices play from their own copy of RetroArch's folder, which the desktop's
Syncthing keeps in step with the one in Proton Drive. No Digital Play Interface runs there
to record what they write (save/retroarch.py's record_played()): this does, on the
desktop, as Syncthing brings each file. It waits on Syncthing's events (ItemFinished: a file
written here), asks Syncthing which device made the file's version and adds the change, by
that device, when it was made, to .played/android.json (save/retroarch.py's record()). RetroArch
there writes a save every few seconds while a game runs: a device's changes of a file closer than
SESSION_S are one, its last, as a PC records one a session (the history's older bursts are folded
so too, the next time the file changes).

    python -m save.retroarch_watch    (x86-64-setup-retroarch-watch.service, from the checkout)

When it starts (and Syncthing again after a restart), every save as it is now that an Android
device made is recorded too (catch_up()); a change overwritten while this didn't run is lost.
"""

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from paths import RETROARCH_SAVES
from play.android_playlists import _colon_view
from save.retroarch import _SAVE_EXTENSIONS as SAVE_EXTENSIONS
from save.retroarch import PS2_CARDS, record

log = logging.getLogger("save.retroarch_watch")

FOLDER = "consume#play#digital#app#RetroArch"  # Its Syncthing folder (config/app/Syncthing/syncthing_configure.py)
CONFIG = Path("/home/max/app/Syncthing/config.xml")  # Its API key
SERVER = "http://127.0.0.1:8384"
WRITER = "android"  # Its history file: .played/android.json
WAIT_S = 60  # An event request's longest wait (Syncthing answers as soon as one comes)
RETRY_S = 10  # Syncthing not answering: tried again after
# RetroArch on Android writes a save every few seconds while it plays (its autosave interval):
# a device's changes of a file closer than this are one session, recorded as its last change
SESSION_S = 10 * 60


def wanted(item: str) -> bool:
    """A save file, as save/retroarch.py's find_saves() finds them: in saves/, a save's extension
    or MAME's NVRAM; the PS2 cores' cards (not the cores' settings, shaders, ...)."""
    if item.startswith(f"{PS2_CARDS}/"):
        return item.endswith(".ps2")
    return item.startswith("saves/") and (PurePosixPath(item).suffix.lower() in SAVE_EXTENSIONS
                                          or item.startswith("saves/MAME/mame/nvram/"))


class Syncthing:
    def __init__(self):
        self.key = ElementTree.parse(CONFIG).findtext("gui/apikey") or ""
        self.names: dict[str, str] = {}  # A device's short ID (7 characters) -> its name

    def __call__(self, path: str, timeout: float = 10):
        request = urllib.request.Request(f"{SERVER}/rest/{path}", headers={"X-API-Key": self.key})
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read() or b"null")

    def device(self, short_id: str) -> str | None:
        if short_id not in self.names:
            self.names = {d["deviceID"][:7]: d["name"] for d in self("config/devices")}
        return self.names.get(short_id)

    def own(self) -> str:
        return self("system/status")["myID"][:7]


def arrived(api: Syncthing, item: str, own: str):
    """A file Syncthing wrote here: recorded if its version is an Android device's (its time:
    the file's, the one the device gave it)."""
    real = RETROARCH_SAVES / _colon_view().to_real(item)
    path = real if real.is_file() else RETROARCH_SAVES / item
    info = api(f"db/file?folder={urllib.parse.quote(FOLDER)}&file={urllib.parse.quote(item)}")
    by = ((info or {}).get("global") or {}).get("modifiedBy", "")
    name = api.device(by) if by and by != own else None
    if name is None or not path.is_file():
        return
    when = datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")
    record([(path, name, when)], WRITER, RETROARCH_SAVES, session_s=SESSION_S)
    log.info(f"{item}: {name}, {when}")


def catch_up(api: Syncthing, own: str):
    """Every save as it is now that an Android device made, recorded (a change while this didn't
    run; one known already isn't added again)."""
    view = _colon_view()
    for top in ("saves", PS2_CARDS):
        for path in sorted((RETROARCH_SAVES / top).rglob("*")):
            if path.is_file() and wanted(path.relative_to(RETROARCH_SAVES).as_posix()):
                try:
                    arrived(api, view.to_view(path.relative_to(RETROARCH_SAVES).as_posix()), own)
                except urllib.error.HTTPError as error:
                    if error.code != 404:  # (404: one Syncthing doesn't sync, .stignore)
                        log.warning(f"{path} not recorded: {error}")
                except (OSError, ValueError, urllib.error.URLError) as error:
                    log.warning(f"{path} not recorded: {error}")


def watch():
    since = 0
    api = own = None
    while True:
        try:
            if api is None:
                api = Syncthing()
                own = api.own()
                catch_up(api, own)
            events = api(f"events?since={since}&timeout={WAIT_S}&events=ItemFinished", timeout=WAIT_S + 10)
        except (OSError, ValueError, ElementTree.ParseError, urllib.error.URLError) as error:
            log.debug(f"Syncthing not answering: {error}")
            api, since = None, 0  # Restarted: its events count from 1 again
            time.sleep(RETRY_S)
            continue
        for event in events or ():
            since = max(since, event.get("id", 0))
            data = event.get("data") or {}
            if (data.get("folder") == FOLDER and not data.get("error") and data.get("type") == "file"
                    and data.get("action") == "update" and wanted(data.get("item", ""))):
                try:
                    arrived(api, data["item"], own)
                except (OSError, ValueError, urllib.error.URLError) as error:
                    log.warning(f"{data['item']} not recorded: {error}")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    watch()
