#!/usr/bin/env python3
"""Clipboard Sync's hub: one clipboard for the desktop, the phones and the other
computers (Legion, MacBook, Deck: `x86-64-setup-clipboard-sync client`).

Copy text, formatted text, an image or files on any of them, paste on all.
The Clipboard Sync app (AArch64_setup, `Clipboard Sync/`) is the phone side; this is the
desktop side, and the only place a copy is kept.

- The desktop clipboard is watched (wl-paste --watch); each new copy becomes
  the current clip.
- A device posts its copies (/clip) and waits for new clips (/wait/<device>),
  which it downloads (/item/<id>/<n>) and writes to its own clipboard. A clip
  from a device is also put on the desktop clipboard.
- Android lets an app read the clipboard only from the front, and tells a
  background app nothing: Clipboard Sync in the Pixel's Owner profile reads the
  system log, which says when a profile copied, and posts it (/copied/<its
  name>, the body the profile's number; 0 is the device itself); the
  profile's /wait then answers "read". The phone can't pass it on itself:
  apps of different profiles can't reach each other.
- That log watcher says it runs every 5 minutes (/watching/<its name>). A
  Pixel profile asks after it with each wait (/wait/<device>?watcher=phone-0,
  answered in the X-Watcher header, on or off) and shows a notification while
  it is off: a restart of Android kills it, and only Owner on screen starts it
  again.
- A device writing a clip it received is a copy too for Android. Its notices
  are dropped from the moment the clip is handed to it until 1.5 s after it
  comes back waiting (it waits again only once the clip is written).
- A device that has just started (a Pixel profile coming back: Android
  empties a stopped profile's clipboard) gets the current clip once, even
  its own copy (/wait/<device>?start=1).
- A clip is replaced with a single space 10 minutes later (files: 1 hour),
  everywhere, so a copy (a password) does not linger.

Reached from the internet (the router forwards port 1765, as 8443 for
Headscale): a phone behind Proton VPN, whose lockdown keeps it from the home
network, comes back to the home address through Proton; one on Tailscale can
also use the tailnet address. So anyone can try the port, and every other app
of a profile can reach it too. Hence:

- HTTPS with the hub's own certificate, which the app pins.
- Each device has its own client certificate (config/app/Clipboard Sync/
  clipboard_sync_device_cert.sh), named after the device, and a connection
  without one is refused in the TLS handshake, before this code sees it. A
  certificate is accepted only while its name is in DEVICES, one per line,
  which clipboard_sync_device_cert.sh adds it to: deleting a lost device's line
  revokes it, from the next request on. No list, no one.
- A device waits, posts and notifies only under its own name.
- The token, derived from a key shared with the app, is checked too.
- TLS 1.3 only. Its key exchange is logged once per device and run
  ("s9: key exchange X25519MLKEM768"): X25519MLKEM768 resists a future
  quantum computer decrypting a recording of today's traffic, a plain X25519
  does not. Which one is used is up to the device's TLS library.
"""

import hashlib
import hmac
import http.client
import json
import mimetypes
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KEY_PATH = "/etc/x86-64-setup/clipboard_push.key"
TLS_CERT = "/etc/x86-64-setup/clipboard_sync_tls.crt"
TLS_KEY = "/etc/x86-64-setup/clipboard_sync_tls.key"
CA_CERT = "/etc/x86-64-setup/clipboard_sync_ca.crt"
# The other computers' own certificate (client mode).
DEVICE_CERT = "/etc/x86-64-setup/clipboard_sync_device.crt"
DEVICE_KEY = "/etc/x86-64-setup/clipboard_sync_device.key"
CLIENT_HOSTS = ("100.64.0.1", "headscale.maximilien.leclei.net")
DEVICES = Path.home() / "app/Clipboard Sync/devices"
ADDRESS = ("0.0.0.0", 1765)
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "x86-64-setup-clipboard-sync"
MAX_BYTES = 1 << 30
CLEAR_S = {"files": 3600}
CLEAR_DEFAULT_S = 600
CLEARED = " "
# A device writing a clip it received makes its log say it copied: that notice
# is its own write, not a copy, for this long after it comes back waiting. Over
# Proton VPN the notice can arrive seconds late (2.2 s and 4.3 s, seen on the
# tablet); read for it, the reader comes to the front, and Brave turns a
# full-screen video into picture-in-picture. A copy there this soon after a
# clip arrived is missed, the lesser harm.
ECHO_S = 8.0
# Android logs each copy twice: one read.
REPEAT_S = 1.5
NOTICE_S = 3.0
WAIT_S = 50.0
# A device's log watcher (the Pixel's is in Owner, and notices every profile's
# copies) says it is running every WATCHER_EVERY_S; silent for WATCHER_S, it is
# gone (a restart of Android kills it, and only Owner on screen starts it
# again), and the profiles that ask about it show a notification.
WATCHER_EVERY_S = 300
WATCHER_S = 2.5 * WATCHER_EVERY_S
KEEP_CLIPS = 3
IMAGE_TYPES = ("image/gif", "image/png", "image/jpeg", "image/webp")
DESKTOP = "desktop"


