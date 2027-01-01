"""Jellyfin's Atmos entrance, which plays a track's Dolby Atmos twin when the rears are on (config/app/Jellyfin/atmos_proxy.py)."""

import http.client
import importlib
import importlib.util
import json
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from util.testing import fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = PROJECT_ROOT / "config/app/Jellyfin/atmos_proxy.py"
UNIT = "x86-64-setup-jellyfin-atmos.service"
services = importlib.import_module("build.nb_setup_app_services")
system_step = importlib.import_module("build.j_configure_system")

_spec = importlib.util.spec_from_file_location("jellyfin_atmos_proxy", SCRIPT)
proxy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(proxy)

ITEM = "9894797f431ea7cc77ed77a4b72f2aae"
OTHER = "0123456789abcdef0123456789abcdef"
ELSEWHERE = "fedcba9876543210fedcba9876543210"
FLAC = b"fLaC" + bytes(range(256)) * 4
ATMOS = b"\0\0\0\x20ftypmp42" + bytes(range(256)) * 8


class Jellyfin(BaseHTTPRequestHandler):
    """What the proxy talks to, under the Base URL /base."""

    protocol_version = "HTTP/1.1"
    tokens: list[str] = []
    forwarded: list[str] = []
    library = Path("/srv/music")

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
            album = Jellyfin.library / "Artist/Album"
            paths = {ITEM: f"{album}/07. Song.flac", OTHER: f"{album}/08. Alone.flac",
                     ELSEWHERE: "/elsewhere/Artist/Album/07. Song.flac"}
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
            Jellyfin.forwarded.append(self.headers.get_all("X-Forwarded-For"))
            self._send(302, headers=[("Location", "base/web/"), ("X-Host", self.headers["Host"])])

    do_HEAD = do_GET

    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self._send(200, b"got:" + body)


