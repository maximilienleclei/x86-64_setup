#!/usr/bin/python
"""Jellyfin's Atmos entrance (port PORT): a track's Dolby Atmos version while the soundbar's rear speakers are on.

Jellyfin lists only the stereo version of a track saved in both (the .ignore of
config/app/Waves/atmos_twins.py), so every client plays stereo. The two on the soundbar reach Jellyfin
here instead: legion's Jellyfin Desktop (its web client's address, config/app/Jellyfin Desktop/
settings/settings.toml) and the TV's Jellyfin app (its server's address, set in the app). Every
request and answer passes unchanged, websockets included, but a track's stream (<base>/Audio/<id>/
stream...) while both rears are there is the track's Atmos twin instead, read from the library.
The players read what the stream holds, not its name, and hand the Dolby audio to the soundbar
untouched (the TV's app too: 2027-01-01, E-AC-3 JOC out of the TV). Jellyfin keeps seeing the one
track: play counts, favourites and queues stay on it. Every other client goes to Jellyfin's own
port, and plays stereo.

The twin is found as atmos_twins.py finds it, in the folder of the track's file, whose path Jellyfin
gives for the proxy's own API key (the mirror's, config/app/Jellyfin/jellyfin_mirror.py): the TV's
player sends no token, and Jellyfin streams a track to anyone with its ID anyway. The path is not
passed on. No twin, rears off or unknown, Jellyfin not answering: the stream passes through, and
the stereo track plays. The client's address goes to Jellyfin as X-Forwarded-For (127.0.0.1 is its
known proxy), this proxy's alone.

The rears are what the soundbar (Hisense AX5140Q, on the TV's eARC) tells the TV each time a
wireless rear speaker pairs or goes, "<Vendor Command With Id> 50:A0:A8:82:00:B9:07:XX" (2026-12-31:
03, 07 as they were plugged in, 05, 01 as they were unplugged; it says it again now and then): XX's
bits 1 and 2 are the rears. The TV ignores it, but its log has it, which adb's logcat reads (the
TV's adb, authorised with the adb server's key, config/app/Android Debug Bridge/). The TV is found
on the local network by its IP control's port. The log is followed from a request on: the TV found,
its log read up to now gives the last state, and the stream waits that long (at most HEARD_SECONDS);
then the log is followed as it comes. It ends when the TV goes, or when it said nothing for
STALE_SECONDS (the soundbar's repeats stopped reaching it): the next request follows it again.
Run by x86-64-setup-jellyfin-atmos.service, on the desktop.
"""

import http.client
import importlib.util
import ipaddress
import json
import logging
import os
import re
import select
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath

UPSTREAM_HOST = "127.0.0.1"
UPSTREAM_PORT = 8096
PORT = 8095  # On every address: the local network (config/host/desktop/firewall.nft) and the tailnet
LIBRARY = Path("/home/max/mnt/SATA_HDD_8000GB/listen#content")  # As Jellyfin's paths have it
API_KEY = Path("/home/max/app/Jellyfin/mirror/api_key")
TWINS = Path("/usr/local/lib/x86-64-setup/waves/atmos_twins.py")
UPSTREAM_SECONDS = 60
LOOKUP_SECONDS = 10
IP_CONTROL_PORT = 20060  # The TV's (Sony's Simple IP control): how it is told from other hosts
CONNECT_SECONDS = 2  # A host that doesn't answer the port within this isn't the TV
MAX_SCANNED_PREFIX = 22  # Networks of at most 1022 hosts are searched for the TV
NET_ROOT = Path("/sys/class/net")  # An interface with a device/ is a card, not a VPN's
ADB_PORT = 5555  # The TV's adb, on its network address
ADB_SERVER = ("127.0.0.1", 5037)  # The adb server (x86-64-setup-adb-server.service), which holds the key
ADB_SECONDS = 15
HEARD_SECONDS = 5  # A stream waits at most this for the TV's log to be read
RETRY_SECONDS = 60  # No TV found: not looked for again before this
STALE_SECONDS = 3600  # The soundbar says its speakers every half hour or so (15 and 34 min on 2026-12-31)
# The soundbar's (CEC address 5, Hisense's vendor ID A8:82:00) report of its speakers, to the TV
SOUNDBAR_SPEAKERS = re.compile(r"<Vendor Command With Id> 50:A0:A8:82:00:B9:07:([0-9A-Fa-f]{2})\b")
REAR_BITS = 0x06  # Bits 1 and 2: the two wireless rear speakers
CHUNK = 256 * 1024
# <base>/Audio/<item id>/stream.flac?..., /stream, /universal: a track's audio
STREAM = re.compile(r"^(?P<base>(?:/[^/?]+)*?)/Audio/(?P<id>[0-9a-fA-F]{32}|[0-9a-fA-F-]{36})/"
                    r"(?:stream|universal)(?:\.[A-Za-z0-9]+)?$", re.IGNORECASE)
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection",
              "te", "trailer", "transfer-encoding", "upgrade", "x-forwarded-for"}
