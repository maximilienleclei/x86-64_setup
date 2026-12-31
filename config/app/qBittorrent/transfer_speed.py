#!/usr/bin/python
"""qBittorrent's speeds follow what this machine's disks are doing.

- While the hard drives' upkeep works (x86-64-setup-hard-drive-upkeep.service, config/system/hard_drive_upkeep/),
  or while Jellyfin plays something (not paused): nothing moves, so the repair or the film has the hard drive
  to itself (1 KB/s each way: qBittorrent reads 0 as no limit). A download waits and goes on afterwards; the
  Digital Play Interface never takes a download that gets nothing for a failed one.
- Otherwise: uploads at most 8 MB/s (a hard drive seeding at that is mostly idle; past it, the head jumps
  from torrent to torrent for little more to the swarms), downloads unlimited.

Nothing is looked at on a timer; what changes the situation says so:
- the upkeep: systemd's PropertiesChanged of its unit's ActiveState (system bus), read once at the start;
- Jellyfin: its Webhook plugin posts each playback's start, progress (every few seconds while it plays) and
  stop to PLAYBACK_PORT (the entry the Jellyfin mirror sets up, config/app/Jellyfin/jellyfin_mirror.py).
  A device that plays counts until STALE without a post about it: then Jellyfin's sessions are asked once
  (a client gone without a stop). Jellyfin stopped (its user unit's ActiveState): nothing plays. Its
  sessions are asked once at the start too; with no Jellyfin on this machine (its key missing), only the
  upkeep counts;
- qBittorrent started (each run is a new login): inotify on its password file and its log's "WebUI: Now
  listening" line.
The limits are set only when the situation changes, so a change made by hand meanwhile stays until the
next one, and when qBittorrent starts. Stopped, it gives the usual speeds back. Run by
x86-64-setup-qbittorrent-speed.service in the user's session.
"""

import json
import logging
import signal
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.etree import ElementTree

from gi.repository import Gio, GLib

QBITTORRENT = "http://127.0.0.1:8085"
QBITTORRENT_PASSWORD = Path("/run/user/1000/x86-64-setup-qbittorrent")  # Its current run's (forwarded_port.py)
QBITTORRENT_LOG = Path("/home/max/app/qBittorrent/.local/share/qBittorrent/logs/qbittorrent.log")  # FileLogger\Path
LISTENING = "WebUI: Now listening"  # qBittorrent's log line once its web interface takes logins
UPKEEP = "x86-64-setup-hard-drive-upkeep.service"
JELLYFIN_UNIT = "jellyfin.service"  # A user unit
JELLYFIN = "http://127.0.0.1:8096"  # Plus its Base URL (as config/app/Jellyfin/jellyfin_mirror.py's server_url())
JELLYFIN_CONFIG = Path("/home/max/app/Jellyfin/.config/jellyfin/network.xml")
JELLYFIN_KEY = Path("/home/max/app/Jellyfin/mirror/api_key")  # The mirror's (jellyfin_mirror.py)
PLAYBACK_PORT = 47129  # On 127.0.0.1: the Webhook plugin's playback posts (jellyfin_mirror.py's PLAYBACK_WEBHOOK)
PLAYBACK = ("PlaybackStart", "PlaybackProgress", "PlaybackStop")
STALE = 120  # Seconds a device counts as playing after its last post (clients report every few seconds)

QUIET = {"up_limit": 1024, "dl_limit": 1024}           # Bytes/s: nothing (qBittorrent's 0 is no limit)
USUAL = {"up_limit": 8_000_000, "dl_limit": 0}

SYSTEMD = "org.freedesktop.systemd1"
UNIT_INTERFACE = "org.freedesktop.systemd1.Unit"

log = logging.getLogger("transfer_speed")


def upkeep_running(state: str) -> bool:
    """A oneshot service: "activating" for as long as it runs, never "active"."""
    return state in ("activating", "active", "deactivating")


