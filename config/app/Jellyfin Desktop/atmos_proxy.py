#!/usr/bin/python
"""Jellyfin Desktop's way to the desktop's Jellyfin, which plays a track's Dolby Atmos version when the rears are on.

Jellyfin lists only the stereo version of a track saved in both (the .ignore of
config/app/Waves/atmos_twins.py), so every client plays stereo. Jellyfin Desktop, on legion, reaches
Jellyfin through this proxy instead (its web client's address, settings/settings.toml): every request
and answer passes unchanged, websockets included, but a track's stream (<base>/Audio/<id>/stream...)
while the soundbar's rear speakers are there (REAR_SPEAKERS, written by display-tv, from what the
soundbar tells the TV) is the track's Atmos twin instead, read from legion's own copy of the library
(Proton Drive's). mpv reads what the stream holds, not its name, and hands the Dolby audio to the
HDMI output untouched, as for any Atmos track. Jellyfin keeps seeing the one track: play counts,
favourites and queues stay on it.

The twin is found as atmos_twins.py finds it, in the folder of the track's file, whose path Jellyfin
gives with the stream's own token. No twin, no local copy of it yet, rears off or unknown, Jellyfin
not answering: the stream passes through, and the stereo track plays.

Run by Jellyfin Desktop's launcher for as long as the app runs: it prints "ready" once it listens
on 127.0.0.1:PORT (or once it finds the port taken: the app is running already, with its own).
`--upstream` prints Jellyfin's address, for the launcher to use when it didn't start.
"""

import errno
import http.client
import importlib.util
import json
import os
import re
import select
import socket
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath

UPSTREAM_HOST = "desktop.tailnet.leclei.net"
UPSTREAM_PORT = 8096
PORT = 8097
LIBRARY = Path("/home/max/consume/listen/content")
REAR_SPEAKERS = Path(os.environ.get("XDG_RUNTIME_DIR", "/run/user/1000")) / "x86-64-setup-rear-speakers"
TWINS = Path("/usr/local/lib/x86-64-setup/waves/atmos_twins.py")
UPSTREAM_SECONDS = 60
LOOKUP_SECONDS = 10
CHUNK = 256 * 1024
# <base>/Audio/<item id>/stream.flac?..., /stream, /universal: a track's audio
STREAM = re.compile(r"^(?P<base>(?:/[^/?]+)*?)/Audio/(?P<id>[0-9a-fA-F]{32}|[0-9a-fA-F-]{36})/"
                    r"(?:stream|universal)(?:\.[A-Za-z0-9]+)?$", re.IGNORECASE)
HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "proxy-connection",
              "te", "trailer", "transfer-encoding", "upgrade"}
_TOKEN = re.compile(r'Token="([^"]+)"')


def _load_twins():
    spec = importlib.util.spec_from_file_location("atmos_twins", TWINS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def rears_on() -> bool:
    try:
        return REAR_SPEAKERS.read_text(encoding="ascii").strip() == "on"
    except (OSError, UnicodeDecodeError):
        return False


def token(query: dict[str, list[str]], headers) -> str | None:
    for name in ("ApiKey", "api_key", "apiKey"):
        if query.get(name):
            return query[name][0]
    for name in ("X-Emby-Token", "X-MediaBrowser-Token"):
        if headers.get(name):
            return headers[name]
    for name in ("Authorization", "X-Emby-Authorization"):
        match = _TOKEN.search(headers.get(name) or "")
        if match:
            return match.group(1)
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
    """The local Atmos twin of the track at Jellyfin's path, if there is one."""
    parts = PurePosixPath(path).parts
    if len(parts) < 3 or not parts[-1].lower().endswith(".flac"):
        return None
    folder = LIBRARY.joinpath(*parts[-3:-1])  # <Artist>/<Album>, whatever the library's folder there
    m4a = twins.twins(folder).get(parts[-1])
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
    upstream: http.client.HTTPConnection | None = None

    def log_message(self, format, *args):  # noqa: A002 - the base class's name
        pass  # Every request would be a line in the journal

    def finish(self):
        if self.upstream is not None:
            self.upstream.close()  # The client's connection ended: its way to Jellyfin too
            self.upstream = None
        super().finish()

    def do_GET(self):  # noqa: N802 - http.server's names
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
        if not match or not rears_on():
            return False
        key = token(urllib.parse.parse_qs(split.query), self.headers)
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
            print(f"Jellyfin Desktop: no Atmos twin looked for: {error}", file=sys.stderr)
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
        return {name: value for name, value in self.headers.items() if name.lower() not in HOP_BY_HOP}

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
            head = [f"{self.command} {self.path} HTTP/1.1"] + [f"{n}: {v}" for n, v in self.headers.items()]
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


def main() -> int:
    if sys.argv[1:] == ["--upstream"]:
        print(f"http://{UPSTREAM_HOST}:{UPSTREAM_PORT}")
        return 0
    try:
        server = Server(("127.0.0.1", PORT), Proxy)
    except OSError as error:
        if error.errno == errno.EADDRINUSE:
            print("ready", flush=True)  # The running app's own: a second start hands over to it
            return 0
        raise
    print("ready", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