def token(key: bytes) -> str:
    """What Clipboard Sync sends with every request (Config.triggerToken)."""
    return hmac.new(key, b"trigger\n", hashlib.sha256).hexdigest()


@dataclass
class Item:
    name: str
    type: str
    path: Path

    @property
    def size(self) -> int:
        return self.path.stat().st_size


@dataclass
class Clip:
    id: int
    origin: str
    kind: str  # text, html (html then plain), image, files
    items: list[Item]
    owned: bool = True  # items in CACHE (else the desktop's own files)

    def meta(self) -> dict:
        return {
            "id": self.id,
            "origin": self.origin,
            "kind": self.kind,
            "items": [{"name": i.name, "type": i.type, "size": i.size} for i in self.items],
        }


@dataclass
class Device:
    notice: float = 0.0  # when its profile last copied
    busy_since: float | None = None  # handed a clip, not back waiting yet
    back: float = 0.0  # when it last came back waiting
    asked: float = 0.0  # when it was last asked to read


def safe_name(name: str) -> str:
    name = os.path.basename(name or "").strip().lstrip(".")
    return re.sub(r"[\x00-\x1f/\\]", "_", name)[:200] or "file"


def current_devices(path: Path = DEVICES) -> set[str]:
    """The devices still allowed; none (everyone refused) if unknown."""
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return set()
    return {line.strip() for line in lines if line.strip() and not line.startswith("#")}


# TLS key exchange groups by their IANA number (the ones a device may pick).
GROUPS = {0x001D: "X25519", 0x0017: "secp256r1", 0x0018: "secp384r1",
          0x11EC: "X25519MLKEM768", 0x11EB: "SecP256r1MLKEM768", 0x0201: "MLKEM768"}


def server_hello_group(message: bytes) -> str | None:
    """The key exchange group a TLS 1.3 ServerHello (with its 4-byte
    handshake header) names in its key_share extension."""
    try:
        at = 4 + 2 + 32  # header, legacy version, random
        at += 1 + message[at]  # session ID
        at += 2 + 1  # cipher suite, compression
        end = at + 2 + int.from_bytes(message[at:at + 2])
        at += 2
        while at + 4 <= end:
            kind, length = int.from_bytes(message[at:at + 2]), int.from_bytes(message[at + 2:at + 4])
            if kind == 0x0033 and length >= 2:  # key_share
                number = int.from_bytes(message[at + 4:at + 6])
                return GROUPS.get(number, f"0x{number:04x}")
            at += 4 + length
    except IndexError:
        pass
    return None


def record_group(conn, direction, version, content_type, message_type, data) -> None:
    """SSLContext message callback: keep the group on the connection."""
    if direction == "write" and message_type == ssl._TLSMessageType.SERVER_HELLO:
        conn.key_exchange = server_hello_group(data)


def certificate_name(certificate: dict | None) -> str | None:
    """The common name of a verified client certificate."""
    for rdn in (certificate or {}).get("subject", ()):
        for key, value in rdn:
            if key == "commonName":
                return value
    return None


def classify(types: list[str], uri_list: str | None) -> str | None:
    """Which kind of clip the desktop clipboard holds, from its MIME types."""
    if uri_list is not None:
        uris = [u for u in uri_list.splitlines() if u and not u.startswith("#")]
        if uris and all(u.startswith("file://") for u in uris):
            return "files"
    if any(t == "text/plain" or t.startswith("text/plain;") for t in types):
        return "html" if "text/html" in types else "text"
    if any(t in IMAGE_TYPES for t in types):
        return "image"
    return None


