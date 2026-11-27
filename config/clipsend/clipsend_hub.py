#!/usr/bin/env python3
"""Clip Send's hub: one clipboard for the desktop and the Pixel's profiles.

Copy text, formatted text, an image or files on any of them, paste on all.
The Clip Send app (AArch64_setup, clipsend/) is the phone side; this is the
desktop side, and the only place a copy is kept.

- The desktop clipboard is watched (wl-paste --watch); each new copy becomes
  the current clip.
- A device posts its copies (/clip) and waits for new clips (/wait/<device>),
  which it downloads (/item/<id>/<n>) and writes to its own clipboard. A clip
  from a device is also put on the desktop clipboard.
- Android lets an app read the clipboard only from the front, and tells a
  background app nothing: Clip Send in the Pixel's Owner profile reads the
  system log, which says when a profile copied, and posts it (/copied/<its
  name>, the body the profile's number; 0 is the device itself); the
  profile's /wait then answers "read". The phone can't pass it on itself:
  apps of different profiles can't reach each other.
- A device writing a clip it received is a copy too for Android. Its notices
  are dropped from the moment the clip is handed to it until 1.5 s after it
  comes back waiting (it waits again only once the clip is written).
- A clip is replaced with a single space 10 minutes later (files: 1 hour),
  everywhere, so a copy (a password) does not linger.

KDE Connect's clipboard sync stays for the devices without Clip Send
(x86-64-setup-clipboard-relay); it is off for the phone-<ID> devices.

Reached from the internet (the router forwards port 1765, as 8443 for
Headscale): a phone behind Proton VPN, whose lockdown keeps it from the home
network, comes back to the home address through Proton; one on Tailscale can
also use the tailnet address. So anyone can try the port, and every other app
of a profile can reach it too. Hence:

- HTTPS with the hub's own certificate, which the app pins.
- Each device has its own client certificate (config/clipsend/
  clipsend_device_cert.sh), named after its Headscale node, and a
  connection without one is refused in the TLS handshake, before this code
  sees it. A certificate is accepted only while a Headscale node of that name
  exists (NODES, published by x86-64-setup-clipsend-nodes as root): deleting
  a lost device's node revokes it here too. Headscale stays the one place to
  revoke a device.
- A device waits, posts and notifies only under its own name.
- The token, derived from a key shared with the app, is checked too.
"""

import hashlib
import hmac
import json
import mimetypes
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

KEY_PATH = "/etc/x86-64-setup/clipboard_push.key"
TLS_CERT = "/etc/x86-64-setup/clipsend_tls.crt"
TLS_KEY = "/etc/x86-64-setup/clipsend_tls.key"
CA_CERT = "/etc/x86-64-setup/clipsend_ca.crt"
NODES = "/run/x86-64-setup-clipsend/nodes"
ADDRESS = ("0.0.0.0", 1765)
CACHE = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "x86-64-setup-clipsend"
MAX_BYTES = 1 << 30
CLEAR_S = {"files": 3600}
CLEAR_DEFAULT_S = 600
CLEARED = " "
ECHO_S = 1.5
# Android logs each copy twice: one read.
REPEAT_S = 1.5
NOTICE_S = 3.0
WAIT_S = 50.0
KEEP_CLIPS = 3
IMAGE_TYPES = ("image/gif", "image/png", "image/jpeg", "image/webp")
DESKTOP = "desktop"


def token(key: bytes) -> str:
    """What Clip Send sends with every request (Config.triggerToken)."""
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


def current_nodes(path: str = NODES) -> set[str]:
    """Headscale's node names; none (everyone refused) if unknown."""
    try:
        with open(path) as file:
            return {line.strip() for line in file if line.strip()}
    except OSError:
        return set()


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


def digest(kind: str, data: bytes) -> str:
    return hashlib.sha256(kind.encode() + b"\0" + data).hexdigest()