_TOKEN = re.compile(r'Token="([^"]+)"')


def _load_twins():
    spec = importlib.util.spec_from_file_location("atmos_twins", TWINS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


log = logging.getLogger("jellyfin-atmos")


def rear_speaker_states(lines: Iterable[str]) -> Iterator[bool]:
    """Yield, for each report of the soundbar's speakers, whether both rears are there."""
    for line in lines:
        match = SOUNDBAR_SPEAKERS.search(line)
        if match:
            yield int(match.group(1), 16) & REAR_BITS == REAR_BITS


def _local_networks() -> list[ipaddress.IPv4Network]:
    """The IPv4 networks of this machine's network cards (not a VPN's) small enough to search."""
    try:
        result = subprocess.run(["ip", "-4", "-o", "addr", "show", "scope", "global"],
                                capture_output=True, check=True, text=True)
    except (OSError, subprocess.CalledProcessError) as error:
        log.warning("Could not read the network addresses: %s", error)
        return []
    networks = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if "inet" in fields and (NET_ROOT / fields[1] / "device").exists():
            network = ipaddress.ip_interface(fields[fields.index("inet") + 1]).network
            if MAX_SCANNED_PREFIX <= network.prefixlen < 31 and network not in networks:
                networks.append(network)
    return networks


def _answers(address: str) -> bool:
    try:
        with socket.create_connection((address, IP_CONTROL_PORT), timeout=CONNECT_SECONDS):
            return True
    except OSError:
        return False


def find_tv(last: str | None = None) -> str | None:
    """The TV's address: the last one if it still answers, else searched for."""
    if last and _answers(last):
        return last
    hosts = [str(host) for network in _local_networks() for host in network.hosts()]
    with ThreadPoolExecutor(64) as pool:
        for host, answers in zip(hosts, pool.map(_answers, hosts)):
            if answers:
                return host
    return None


def _adb(serial: str, *arguments: str) -> list[str]:
    return ["adb", "-s", serial, *arguments]


class Soundbar:
    """The soundbar's rear speakers, from the TV's log, followed from a request on (the module's doc)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.rears: bool | None = None  # None: not known (no TV, no log yet)
        self.following = False
        self.heard = threading.Event()  # The log was read up to now, or couldn't be
        self.heard.set()
        self.said = 0.0  # When the log last had a line
        self.missed = -RETRY_SECONDS  # When no TV was found
        self.address: str | None = None
        self.process: subprocess.Popen[str] | None = None

    def wake(self) -> None:
        """Follow the TV's log, unless it is followed already or no TV was found lately."""
        with self.lock:
            now = time.monotonic()
            if self.following:
                process = self.process
                if process is not None and now - self.said > STALE_SECONDS:
                    log.info("The TV's log said nothing for an hour: read again")
                    process.terminate()  # Its end lets the next request follow it again
                return
            if now - self.missed < RETRY_SECONDS:
                return
            self.following = True
            self.heard.clear()
        threading.Thread(target=self._follow, daemon=True).start()

    def on(self) -> bool:
        """Whether both rears are there, the TV's log read first if it wasn't followed."""
        self.wake()
        self.heard.wait(HEARD_SECONDS)
        return self.rears is True

    def _set(self, on: bool) -> None:
        if on != self.rears:
            log.info("The soundbar's rear speakers: %s", "on" if on else "off")
        self.rears = on

    def _follow(self) -> None:
        try:
            self._read()
        except (OSError, subprocess.SubprocessError) as error:
            log.warning("Could not follow the TV's log: %s", error)
        finally:
            with self.lock:
                if self.rears is not None:
                    log.info("The TV's log ended: the rear speakers are unknown until the next request")
                self.rears = None
                self.following = False
                self.process = None
                self.heard.set()

    def _missed(self, why: str) -> None:
        log.warning("%s: tracks play in stereo; looked for again at a request in a minute", why)
        self.missed = time.monotonic()

    def _read(self) -> None:
        # Without the adb server, an adb command would start one of its own, with another key
        try:
            socket.create_connection(ADB_SERVER, timeout=CONNECT_SECONDS).close()
        except OSError:
            self._missed("No adb server")
            return
        self.address = find_tv(self.address)
        if self.address is None:
            self._missed("No TV answers on the local network")
            return
        serial = f"{self.address}:{ADB_PORT}"
        subprocess.run(["adb", "connect", serial], capture_output=True, text=True, timeout=ADB_SECONDS, check=False)
        log_filter = ("logcat", "-v", "brief", "-s", "HdmiCecController:I")
        dump = subprocess.run(_adb(serial, *log_filter, "-d"), capture_output=True, text=True,
                              errors="replace", timeout=ADB_SECONDS, check=False)
        if dump.returncode != 0:
            self._missed(f"The TV's log could not be read ({dump.stderr.strip()})")
            return
        last = False  # Nothing said since the TV started: off
        for last in rear_speaker_states(dump.stdout.splitlines()):
            pass
        self._set(last)
        self.said = time.monotonic()
        self.heard.set()
        with subprocess.Popen(_adb(serial, *log_filter, "-T", "1"), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, text=True, errors="replace") as process:
            with self.lock:
                self.process = process
            assert process.stdout is not None
            for line in process.stdout:
                self.said = time.monotonic()
                for on in rear_speaker_states([line]):
                    self._set(on)


def api_key() -> str | None:
    try:
        return API_KEY.read_text(encoding="ascii").strip() or None
    except (OSError, UnicodeDecodeError):
        return None


def item_path(base: str, item: str, key: str) -> str | None:
    """The path of the item's file, as Jellyfin has it."""
    connection = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=LOOKUP_SECONDS)
    try:
        # /Items?ids=: /Items/<id> wants a user, which an API key has none of
        query = urllib.parse.urlencode({"ids": item, "Fields": "Path"})
        connection.request("GET", f"{base}/Items?{query}", headers={"Authorization": f'MediaBrowser Token="{key}"'})
        response = connection.getresponse()
        if response.status != 200:
            return None
        items = json.loads(response.read()).get("Items") or [{}]
        path = items[0].get("Path")
        return path if isinstance(path, str) else None
    except (OSError, http.client.HTTPException, ValueError):
        return None
    finally:
        connection.close()


