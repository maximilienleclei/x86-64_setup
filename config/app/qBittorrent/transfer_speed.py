#!/usr/bin/python
"""qBittorrent's speeds follow what this machine's disks are doing.

- While the hard drives' upkeep works (x86-64-setup-hard-drive-upkeep.service, config/system/hard_drive_upkeep/),
  or while Jellyfin plays something (not paused): nothing moves, so the repair or the film has the hard drive
  to itself (1 KB/s each way: qBittorrent reads 0 as no limit). A download waits and goes on afterwards; the
  Digital Play Interface never takes a download that gets nothing for a failed one.
- Otherwise: uploads at most 8 MB/s (a hard drive seeding at that is mostly idle; past it, the head jumps
  from torrent to torrent for little more to the swarms), downloads unlimited.

Looked at every 30 s; the limits are set only when the situation changes, so a change made by hand
meanwhile stays until the next one, and when qBittorrent starts (each run is a new login). Stopped, it
gives the usual speeds back. Run by x86-64-setup-qbittorrent-speed.service in the user's session; with no
Jellyfin on this machine (its key missing), only the upkeep counts.
"""

import json
import logging
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

QBITTORRENT = "http://127.0.0.1:8085"
QBITTORRENT_PASSWORD = Path("/run/user/1000/x86-64-setup-qbittorrent")  # Its current run's (forwarded_port.py)
UPKEEP = "x86-64-setup-hard-drive-upkeep.service"
JELLYFIN = "http://127.0.0.1:8096"  # Plus its Base URL (as config/app/Jellyfin/jellyfin_mirror.py's server_url())
JELLYFIN_CONFIG = Path("/home/max/app/Jellyfin/.config/jellyfin/network.xml")
JELLYFIN_KEY = Path("/home/max/app/Jellyfin/mirror/api_key")  # The mirror's (jellyfin_mirror.py)
INTERVAL = 30

QUIET = {"up_limit": 1024, "dl_limit": 1024}           # Bytes/s: nothing (qBittorrent's 0 is no limit)
USUAL = {"up_limit": 8_000_000, "dl_limit": 0}

log = logging.getLogger("transfer_speed")


def upkeep_running() -> bool:
    """A oneshot service: "activating" for as long as it runs, never "active"."""
    state = subprocess.run(["systemctl", "is-active", UPKEEP], capture_output=True, text=True).stdout.strip()
    return state in ("activating", "active", "deactivating")


def _jellyfin_url() -> str:
    try:
        base = ElementTree.parse(JELLYFIN_CONFIG).findtext("BaseUrl") or ""
    except (OSError, ElementTree.ParseError):
        base = ""
    base = base.strip().strip("/")
    return f"{JELLYFIN}/{base}" if base else JELLYFIN


def playing(sessions: list[dict]) -> bool:
    """Some session plays something, not paused."""
    return any(s.get("NowPlayingItem") and not (s.get("PlayState") or {}).get("IsPaused") for s in sessions)


def jellyfin_playing() -> bool:
    """Jellyfin plays something (False: no Jellyfin here, or it doesn't answer)."""
    try:
        key = JELLYFIN_KEY.read_text().strip()
    except OSError:
        return False
    request = urllib.request.Request(f"{_jellyfin_url()}/Sessions",
                                     headers={"Authorization": f'MediaBrowser Token="{key}"'})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return playing(json.loads(response.read()))
    except (OSError, ValueError):
        return False


def wanted() -> dict:
    return QUIET if upkeep_running() or jellyfin_playing() else USUAL


class QBittorrent:
    """Logged in once per run of qBittorrent (repeated refused logins get 127.0.0.1 banned). qBittorrent keeps
    only its newest logins (15): one unused for hours may be gone, so a refused request (403) logs in once
    more and is sent again."""

    def __init__(self, password: str):
        self.password = password
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
        self._request("auth/login", username="admin", password=password)

    def _request(self, route: str, **fields) -> str:
        data = urllib.parse.urlencode(fields).encode() if fields else None
        request = urllib.request.Request(f"{QBITTORRENT}/api/v2/{route}", data, {"Referer": QBITTORRENT})
        with self.opener.open(request, timeout=30) as response:
            return response.read().decode()

    def call(self, route: str, **fields) -> str:
        try:
            return self._request(route, **fields)
        except urllib.error.HTTPError as error:
            if error.code != 403:
                raise
            self._request("auth/login", username="admin", password=self.password)
            return self._request(route, **fields)

    def set_limits(self, limits: dict):
        self.call("app/setPreferences", json=json.dumps(limits))


class Follower:
    """Sets the limits when the situation changes, or for a new run of qBittorrent."""

    def __init__(self, connect=None):
        self.connect = connect or _connect
        self.client = None
        self.applied = None

    def step(self, limits: dict):
        password = _password()
        if password is None:  # qBittorrent isn't running
            self.client, self.applied = None, None
            return
        if self.client is None or self.client.password != password:  # A new run: set again
            try:
                self.client = self.connect(password)
            except (OSError, urllib.error.URLError):
                self.client = None
                return
            self.applied = None
        if limits == self.applied:
            return
        try:
            self.client.set_limits(limits)
        except (OSError, urllib.error.URLError) as e:
            log.warning(f"qBittorrent didn't take the limits: {e}")
            self.client = None
            return
        log.info("nothing moves (the hard drives' upkeep, or Jellyfin playing)" if limits == QUIET
                 else "usual speeds: 8 MB/s up, downloads unlimited")
        self.applied = limits


def _password() -> str | None:
    try:
        return QBITTORRENT_PASSWORD.read_text().strip() or None
    except OSError:
        return None


def _connect(password: str) -> QBittorrent:
    return QBittorrent(password)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    follower = Follower()

    def stop(*_):
        if follower.applied == QUIET:
            follower.step(USUAL)
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    while True:
        follower.step(wanted())
        time.sleep(INTERVAL)


if __name__ == "__main__":
    sys.exit(main())