class Hub:
    def __init__(self, cache: Path, desktop: bool = True) -> None:
        self.cache = cache
        self.desktop = desktop  # False in tests: no wl-copy
        self.lock = threading.Condition()
        self.clips: dict[int, Clip] = {}
        self.current: Clip | None = None
        self.devices: dict[str, Device] = {}
        self.desktop_digest: str | None = None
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
            for old in sorted(self.clips)[:-KEEP_CLIPS]:
                gone = self.clips.pop(old)
                if gone.owned:
                    shutil.rmtree(self.cache / str(old), ignore_errors=True)
            self.lock.notify_all()
        if clip.origin != DESKTOP and self.desktop:
            self.set_desktop(clip)
        if not (clip.kind == "text" and clip.items[0].path.read_bytes() == CLEARED.encode()):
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

    def wait(self, name: str, after: int, timeout: float) -> dict | None:
        """The next thing for a device: {"read": true}, a clip, or None."""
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
                if clip is not None and clip.id > after and clip.origin != name:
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

    def set_desktop(self, clip: Clip) -> None:
        item = clip.items[-1] if clip.kind == "html" else clip.items[0]
        if clip.kind in ("text", "html"):
            # wl-copy offers one type: formatted text arrives plain here.
            data = item.path.read_bytes()
            self.desktop_digest = digest("text", data)
            command = ["wl-copy"]
        elif clip.kind == "image":
            # As PNG: Chromium-based apps (WhatsApp, Discord, Brave...) paste
            # no other image type. A GIF arrives still (as a .gif file, WhatsApp
            # didn't animate it either).
            item = Item(item.name, "image/png", as_png(item.path))
            data = item.path.read_bytes()
            self.desktop_digest = digest("image", data)
            command = ["wl-copy", "--type", "image/png"]
        else:
            data = "".join(f"{i.path.as_uri()}\r\n" for i in clip.items).encode()
            self.desktop_digest = digest("files", data)
            subprocess.run(["wl-copy", "--type", "text/uri-list"], input=data, check=False)
            return
        with open(item.path, "rb") as stdin:
            subprocess.run(command, stdin=stdin, check=False)

    def desktop_changed(self) -> None:
        types = _paste("--list-types").decode(errors="replace").split()
        uri_list = _paste("--type", "text/uri-list").decode(errors="replace") if "text/uri-list" in types else None
        kind = classify(types, uri_list)
        if kind is None:
            return
        if kind == "files":
            data = uri_list.encode()
            paths = [Path(urllib.parse.unquote(urllib.parse.urlparse(u).path))
                     for u in uri_list.splitlines() if u.startswith("file://")]
            paths = [p for p in paths if p.is_file()]
            if not paths or sum(p.stat().st_size for p in paths) > MAX_BYTES:
                return
        elif kind == "image":
            mime = next(t for t in IMAGE_TYPES if t in types)
            data = _paste("--type", mime)
        else:
            data = _paste("--no-newline", "--type", "text")
            if not data:
                return
        if digest("text" if kind == "html" else kind, data) == self.desktop_digest:
            return  # what this hub just put there
        self.desktop_digest = None
        clip_id, path = self.new_dir()
        if kind == "files":
            path.rmdir()  # served from where they are
            items = [Item(p.name, _guess_type(p), p) for p in paths]
            self.publish(Clip(clip_id, DESKTOP, "files", items, owned=False))
            return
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
        self.publish(Clip(clip_id, DESKTOP, kind, items))

    def watch_desktop(self) -> None:
        # wc reads the new clipboard (wl-paste writes it to the command) and
        # prints one line per change.
        watcher = subprocess.Popen(
            ["wl-paste", "--watch", "wc", "-c"], stdout=subprocess.PIPE, text=True
        )
        for _ in watcher.stdout:
            try:
                self.desktop_changed()
            except Exception as error:  # noqa: BLE001 (one bad copy: keep watching)
                print(f"desktop clipboard: {error!r}", flush=True)
        raise SystemExit("wl-paste --watch ended")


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

    def authorized(self, name: str | None = None) -> bool:
        """A current device, with the token, acting under its own name."""
        device = certificate_name(self.connection.getpeercert())
        if (
            device is not None
            and device in current_nodes()
            and (name is None or name == device)
            and hmac.compare_digest(self.headers.get("X-Clip-Token", ""), self.token)
        ):
            return True
        self.send_error(403)
        return False

    def reply(self, code: int, body: bytes = b"", content_type: str = "application/json") -> None:
        self.send_response(code)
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
            after = int(urllib.parse.parse_qs(url.query).get("after", ["0"])[0])
            answer = self.hub.wait(match.group(1), after, WAIT_S)
            if answer is None:
                self.reply(204)
            else:
                self.reply(200, json.dumps(answer).encode())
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
        match = re.fullmatch(r"/(?:copied|clip)/([\w-]+)", url.path)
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


def main() -> None:
    with open(KEY_PATH) as file:
        key = bytes.fromhex(file.read().strip())
    shutil.rmtree(CACHE, ignore_errors=True)
    hub = Hub(CACHE)
    Handler.hub = hub
    Handler.token = token(key)
    server = Server(ADDRESS, Handler)
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(TLS_CERT, TLS_KEY)
    tls.load_verify_locations(CA_CERT)
    tls.verify_mode = ssl.CERT_REQUIRED
    # Handshakes in each request's thread, not in the accepting one.
    server.socket = tls.wrap_socket(
        server.socket, server_side=True, do_handshake_on_connect=False
    )
    threading.Thread(target=server.serve_forever, daemon=True).start()
    hub.watch_desktop()


if __name__ == "__main__":
    main()