class FakeSoundbar:
    def __init__(self):
        self.rears = False
        self.woken = 0

    def wake(self):
        self.woken += 1

    def on(self):
        return self.rears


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
        key = root / "api_key"
        key.write_text("mirror-key\n")
        self.soundbar = FakeSoundbar()
        Jellyfin.tokens, Jellyfin.forwarded, Jellyfin.library = [], [], self.library

        self.jellyfin = ThreadingHTTPServer(("127.0.0.1", 0), Jellyfin)
        self.jellyfin.daemon_threads = True
        threading.Thread(target=self.jellyfin.serve_forever, daemon=True).start()
        self.addCleanup(self.jellyfin.server_close)
        self.addCleanup(self.jellyfin.shutdown)
        for name, value in (("UPSTREAM_HOST", "127.0.0.1"), ("UPSTREAM_PORT", self.jellyfin.server_address[1]),
                            ("LIBRARY", self.library), ("API_KEY", key)):
            patch = mock.patch.object(proxy, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        for name, value in (("twins", FakeTwins), ("soundbar", self.soundbar)):
            patch = mock.patch.object(proxy.Proxy, name, value)
            patch.start()
            self.addCleanup(patch.stop)

        self.server = proxy.Server(("::", 0), proxy.Proxy)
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
        # As the TV's player asks: no token
        return self.request("GET", f"/base/Audio/{item}/stream?static=true", headers=headers)

    def test_requests_and_answers_pass_as_they_are(self):
        response, body = self.request("GET", "/", headers={"Host": "desktop:8095", "X-Forwarded-For": "203.0.113.9"})
        self.assertEqual((response.status, response.getheader("Location")), (302, "base/web/"))
        self.assertEqual(response.getheader("X-Host"), "desktop:8095")  # The client's Host
        self.assertEqual(Jellyfin.forwarded, [["127.0.0.1"]])  # The client's address, not what it said
        self.assertGreater(self.soundbar.woken, 0)  # A request follows the TV's log
        response, body = self.request("POST", "/base/Sessions/Playing", body=b'{"a": 1}',
                                      headers={"Content-Type": "application/json"})
        self.assertEqual((response.status, body), (200, b'got:{"a": 1}'))
        response, body = self.request("GET", "/base/chunked")
        self.assertEqual((response.status, body), (200, b"one two three"))

    def test_a_websocket_is_passed_both_ways(self):
        with socket.create_connection(("127.0.0.1", self.server.server_address[1]), timeout=10) as client:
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
        self.assertEqual(Jellyfin.tokens, [])  # Nothing looked up

    def test_rears_on_the_atmos_twin_plays_with_ranges(self):
        self.soundbar.rears = True
        response, body = self.stream()
        self.assertEqual((response.status, response.getheader("Content-Type"), body), (200, "audio/mp4", ATMOS))
        self.assertEqual(Jellyfin.tokens, ['MediaBrowser Token="mirror-key"'])  # The proxy's own key
        response, body = self.stream(headers={"Range": "bytes=4-11"})
        self.assertEqual((response.status, body), (206, b"ftypmp42"))
        self.assertEqual(response.getheader("Content-Range"), f"bytes 4-11/{len(ATMOS)}")
        response, body = self.stream(headers={"Range": "bytes=-4"})
        self.assertEqual(body, ATMOS[-4:])
        response, body = self.stream(headers={"Range": f"bytes={len(ATMOS)}-"})
        self.assertEqual(response.status, 416)

    def test_a_track_without_twin_or_outside_the_library_plays_in_stereo(self):
        self.soundbar.rears = True
        self.assertEqual(self.stream(item=OTHER)[1], FLAC)
        self.assertEqual(self.stream(item=ELSEWHERE)[1], FLAC)
        (self.library / "Artist/Album/07. Song.m4a").unlink()
        self.assertEqual(self.stream()[1], FLAC)

    def test_without_its_api_key_the_stereo_track_plays(self):
        self.soundbar.rears = True
        proxy.API_KEY.unlink()
        self.assertEqual(self.stream()[1], FLAC)


REPORT = "I/HdmiCecController( 1): [R]:<Vendor Command With Id> 50:A0:A8:82:00:B9:07:{}"


class SoundbarTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "bin").mkdir()
        self.calls = self.root / "calls"
        self.gate = self.root / "gate"
        os.mkfifo(self.gate)
        # adb: connect answers, the log read up to now has 03 then 07, the followed log waits for
        # the test (gate), then says 05 and ends
        adb = self.root / "bin/adb"
        adb.write_text(
            "#!/bin/sh\n"
            f"echo \"$*\" >> '{self.calls}'\n"
            "[ \"$1\" = connect ] && exit 0\n"
            "case \"$*\" in\n"
            f"  *' -d') echo '{REPORT.format('03')}'; echo '{REPORT.format('07')}' ;;\n"
            f"  *) read -r _ < '{self.gate}'; echo '{REPORT.format('05')}' ;;\n"
            "esac\n"
        )
        adb.chmod(0o755)
        for patch in (mock.patch.dict(os.environ, {"PATH": f"{self.root / 'bin'}:{os.environ['PATH']}"}),
                      mock.patch.object(proxy, "find_tv", return_value="192.0.2.26")):
            patch.start()
            self.addCleanup(patch.stop)

    def adb_server(self, answers=True):
        class Server:
            def close(self):
                pass
        return mock.patch.object(proxy.socket, "create_connection",
                                 **({"return_value": Server()} if answers else {"side_effect": OSError("refused")}))

    def test_the_reports_say_whether_both_rears_are_there(self):
        lines = ["I/HdmiCecController( 3107): [R]:<Give Device Power Status> 50:8F",
                 REPORT.format("03"), "I/HdmiCecController( 3107): [S]:<Feature Abort> 05:00:A0:00",
                 REPORT.format("07"), REPORT.format("05"), REPORT.format("01"),
                 "I/HdmiCecController( 1): [R]:<Vendor Command With Id> 50:A0:12:34:56:B9:07:07"]
        self.assertEqual(list(proxy.rear_speaker_states(lines)), [False, True, False, False])

    def test_the_log_read_up_to_now_gives_the_state_then_it_is_followed(self):
        soundbar = proxy.Soundbar()
        with self.adb_server():
            self.assertTrue(soundbar.on())  # 07: both rears
            self.assertTrue(soundbar.following)
            soundbar.wake()  # Followed already: nothing more starts
            with self.gate.open("w") as gate:
                gate.write("go\n")
            deadline = time.monotonic() + 10
            while soundbar.following and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertIsNone(soundbar.rears)  # The TV's log ended: unknown, so stereo
        self.assertFalse(soundbar.following)
        self.assertEqual(self.calls.read_text().splitlines(), [
            "connect 192.0.2.26:5555",
            "-s 192.0.2.26:5555 logcat -v brief -s HdmiCecController:I -d",
            "-s 192.0.2.26:5555 logcat -v brief -s HdmiCecController:I -T 1",
        ])

    def test_without_the_adb_server_or_a_tv_tracks_play_in_stereo_and_are_not_looked_for_again_at_once(self):
        for answers, tv in ((False, "192.0.2.26"), (True, None)):
            soundbar = proxy.Soundbar()
            with self.adb_server(answers), mock.patch.object(proxy, "find_tv", return_value=tv), \
                    mock.patch.object(proxy.threading, "Thread", wraps=threading.Thread) as thread:
                self.assertFalse(soundbar.on())
                deadline = time.monotonic() + 10
                while soundbar.following and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertFalse(soundbar.on())
            self.assertEqual(thread.call_count, 1)
        self.assertFalse(self.calls.exists())  # No adb command ran without its server, nor without a TV

    def test_a_log_silent_for_an_hour_is_read_again(self):
        soundbar = proxy.Soundbar()
        soundbar.following, soundbar.process = True, mock.Mock()
        soundbar.said = time.monotonic()
        soundbar.wake()
        soundbar.process.terminate.assert_not_called()
        soundbar.said -= proxy.STALE_SECONDS + 1
        soundbar.wake()
        soundbar.process.terminate.assert_called_once_with()