def atmos_twin(path: str, twins) -> Path | None:
    """The Atmos twin of the track at Jellyfin's path, if there is one."""
    track = PurePosixPath(path)
    if (".." in track.parts or not track.name.lower().endswith(".flac")
            or not str(track).startswith(f"{LIBRARY}/")):
        return None
    folder = Path(track.parent)
    m4a = twins.twins(folder).get(track.name)
    if m4a is None:
        return None
    twin = folder / m4a
    try:
        return twin if twin.stat().st_size > 0 else None
    except OSError:
        return None


def byte_range(header: str | None, size: int) -> tuple[int, int] | None | bool:
    """(first, last) of a single "bytes=" range; None for the whole file; False if it can't be served."""
    if not header:
        return None
    match = re.fullmatch(r"\s*bytes=(\d*)-(\d*)\s*", header)
    if not match or match.group(1) == match.group(2) == "":
        return None  # Not one range: the whole file, as HTTP allows
    if match.group(1) == "":
        length = int(match.group(2))
        return (max(size - length, 0), size - 1) if length > 0 and size > 0 else False
    first = int(match.group(1))
    last = min(int(match.group(2)), size - 1) if match.group(2) else size - 1
    return (first, last) if first <= last else False


class Proxy(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    twins = None  # atmos_twins.py, once loaded
    soundbar = Soundbar()
    upstream: http.client.HTTPConnection | None = None

    def log_message(self, format, *args):  # noqa: A002 - the base class's name
        pass  # Every request would be a line in the journal

    def finish(self):
        if self.upstream is not None:
            self.upstream.close()  # The client's connection ended: its way to Jellyfin too
            self.upstream = None
        super().finish()

    def do_GET(self):  # noqa: N802 - http.server's names
        Proxy.soundbar.wake()  # The TV's log, from a client's first request on
        if not self._atmos():
            self._forward()

    def do_HEAD(self):  # noqa: N802
        if not self._atmos():
            self._forward()

    def do_POST(self):  # noqa: N802
        self._forward()

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_POST

    # A track's Atmos twin

    def _atmos(self) -> bool:
        split = urllib.parse.urlsplit(self.path)
        match = STREAM.match(split.path)
        if not match or not Proxy.soundbar.on():
            return False
        key = api_key()
        if key is None:
            return False
        path = item_path(match.group("base"), match.group("id"), key)
        if path is None:
            return False
        try:
            if Proxy.twins is None:
                Proxy.twins = _load_twins()
            twin = atmos_twin(path, Proxy.twins)
        except Exception as error:  # noqa: BLE001 - the stereo track plays instead
            log.warning("No Atmos twin looked for: %s", error)
            return False
        if twin is None:
            return False
        self._serve(twin)
        return True

    def _serve(self, track: Path) -> None:
        with track.open("rb") as file:
            size = os.fstat(file.fileno()).st_size
            wanted = byte_range(self.headers.get("Range"), size)
            if wanted is False:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            first, last = wanted if wanted else (0, size - 1)
            self.send_response(206 if wanted else 200)
            self.send_header("Content-Type", "audio/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(last - first + 1))
            if wanted:
                self.send_header("Content-Range", f"bytes {first}-{last}/{size}")
            self.end_headers()
            if self.command == "HEAD":
                return
            file.seek(first)
            left = last - first + 1
            while left > 0:
                data = file.read(min(CHUNK, left))
                if not data:
                    break
                self.wfile.write(data)
                left -= len(data)

    # Everything else: to Jellyfin and back

    def _request_headers(self) -> dict[str, str]:
        # Host stays the client's: an address Jellyfin builds from it leads back here
        headers = {name: value for name, value in self.headers.items() if name.lower() not in HOP_BY_HOP}
        headers["X-Forwarded-For"] = self.client()
        return headers

    def client(self) -> str:
        address = ipaddress.ip_address(self.client_address[0])
        mapped = getattr(address, "ipv4_mapped", None)  # IPv4 clients, on the IPv6 socket
        return str(mapped or address)

    def _body(self) -> bytes | None:
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            body = b""
            while True:
                size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                if size == 0:
                    while self.rfile.readline() not in (b"\r\n", b"\n", b""):
                        pass  # Trailers
                    return body
                body += self.rfile.read(size)
                self.rfile.readline()
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else None

    def _forward(self) -> None:
        if self.headers.get("Upgrade", "").lower() == "websocket":
            self._tunnel()
            return
        body = self._body()
        headers = self._request_headers()
        if body is not None:
            headers["Content-Length"] = str(len(body))
        try:
            response = self._send_upstream(body, headers)
        except (OSError, http.client.HTTPException) as error:
            self.send_error(502, f"Jellyfin did not answer: {error}")
            return
        try:
            self._relay(response)
        except BaseException:
            self.upstream.close()  # Its answer half read: of no use for the next request
            self.upstream = None
            raise
        if response.will_close:
            self.upstream.close()
            self.upstream = None

    def _send_upstream(self, body, headers) -> http.client.HTTPResponse:
        for attempt in (1, 2):  # A kept connection Jellyfin closed meanwhile: once more on a new one
            if self.upstream is None:
                self.upstream = http.client.HTTPConnection(UPSTREAM_HOST, UPSTREAM_PORT, timeout=UPSTREAM_SECONDS)
            try:
                self.upstream.request(self.command, self.path, body=body, headers=headers)
                return self.upstream.getresponse()
            except (OSError, http.client.HTTPException):
                self.upstream.close()
                self.upstream = None
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    def _relay(self, response: http.client.HTTPResponse) -> None:
        self.send_response_only(response.status, response.reason)
        length = response.getheader("Content-Length")
        bodiless = self.command == "HEAD" or response.status in (204, 304) or 100 <= response.status < 200
        for name, value in response.getheaders():
            lower = name.lower()
            if lower in HOP_BY_HOP or lower == "content-length":
                continue
            self.send_header(name, value)
        chunked = not bodiless and length is None
        if length is not None:
            self.send_header("Content-Length", length)
        elif chunked:
            self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        if bodiless:
            response.read()
            return
        while True:
            data = response.read1(CHUNK)
            if not data:
                break
            if chunked:
                self.wfile.write(f"{len(data):X}\r\n".encode() + data + b"\r\n")
            else:
                self.wfile.write(data)
            self.wfile.flush()
        if chunked:
            self.wfile.write(b"0\r\n\r\n")

    def _tunnel(self) -> None:
        """A websocket: the request passed on as it came, then the bytes both ways until one side closes."""
        self.close_connection = True
        try:
            upstream = socket.create_connection((UPSTREAM_HOST, UPSTREAM_PORT), timeout=UPSTREAM_SECONDS)
        except OSError as error:
            self.send_error(502, f"Jellyfin did not answer: {error}")
            return
        with upstream:
            upstream.settimeout(None)
            head = [f"{self.command} {self.path} HTTP/1.1"] + [
                f"{n}: {v}" for n, v in self.headers.items() if n.lower() != "x-forwarded-for"
            ] + [f"X-Forwarded-For: {self.client()}"]
            upstream.sendall(("\r\n".join(head) + "\r\n\r\n").encode("latin-1"))
            client = self.connection
            while True:
                readable, _, _ = select.select([client, upstream], [], [])
                for source in readable:
                    # The client's side through rfile, which may hold what came after the request already
                    data = self.rfile.read1(CHUNK) if source is client else upstream.recv(CHUNK)
                    if not data:
                        return
                    (upstream if source is client else client).sendall(data)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    address_family = socket.AF_INET6

    def server_bind(self):
        self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)  # "::": IPv4 too
        super().server_bind()


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    server = Server(("::", PORT), Proxy)
    Proxy.soundbar.wake()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