def file_list(uri_list: str) -> bytes:
    """The files of a text/uri-list, however it is written down."""
    uris = [u.strip() for u in uri_list.splitlines() if u.strip() and not u.startswith("#")]
    return "\n".join(urllib.parse.unquote(urllib.parse.urlparse(u).path) for u in uris).encode()


def digest(kind: str, data: bytes) -> str:
    return hashlib.sha256(kind.encode() + b"\0" + data).hexdigest()


class Hub:
    def __init__(self, cache: Path, desktop: bool = True) -> None:
        self.cache = cache
        self.clipboard = Clipboard() if desktop else None  # None in tests
        self.lock = threading.Condition()
        self.clips: dict[int, Clip] = {}
        self.current: Clip | None = None
        self.devices: dict[str, Device] = {}
        self.watchers: dict[str, float] = {}  # when each log watcher last said it runs
        self.started = time.monotonic()
        self._last_id = 0

    # --- clips ---------------------------------------------------------

    def new_dir(self) -> tuple[int, Path]:
        with self.lock:
            self._last_id = max(self._last_id + 1, int(time.time() * 1000))
            clip_id = self._last_id
        path = self.cache / str(clip_id)
        path.mkdir(parents=True, exist_ok=True)
        return clip_id, path

    def publish(self, clip: Clip) -> None:
        with self.lock:
            self.clips[clip.id] = clip
            self.current = clip
            # Once cleared, nothing older is kept: only the clear remains.
            for old in sorted(self.clips)[:-kept(clip)]:
                gone = self.clips.pop(old)
                if gone.owned:
                    shutil.rmtree(self.cache / str(old), ignore_errors=True)
            self.lock.notify_all()
        if clip.origin != DESKTOP and self.clipboard is not None:
            self.clipboard.write(clip)
        if not is_cleared(clip):
            delay = CLEAR_S.get(clip.kind, CLEAR_DEFAULT_S)
            timer = threading.Timer(delay, self.clear, args=(clip.id,))
            timer.daemon = True
            timer.start()

    def publish_text(self, origin: str, text: str) -> Clip:
        clip_id, path = self.new_dir()
        (path / "0").write_text(text)
        clip = Clip(clip_id, origin, "text", [Item("clip.txt", "text/plain", path / "0")])
        self.publish(clip)
        return clip

    def clear(self, clip_id: int) -> None:
        with self.lock:
            if self.current is None or self.current.id != clip_id:
                return
        self.publish_text("clear", CLEARED)

    # --- devices -------------------------------------------------------

    def device(self, name: str) -> Device:
        return self.devices.setdefault(name, Device())

    def copied(self, sender: str, profile: int, now: float | None = None) -> None:
        """A device's log watcher: its profile N copied (or wrote what it
        received). Profile 0 is the sender itself; on the Pixel, profile N
        is phone-N."""
        now = time.monotonic() if now is None else now
        with self.lock:
            device = self.device(sender if profile == 0 else f"phone-{profile}")
            if (
                device.busy_since is not None
                or now - device.back < ECHO_S
                or now - device.asked < REPEAT_S
            ):
                return
            device.notice = now
            self.lock.notify_all()

    def watcher_runs(self, name: str, now: float | None = None) -> None:
        """Device name's log watcher said it is running."""
        with self.lock:
            self.watchers[name] = time.monotonic() if now is None else now

    def watcher_on(self, name: str, now: float | None = None) -> bool:
        """Whether device name's log watcher ran lately. Not yet heard from
        since the hub started counts from the start: it says so within
        WATCHER_EVERY_S."""
        now = time.monotonic() if now is None else now
        with self.lock:
            return now - self.watchers.get(name, self.started) < WATCHER_S

    def wait(self, name: str, after: int, timeout: float, start: bool = False) -> dict | None:
        """The next thing for a device: {"read": true}, a clip, or None.

        start: the device has just started (on the Pixel, its profile was
        stopped, and Android empties a stopped profile's clipboard), so the
        current clip is handed to it once even if it sent it or already had it.
        """
        deadline = time.monotonic() + timeout
        with self.lock:
            device = self.device(name)
            if device.busy_since is not None:
                device.busy_since = None
                device.back = time.monotonic()
            while True:
                now = time.monotonic()
                if device.notice and now - device.notice <= NOTICE_S:
                    device.notice = 0.0
                    device.asked = now
                    return {"read": True}
                device.notice = 0.0
                clip = self.current
                again, start = start and clip is not None and not is_cleared(clip), False
                if clip is not None and (again or clip.id > after and clip.origin != name):
                    device.busy_since = now
                    return clip.meta()
                left = deadline - now
                if left <= 0:
                    return None
                self.lock.wait(left)

    def item(self, clip_id: int, index: int) -> Item | None:
        with self.lock:
            clip = self.clips.get(clip_id)
        if clip is None or not 0 <= index < len(clip.items):
            return None
        return clip.items[index]

    # --- the desktop clipboard -----------------------------------------

    def desktop_changed(self) -> None:
        clip = self.clipboard.read(DESKTOP, self.new_dir)
        if clip is not None:
            self.publish(clip)

    def watch_desktop(self) -> None:
        self.clipboard.watch(self.desktop_changed)