def unit_path(name: str) -> str:
    """systemd's D-Bus object of a unit: each byte but [A-Za-z0-9] (and a leading digit) as _xx."""
    escaped = "".join(c if c.isascii() and (c.isalpha() or (c.isdigit() and i)) else f"_{ord(c):02x}"
                      for i, c in enumerate(name))
    return f"/org/freedesktop/systemd1/unit/{escaped}"


def _jellyfin_url() -> str:
    try:
        base = ElementTree.parse(JELLYFIN_CONFIG).findtext("BaseUrl") or ""
    except (OSError, ElementTree.ParseError):
        base = ""
    base = base.strip().strip("/")
    return f"{JELLYFIN}/{base}" if base else JELLYFIN


def device(entry: dict) -> str:
    """A session's device, as both a webhook post and /Sessions name it."""
    return entry.get("DeviceId") or entry.get("Id") or "?"


def playing(sessions: list[dict]) -> set[str]:
    """The devices that play something, not paused."""
    return {device(s) for s in sessions if s.get("NowPlayingItem") and not (s.get("PlayState") or {}).get("IsPaused")}


def jellyfin_playing() -> set[str]:
    """The devices Jellyfin plays on (none: no Jellyfin here, or it doesn't answer)."""
    try:
        key = JELLYFIN_KEY.read_text().strip()
    except OSError:
        return set()
    request = urllib.request.Request(f"{_jellyfin_url()}/Sessions",
                                     headers={"Authorization": f'MediaBrowser Token="{key}"'})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return playing(json.loads(response.read()))
    except (OSError, ValueError):
        return set()


class Playback:
    """What Jellyfin plays, as its webhook tells: each device playing (not paused), until when that holds
    without another post."""

    def __init__(self):
        self.until: dict[str, float] = {}

    def post(self, payload: dict, now: float) -> None:
        kind = payload.get("NotificationType")
        if kind not in PLAYBACK:
            return
        if kind != "PlaybackStop" and not payload.get("IsPaused"):
            self.until[device(payload)] = now + STALE
        else:
            self.until.pop(device(payload), None)

    def found(self, devices: set[str], now: float) -> None:
        """What Jellyfin's sessions say, in place of what the posts said."""
        self.until = dict.fromkeys(devices, now + STALE)

    def deadline(self) -> float | None:
        return min(self.until.values(), default=None)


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
            except (OSError, urllib.error.URLError):  # Not listening yet: its log will say when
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


class LogTail:
    """qBittorrent's log, read from where it was left: True when its web interface started listening."""

    def __init__(self, path: Path):
        self.path = path
        self.file, self.offset = self._identity(), self._size()

    def _identity(self) -> int | None:
        try:
            return self.path.stat().st_ino
        except OSError:
            return None

    def _size(self) -> int:
        try:
            return self.path.stat().st_size
        except OSError:
            return 0

    def listening(self) -> bool:
        if self._identity() != self.file:  # A new file (the old one kept as .bak)
            self.file, self.offset = self._identity(), 0
        try:
            with open(self.path, "rb") as file:
                file.seek(self.offset)
                text = file.read()
        except OSError:
            return False
        self.offset += len(text)
        return LISTENING.encode() in text


class Speed:
    """The situation (the upkeep, Jellyfin's playback) and the limits it wants, set through the Follower."""

    def __init__(self, follower: Follower):
        self.follower = follower
        self.upkeep = False
        self.playback = Playback()
        self.timer = None  # The GLib source that asks Jellyfin at the playback's deadline

    def wanted(self) -> dict:
        return QUIET if self.upkeep or self.playback.until else USUAL

    def update(self) -> None:
        self.follower.step(self.wanted())
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None
        deadline = self.playback.deadline()
        if deadline is not None:
            self.timer = GLib.timeout_add(max(0, int((deadline - time.monotonic()) * 1000)) + 1000, self.stale)

    def stale(self) -> bool:
        """A device without a post for STALE: Jellyfin's sessions say what plays."""
        self.timer = None
        self.playback.found(jellyfin_playing(), time.monotonic())
        self.update()
        return GLib.SOURCE_REMOVE

    def upkeep_state(self, state: str) -> None:
        self.upkeep = upkeep_running(state)
        self.update()

    def jellyfin_state(self, state: str) -> None:
        if state != "active":  # Stopped or starting again: no session left
            self.playback.until.clear()
        self.update()

    def post(self, payload: dict) -> bool:
        self.playback.post(payload, time.monotonic())
        self.update()
        return GLib.SOURCE_REMOVE