class PartsTests(unittest.TestCase):
    def test_the_stream_paths(self):
        for path in (f"/base/Audio/{ITEM}/stream.flac", f"/Audio/{ITEM}/stream", f"/a/b/Audio/{ITEM}/universal"):
            self.assertIsNotNone(proxy.STREAM.match(path), path)
        for path in (f"/base/Audio/{ITEM}/Lyrics", f"/base/Items/{ITEM}/Images/Primary", "/base/Audio"):
            self.assertIsNone(proxy.STREAM.match(path), path)

    def test_byte_ranges(self):
        self.assertIsNone(proxy.byte_range(None, 100))
        self.assertEqual(proxy.byte_range("bytes=10-", 100), (10, 99))
        self.assertEqual(proxy.byte_range("bytes=10-500", 100), (10, 99))
        self.assertEqual(proxy.byte_range("bytes=-30", 100), (70, 99))
        self.assertIs(proxy.byte_range("bytes=100-", 100), False)
        self.assertIsNone(proxy.byte_range("bytes=0-1,5-6", 100))  # Several: the whole file


class InstallTests(unittest.TestCase):
    def test_it_runs_as_a_user_service_on_the_desktop(self):
        with fake_build() as build:
            services.setup_jellyfin("max")
            installed = build.path("/usr/local/bin/x86-64-setup-jellyfin-atmos")
            self.assertEqual(installed.read_text(), SCRIPT.read_text())
            self.assertTrue(installed.stat().st_mode & 0o111)
            units = build.home() / ".config/systemd/user"
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-jellyfin-atmos", (units / UNIT).read_text())
            self.assertEqual(str((units / "default.target.wants" / UNIT).readlink()), f"../{UNIT}")

    def test_the_tv_reaches_it_and_jellyfin_desktop_goes_through_it(self):
        with fake_build() as build:
            system_step._install_firewall("desktop", None)
            self.assertIn(f"tcp dport {{ {proxy.PORT}, {proxy.UPSTREAM_PORT} }} accept",
                          build.read("/etc/x86-64-setup/firewall.nft"))
        settings = (PROJECT_ROOT / "config/app/Jellyfin Desktop/settings/settings.toml").read_text()
        self.assertIn(f'userWebClient = "http://desktop.tailnet.leclei.net:{proxy.PORT}"', settings)


if __name__ == "__main__":
    unittest.main()