class Clipboard:
    """This computer's clipboard (Wayland): its copies as clips, and clips
    written to it. The change a write causes is recognised and ignored."""

    # Plasma's clipboard manager may offer what was written again, in its own
    # words (a file list, an image re-encoded): a change this soon after a
    # write is that write.
    SETTLE_S = 2.0

    def __init__(self) -> None:
        self.written: str | None = None
        self.written_at = float("-inf")

    def write(self, clip: Clip) -> None:
        self.written_at = time.monotonic()
        item = clip.items[-1] if clip.kind == "html" else clip.items[0]
        if clip.kind in ("text", "html"):
            # wl-copy offers one type: formatted text arrives plain here.
            data = item.path.read_bytes()
            self.written = digest("text", data)
            command = ["wl-copy"]
        elif clip.kind == "image":
            # As PNG: Chromium-based apps (WhatsApp, Discord, Brave...) paste
            # no other image type. A GIF arrives still (as a .gif file, WhatsApp
            # didn't animate it either).
            item = Item(item.name, "image/png", as_png(item.path))
            data = item.path.read_bytes()
            self.written = digest("image", data)
            command = ["wl-copy", "--type", "image/png"]
        else:
            data = "".join(f"{i.path.as_uri()}\r\n" for i in clip.items).encode()
            self.written = digest("files", file_list(data.decode()))
            _copy(["wl-copy", "--type", "text/uri-list"], data)
            return
        _copy(command, item.path.read_bytes())

    def read(self, origin: str, new_dir: Callable[[], tuple[int, Path]]) -> Clip | None:
        """The new copy as a clip (its files in new_dir()), or None: nothing
        usable, or what write() just put there."""
        types = _paste("--list-types").decode(errors="replace").split()
        uri_list = _paste("--type", "text/uri-list").decode(errors="replace") if "text/uri-list" in types else None
        kind = classify(types, uri_list)
        if kind is None or time.monotonic() - self.written_at < self.SETTLE_S:
            return None
        if kind == "files":
            data = file_list(uri_list)
            paths = [Path(urllib.parse.unquote(urllib.parse.urlparse(u).path))
                     for u in uri_list.splitlines() if u.startswith("file://")]
            paths = [p for p in paths if p.is_file()]
            if not paths or sum(p.stat().st_size for p in paths) > MAX_BYTES:
                return None
        elif kind == "image":
            mime = next(t for t in IMAGE_TYPES if t in types)
            data = _paste("--type", mime)
        else:
            data = _paste("--no-newline", "--type", "text")
            if not data:
                return None
        if digest("text" if kind == "html" else kind, data) == self.written:
            return None
        self.written = None
        clip_id, path = new_dir()
        if kind == "files":
            path.rmdir()  # served from where they are
            items = [Item(p.name, _guess_type(p), p) for p in paths]
            return Clip(clip_id, origin, "files", items, owned=False)
        if kind == "image":
            (path / "0").write_bytes(data)
            items = [Item("clip" + _extension(mime), mime, path / "0")]
        elif kind == "html":
            (path / "0").write_bytes(_paste("--type", "text/html"))
            (path / "1").write_bytes(data)
            items = [Item("clip.html", "text/html", path / "0"),
                     Item("clip.txt", "text/plain", path / "1")]
        else:
            (path / "0").write_bytes(data)
            items = [Item("clip.txt", "text/plain", path / "0")]
        return Clip(clip_id, origin, kind, items)

    def watch(self, changed: Callable[[], None]) -> None:
        # wc reads the new clipboard (wl-paste writes it to the command) and
        # prints one line per change.
        watcher = subprocess.Popen(
            ["wl-paste", "--watch", "wc", "-c"], stdout=subprocess.PIPE, text=True
        )
        for _ in watcher.stdout:
            try:
                changed()
            except Exception as error:  # noqa: BLE001 (one bad copy: keep watching)
                print(f"clipboard: {error!r}", flush=True)
        raise SystemExit("wl-paste --watch ended")


