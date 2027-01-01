"""Jellyfin Desktop's proxy, which plays a track's Dolby Atmos twin when the rears are on (config/app/Jellyfin Desktop/atmos_proxy.py)."""

import http.client
import importlib
import importlib.util
import json
import socket
import tempfile
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from util.testing import fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "config/app/Jellyfin Desktop/atmos_proxy.py"
LAUNCHER = PROJECT_ROOT / "config/app/Jellyfin Desktop/Jellyfin Desktop.sh"
wrapper_step = importlib.import_module("build.na_setup_app_wrappers")

_spec = importlib.util.spec_from_file_location("jellyfin_desktop_atmos_proxy", SCRIPT)
proxy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(proxy)

ITEM = "9894797f431ea7cc77ed77a4b72f2aae"
OTHER = "0123456789abcdef0123456789abcdef"
FLAC = b"fLaC" + bytes(range(256)) * 4
ATMOS = b"\0\0\0\x20ftypmp42" + bytes(range(256)) * 8


class Jellyfin(BaseHTTPRequestHandler):
    """What the proxy talks to, under the Base URL /base."""

    protocol_version = "HTTP/1.1"
    tokens: list[str] = []

    def log_message(self, *_):
        pass

    def _send(self, status, body=b"", headers=()):
        self.send_response(status)
        for name, value in headers:
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        split = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(split.query)
        if split.path == "/base/Items":
            Jellyfin.tokens.append(self.headers["Authorization"])
            paths = {ITEM: "/srv/music/Artist/Album/07. Song.flac", OTHER: "/srv/music/Artist/Album/08. Alone.flac"}
            self._send(200, json.dumps({"Items": [{"Path": paths[query["ids"][0]]}]}).encode())
        elif split.path.startswith("/base/Audio/"):
            self._send(200, FLAC, [("Content-Type", "audio/flac")])
        elif split.path == "/base/chunked":
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for part in (b"one ", b"two ", b"three"):
                self.wfile.write(f"{len(part):X}\r\n".encode() + part + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
        elif split.path == "/base/socket":
            self.send_response(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.end_headers()
            self.wfile.flush()
            data = self.connection.recv(100)
            self.connection.sendall(b"echo:" + data)
            self.close_connection = True
        else:
            self._send(302, headers=[("Location", "base/web/"), ("X-Host", self.headers["Host"])])

    do_HEAD = do_GET

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self._send(200, b"got:" + body)


class FakeTwins:
    @staticmethod
    def twins(folder):
        return {"07. Song.flac": "07. Song.m4a"} if folder.name == "Album" else {}


class ProxyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.library = root / "library"
        album = self.library / "Artist/Album"
        album.mkdir(parents=True)
        (album / "07. Song.flac").write_bytes(FLAC)
        (album / "07. Song.m4a").write_bytes(ATMOS)
        (album / "08. Alone.flac").write_bytes(FLAC)
        self.rears = root / "rear-speakers"
        Jellyfin.tokens = []

        self.jellyfin = ThreadingHTTPServer(("127.0.0.1", 0), Jellyfin)
        self.jellyfin.daemon_threads = True
        threading.Thread(target=self.jellyfin.serve_forever, daemon=True).start()
        self.addCleanup(self.jellyfin.server_close)
        self.addCleanup(self.jellyfin.shutdown)
        for name, value in (("UPSTREAM_HOST", "127.0.0.1"), ("UPSTREAM_PORT", self.jellyfin.server_address[1]),
                            ("LIBRARY", self.library), ("REAR_SPEAKERS", self.rears)):
            patch = mock.patch.object(proxy, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        patch = mock.patch.object(proxy.Proxy, "twins", FakeTwins)
        patch.start()
        self.addCleanup(patch.stop)

        self.server = proxy.Server(("127.0.0.1", 0), proxy.Proxy)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=10)
        self.addCleanup(connection.close)
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response, response.read()

    def stream(self, item=ITEM, headers=None):
        return self.request("GET", f"/base/Audio/{item}/stream.flac?Static=true&ApiKey=secret", headers=headers)

    def test_requests_and_answers_pass_as_they_are(self):
        response, body = self.request("GET", "/", headers={"Host": "127.0.0.1:8097"})
        self.assertEqual((response.status, response.getheader("Location")), (302, "base/web/"))
        self.assertEqual(response.getheader("X-Host"), "127.0.0.1:8097")  # The client's Host
        response, body = self.request("POST", "/base/Sessions/Playing", body=b'{"a": 1}',
                                      headers={"Content-Type": "application/json"})
        self.assertEqual((response.status, body), (200, b'got:{"a": 1}'))
        response, body = self.request("GET", "/base/chunked")
        self.assertEqual((response.status, body), (200, b"one two three"))

    def test_a_websocket_is_passed_both_ways(self):
        with socket.create_connection(self.server.server_address, timeout=10) as client:
            client.sendall(b"GET /base/socket?ApiKey=secret HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                           b"Connection: Upgrade\r\nUpgrade: websocket\r\n\r\n")
            head = b""
            while b"\r\n\r\n" not in head:
                head += client.recv(1000)
            self.assertTrue(head.startswith(b"HTTP/1.1 101"))
            client.sendall(b"frame")
            self.assertEqual(client.recv(100), b"echo:frame")

    def test_rears_off_or_unknown_the_stereo_track_plays(self):
        self.assertEqual(self.stream()[1], FLAC)
        self.rears.write_text("off\n")
        self.assertEqual(self.stream()[1], FLAC)
        self.assertEqual(Jellyfin.tokens, [])  # Nothing looked up

    def test_rears_on_the_atmos_twin_plays_with_ranges(self):
        self.rears.write_text("on\n")
        response, body = self.stream()
        self.assertEqual((response.status, response.getheader("Content-Type"), body), (200, "audio/mp4", ATMOS))
        self.assertEqual(Jellyfin.tokens, ['MediaBrowser Token="secret"'])
        response, body = self.stream(headers={"Range": "bytes=4-11"})
        self.assertEqual((response.status, body), (206, b"ftypmp42"))
        self.assertEqual(response.getheader("Content-Range"), f"bytes 4-11/{len(ATMOS)}")
        response, body = self.stream(headers={"Range": "bytes=-4"})
        self.assertEqual(body, ATMOS[-4:])
        response, body = self.stream(headers={"Range": f"bytes={len(ATMOS)}-"})
        self.assertEqual(response.status, 416)

    def test_a_track_without_twin_or_without_its_file_here_plays_in_stereo(self):
        self.rears.write_text("on\n")
        self.assertEqual(self.stream(item=OTHER)[1], FLAC)
        (self.library / "Artist/Album/07. Song.m4a").unlink()  # Not synced here yet
        self.assertEqual(self.stream()[1], FLAC)


class PartsTests(unittest.TestCase):
    def test_the_stream_paths_and_tokens(self):
        for path in (f"/base/Audio/{ITEM}/stream.flac", f"/Audio/{ITEM}/stream", f"/a/b/Audio/{ITEM}/universal"):
            self.assertIsNotNone(proxy.STREAM.match(path), path)
        for path in (f"/base/Audio/{ITEM}/Lyrics", f"/base/Items/{ITEM}/Images/Primary", "/base/Audio"):
            self.assertIsNone(proxy.STREAM.match(path), path)
        self.assertEqual(proxy.token({"api_key": ["k"]}, {}), "k")
        self.assertEqual(proxy.token({}, {"Authorization": 'MediaBrowser Client="x", Token="t"'}), "t")
        self.assertIsNone(proxy.token({}, {}))

    def test_byte_ranges(self):
        self.assertIsNone(proxy.byte_range(None, 100))
        self.assertEqual(proxy.byte_range("bytes=10-", 100), (10, 99))
        self.assertEqual(proxy.byte_range("bytes=10-500", 100), (10, 99))
        self.assertEqual(proxy.byte_range("bytes=-30", 100), (70, 99))
        self.assertIs(proxy.byte_range("bytes=100-", 100), False)
        self.assertIsNone(proxy.byte_range("bytes=0-1,5-6", 100))  # Several: the whole file


class InstallTests(unittest.TestCase):
    def test_it_is_installed_and_the_launcher_falls_back_to_jellyfin_itself(self):
        with fake_build() as build:
            wrapper_step.install_app_wrappers()
            installed = build.path("/usr/local/lib/x86-64-setup/jellyfin-desktop/atmos_proxy.py")
            self.assertEqual(installed.read_text(), SCRIPT.read_text())
            self.assertTrue(installed.stat().st_mode & 0o111)
        launcher = LAUNCHER.read_text()
        self.assertLess(launcher.index('coproc atmos_proxy { exec "$proxy"; }'),
                        launcher.index("/usr/local/lib/x86-64-setup/jellyfin-desktop/apply_settings.py"))
        self.assertIn('web_client_args=(--web-client "$("$proxy" --upstream)")', launcher)
        settings = (PROJECT_ROOT / "config/app/Jellyfin Desktop/settings/settings.toml").read_text()
        self.assertIn(f'userWebClient = "http://127.0.0.1:{proxy.PORT}"', settings)


if __name__ == "__main__":
    unittest.main()