def serve_playback(speed: Speed, port: int = PLAYBACK_PORT) -> ThreadingHTTPServer:
    """The Webhook plugin's posts, handed to the main loop."""

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.send_response(204)
            self.end_headers()
            try:
                payload = json.loads(body)
            except ValueError:
                return
            if isinstance(payload, dict):
                GLib.idle_add(speed.post, payload)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def follow_unit(bus: Gio.DBusConnection, unit: str, changed) -> None:
    """changed(ActiveState) now and at each of its changes. Subscribe: systemd sends its units' signals
    only while someone asked for them."""
    path = unit_path(unit)

    def on_signal(_bus, _sender, _path, _interface, _signal, parameters):
        interface, properties, _invalidated = parameters.unpack()
        if interface == UNIT_INTERFACE and "ActiveState" in properties:
            changed(properties["ActiveState"])
    bus.signal_subscribe(SYSTEMD, "org.freedesktop.DBus.Properties", "PropertiesChanged", path, None,
                         Gio.DBusSignalFlags.NONE, on_signal)
    bus.call_sync(SYSTEMD, "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager", "Subscribe",
                  None, None, Gio.DBusCallFlags.NONE, -1)
    try:
        state = bus.call_sync(SYSTEMD, path, "org.freedesktop.DBus.Properties", "Get",
                              GLib.Variant("(ss)", (UNIT_INTERFACE, "ActiveState")), GLib.VariantType("(v)"),
                              Gio.DBusCallFlags.NONE, -1).unpack()[0]
    except GLib.Error:
        state = "inactive"
    changed(state)


def follow_qbittorrent(speed: Speed) -> list[Gio.FileMonitor]:
    """A new password (qBittorrent about to start), its log saying it listens: logged in and set again."""
    tail = LogTail(QBITTORRENT_LOG)
    QBITTORRENT_LOG.parent.mkdir(parents=True, exist_ok=True)  # Watched where it will be (GLib polls a missing folder)

    def password(*_):
        speed.update()

    def logged(_monitor, _file, _other, event):
        if event in (Gio.FileMonitorEvent.CHANGED, Gio.FileMonitorEvent.CHANGES_DONE_HINT,
                     Gio.FileMonitorEvent.CREATED) and tail.listening():
            speed.update()
    monitors = [Gio.File.new_for_path(str(QBITTORRENT_PASSWORD)).monitor_file(Gio.FileMonitorFlags.NONE, None),
                Gio.File.new_for_path(str(QBITTORRENT_LOG)).monitor_file(Gio.FileMonitorFlags.NONE, None)]
    monitors[0].connect("changed", password)
    monitors[1].connect("changed", logged)
    return monitors


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    speed = Speed(Follower())
    loop = GLib.MainLoop()

    def stop():
        if speed.follower.applied == QUIET:
            speed.follower.step(USUAL)
        loop.quit()
        return GLib.SOURCE_REMOVE
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, stop)
    speed.playback.found(jellyfin_playing(), time.monotonic())
    serve_playback(speed)
    monitors = follow_qbittorrent(speed)  # Kept: a monitor let go stops
    follow_unit(Gio.bus_get_sync(Gio.BusType.SYSTEM), UPKEEP, speed.upkeep_state)
    follow_unit(Gio.bus_get_sync(Gio.BusType.SESSION), JELLYFIN_UNIT, speed.jellyfin_state)
    loop.run()
    del monitors
    return 0


if __name__ == "__main__":
    sys.exit(main())