def is_cleared(clip: Clip) -> bool:
    """The clear: what replaces a clip once its time is up."""
    return clip.kind == "text" and clip.items[0].path.read_bytes() == CLEARED.encode()


def kept(clip: Clip) -> int:
    """How many clips to keep, this one included."""
    return 1 if is_cleared(clip) else KEEP_CLIPS


def _copy(command: list[str], data: bytes) -> None:
    """Run wl-copy; say why if it fails. Its errors go to a file, not a pipe:
    the copy it leaves running would hold a pipe open, and the wait with it."""
    with tempfile.TemporaryFile() as errors:
        result = subprocess.run(command, input=data, stdout=subprocess.DEVNULL, stderr=errors, check=False)
        if result.returncode:
            errors.seek(0)
            print(f"clipboard: wl-copy failed: {errors.read().decode(errors='replace').strip()}", flush=True)


def as_png(path: Path) -> Path:
    """The image as PNG (ffmpeg), next to it; itself if it already is one."""
    with open(path, "rb") as file:
        if file.read(8) == b"\x89PNG\r\n\x1a\n":
            return path
    png = path.with_name(path.name + ".png")
    subprocess.run(
        ["ffmpeg", "-loglevel", "error", "-y", "-i", str(path), "-frames:v", "1", str(png)],
        check=False,
    )
    return png if png.is_file() else path


def _paste(*args: str) -> bytes:
    return subprocess.run(["wl-paste", *args], capture_output=True, check=False).stdout


def _extension(mime: str) -> str:
    return {"image/gif": ".gif", "image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}[mime]


def _guess_type(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: object, client_address: tuple) -> None:
        # Mostly refused handshakes (no or a wrong certificate): one line.
        error = sys.exc_info()[1]
        print(f"{client_address[0]}: {type(error).__name__}: {error}", flush=True)


class Handler(BaseHTTPRequestHandler):
    hub: Hub
    token = ""
    logged_groups: set[tuple[str, str | None]] = set()

    def log_group(self, device: str) -> None:
        """Say once per device and group which key exchange it uses."""
        group = getattr(self.connection, "key_exchange", None)
        if (device, group) not in self.logged_groups:
            self.logged_groups.add((device, group))
            print(f"{device}: key exchange {group or 'unknown'}", flush=True)

    def authorized(self, name: str | None = None) -> bool:
        """A current device, with the token, acting under its own name."""
        device = certificate_name(self.connection.getpeercert())
        if (
            device is not None
            and device in current_devices()
            and (name is None or name == device)
            and hmac.compare_digest(self.headers.get("X-Clip-Token", ""), self.token)
        ):
            self.log_group(device)
            return True
        self.send_error(403)
        return False

    def reply(self, code: int, body: bytes = b"", content_type: str = "application/json",
              headers: dict[str, str] | None = None) -> None:
        self.send_response(code)
        for header, value in (headers or {}).items():
            self.send_header(header, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802 (http.server's naming)
        url = urllib.parse.urlparse(self.path)
        match = re.fullmatch(r"/wait/([\w-]+)", url.path)
        if not self.authorized(match.group(1) if match else None):
            return
        if match:
            query = urllib.parse.parse_qs(url.query)
            after = int(query.get("after", ["0"])[0])
            start = query.get("start", ["0"])[0] == "1"
            answer = self.hub.wait(match.group(1), after, WAIT_S, start)
            # A Pixel profile asks after Owner's log watcher, which notices its copies.
            watcher = query.get("watcher", [""])[0]
            headers = {}
            if re.fullmatch(r"[\w-]+", watcher):
                headers["X-Watcher"] = "on" if self.hub.watcher_on(watcher) else "off"
            if answer is None:
                self.reply(204, headers=headers)
            else:
                self.reply(200, json.dumps(answer).encode(), headers=headers)
        elif match := re.fullmatch(r"/item/(\d+)/(\d+)", url.path):
            item = self.hub.item(int(match.group(1)), int(match.group(2)))
            if item is None:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", item.type)
            self.send_header("Content-Length", str(item.size))
            self.end_headers()
            with open(item.path, "rb") as file:
                shutil.copyfileobj(file, self.wfile, 1 << 20)
        else:
            self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802 (http.server's naming)
        url = urllib.parse.urlparse(self.path)
        match = re.fullmatch(r"/(?:copied|clip|watching)/([\w-]+)", url.path)
        if not self.authorized(match.group(1) if match else None):
            return
        length = int(self.headers.get("Content-Length") or 0)
        if match := re.fullmatch(r"/copied/([\w-]+)", url.path):
            profile = self.rfile.read(min(length, 16)).strip()
            if profile.isdigit():
                self.hub.copied(match.group(1), int(profile))
            self.reply(204)
        elif match := re.fullmatch(r"/clip/([\w-]+)", url.path):
            self.receive(match.group(1), length)
        elif match := re.fullmatch(r"/watching/([\w-]+)", url.path):
            self.hub.watcher_runs(match.group(1))
            self.reply(204)
        else:
            self.send_error(404)

    def receive(self, device: str, length: int) -> None:
        try:
            meta = json.loads(self.headers.get("X-Clip-Meta", ""))
            kind = meta["kind"]
            sizes = [int(i["size"]) for i in meta["items"]]
        except (ValueError, KeyError, TypeError):
            self.send_error(400)
            return
        if kind not in ("text", "html", "image", "files") or not sizes or sum(sizes) != length:
            self.send_error(400)
            return
        if length > MAX_BYTES:
            self.send_error(413)
            return
        clip_id, path = self.hub.new_dir()
        items = []
        for index, (info, size) in enumerate(zip(meta["items"], sizes, strict=True)):
            # Under their own name: the desktop pastes files as they are.
            target = path / str(index) / safe_name(info.get("name", ""))
            target.parent.mkdir()
            with open(target, "wb") as file:
                left = size
                while left:
                    chunk = self.rfile.read(min(left, 1 << 20))
                    if not chunk:
                        self.send_error(400)
                        return
                    file.write(chunk)
                    left -= len(chunk)
            items.append(Item(target.name, str(info.get("type") or "application/octet-stream"), target))
        self.hub.publish(Clip(clip_id, device, kind, items))
        self.reply(200, json.dumps({"id": clip_id}).encode())


class Client:
    """The other computers (`x86-64-setup-clipboard-sync client`): their clipboard
    goes to the hub and back, like a phone's, without the log trick (a
    computer can watch its own clipboard). Over the tailnet, else the
    internet, with this computer's certificate (CN: its host name)."""

    def __init__(self, name: str, token_value: str, cache: Path) -> None:
        self.name = name
        self.token = token_value
        self.cache = cache
        self.clipboard = Clipboard()
        self.after = 0
        self.host = 0
        self._last_id = 0
        self.tls = ssl.create_default_context(cafile=TLS_CERT)
        self.tls.check_hostname = False  # the hub's own certificate, pinned
        self.tls.load_cert_chain(DEVICE_CERT, DEVICE_KEY)

    def connect(self, timeout: float) -> http.client.HTTPSConnection:
        error: OSError | None = None
        for i in range(len(CLIENT_HOSTS)):
            index = (self.host + i) % len(CLIENT_HOSTS)
            connection = http.client.HTTPSConnection(
                CLIENT_HOSTS[index], ADDRESS[1], context=self.tls, timeout=timeout
            )
            try:
                connection.connect()
            except OSError as failure:
                error = failure
                continue
            self.host = index
            return connection
        raise error or OSError("no host")

    def new_dir(self) -> tuple[int, Path]:
        self._last_id = max(self._last_id + 1, int(time.time() * 1000))
        path = self.cache / "out" / str(self._last_id)
        path.mkdir(parents=True, exist_ok=True)
        return self._last_id, path

    def changed(self) -> None:
        clip = self.clipboard.read(self.name, self.new_dir)
        if clip is None:
            return
        meta = {"kind": clip.kind, "items": [{"name": i.name, "type": i.type, "size": i.size} for i in clip.items]}
        connection = self.connect(60)
        try:
            connection.putrequest("POST", f"/clip/{self.name}")
            connection.putheader("X-Clip-Token", self.token)
            connection.putheader("X-Clip-Meta", json.dumps(meta))
            connection.putheader("Content-Length", str(sum(i.size for i in clip.items)))
            connection.endheaders()
            for item in clip.items:
                with open(item.path, "rb") as file:
                    while chunk := file.read(1 << 20):
                        connection.send(chunk)
            response = connection.getresponse()
            if response.status == 200:
                self.after = max(self.after, json.loads(response.read())["id"])
            else:
                print(f"hub: {response.status}", flush=True)
        finally:
            connection.close()
            if clip.owned:
                shutil.rmtree(clip.items[0].path.parent, ignore_errors=True)

    def receive(self, meta: dict) -> None:
        clip_id = int(meta["id"])
        folder = self.cache / "in" / str(clip_id)
        items = []
        for index, info in enumerate(meta["items"]):
            target = folder / str(index) / safe_name(info.get("name", ""))
            target.parent.mkdir(parents=True, exist_ok=True)
            connection = self.connect(30)
            try:
                connection.request("GET", f"/item/{clip_id}/{index}", headers={"X-Clip-Token": self.token})
                response = connection.getresponse()
                if response.status != 200:
                    raise OSError(f"item: {response.status}")
                with open(target, "wb") as file:
                    shutil.copyfileobj(response, file, 1 << 20)
            finally:
                connection.close()
            items.append(Item(target.name, str(info.get("type") or ""), target))
        clip = Clip(clip_id, str(meta.get("origin")), meta["kind"], items)
        self.clipboard.write(clip)
        self.after = max(self.after, clip_id)
        # Keep the received files a paste may still read: the last few, none
        # older than a clear.
        for old in sorted((self.cache / "in").iterdir(), key=lambda d: int(d.name))[:-kept(clip)]:
            shutil.rmtree(old, ignore_errors=True)

    def wait(self) -> None:
        while True:
            try:
                connection = self.connect(WAIT_S + 20)
                try:
                    connection.request(
                        "GET", f"/wait/{self.name}?after={self.after}", headers={"X-Clip-Token": self.token}
                    )
                    response = connection.getresponse()
                    body = response.read()
                finally:
                    connection.close()
                if response.status == 200:
                    answer = json.loads(body)
                    if not answer.get("read"):
                        self.receive(answer)
                elif response.status != 204:
                    print(f"hub: {response.status}", flush=True)
                    time.sleep(5)
            except (OSError, ValueError, KeyError) as error:
                print(f"hub: {error!r}", flush=True)
                time.sleep(5)


def client() -> None:
    with open(KEY_PATH) as file:
        key = bytes.fromhex(file.read().strip())
    cache = CACHE
    (cache / "in").mkdir(parents=True, exist_ok=True)
    this = Client(socket.gethostname(), token(key), cache)
    threading.Thread(target=this.clipboard.watch, args=(this.changed,), daemon=True).start()
    this.wait()


def main() -> None:
    if sys.argv[1:] == ["client"]:
        client()
        return
    with open(KEY_PATH) as file:
        key = bytes.fromhex(file.read().strip())
    shutil.rmtree(CACHE, ignore_errors=True)
    hub = Hub(CACHE)
    Handler.hub = hub
    Handler.token = token(key)
    server = Server(ADDRESS, Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_3
    tls.load_cert_chain(TLS_CERT, TLS_KEY)
    tls.load_verify_locations(CA_CERT)
    tls.verify_mode = ssl.CERT_REQUIRED
    tls._msg_callback = record_group  # no public API names the group yet
    # Handshakes in each request's thread, not in the accepting one.
    server.socket = tls.wrap_socket(
        server.socket, server_side=True, do_handshake_on_connect=False
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    hub.watch_desktop()


if __name__ == "__main__":
    main()
