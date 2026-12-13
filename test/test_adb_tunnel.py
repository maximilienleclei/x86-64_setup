"""config/app/adb Tunnel/adb_tunnel.py: the relay that puts the Pixel's adb on the
desktop's localhost:15555, with a stand-in for the phone's app and for adbd."""

import importlib
import importlib.util
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from util.shell import PROJECT_ROOT
from util.testing import fake_build

services = importlib.import_module("build.nb_setup_app_services")

spec = importlib.util.spec_from_file_location("adb_tunnel", PROJECT_ROOT / "config/app/adb Tunnel/adb_tunnel.py")
tunnel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tunnel)


def openssl(*args: str) -> None:
    subprocess.run(["openssl", *args], check=True, capture_output=True)


class InstallTests(unittest.TestCase):
    def test_the_relay_runs_in_the_desktop_session(self) -> None:
        with fake_build() as build:
            services.setup_adb_tunnel()
            self.assertTrue(build.path("/usr/local/bin/x86-64-setup-adb-tunnel").is_file())
            unit = "x86-64-setup-adb-tunnel.service"
            self.assertIn("/usr/local/bin/x86-64-setup-adb-tunnel", build.read(f"/etc/systemd/user/{unit}"))
            self.assertTrue(build.path(f"/etc/systemd/user/graphical-session.target.wants/{unit}").is_symlink())


class DeviceTests(unittest.TestCase):
    def test_only_a_listed_name_is_allowed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            devices = Path(folder) / "devices"
            self.assertFalse(tunnel.device_allowed("adb-phone-20", devices))  # No list, no one
            devices.write_text("# lost: adb-phone-21\nadb-phone-20\n")
            self.assertTrue(tunnel.device_allowed("adb-phone-20", devices))
            self.assertFalse(tunnel.device_allowed("adb-phone-21", devices))
            self.assertFalse(tunnel.device_allowed(None, devices))


@unittest.skipUnless(shutil.which("openssl"), "needs openssl")
class RelayTests(unittest.TestCase):
    """The relay on loopback ports, a fake app (the protocol AArch64_setup's app
    speaks) and a fake adbd that echoes."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = Path(tempfile.mkdtemp())
        f = cls.folder
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=test ca",
                "-addext", "basicConstraints=critical,CA:TRUE", "-keyout", f / "ca.key", "-out", f / "ca.crt")
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=clipboard_sync",
                "-keyout", f / "hub.key", "-out", f / "hub.crt")
        for name in ("adb-phone-20", "pi-phone-20"):
            openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", f"/CN={name}",
                    "-keyout", f / f"{name}.key", "-out", f / f"{name}.csr")
            openssl("x509", "-req", "-in", f / f"{name}.csr", "-CA", f / "ca.crt", "-CAkey", f / "ca.key",
                    "-CAcreateserial", "-days", "2", "-out", f / f"{name}.crt")
        (f / "devices").write_text("adb-phone-20\n")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.folder)

    def setUp(self) -> None:
        f = self.folder
        self.relay = tunnel.Relay(tunnel.server_context(str(f / "hub.crt"), str(f / "hub.key"), str(f / "ca.crt")),
                                  devices=f / "devices", keepalive_s=0.2, wait_s=1.0)
        self.phones = socket.create_server(("127.0.0.1", 0))
        self.adb = socket.create_server(("127.0.0.1", 0))
        self.adbd = socket.create_server(("127.0.0.1", 0))
        for target, listener in ((self.relay.serve_phone, self.phones), (self.relay.serve_adb, self.adb),
                                 (self.echo, self.adbd)):
            threading.Thread(target=target, args=(listener,), daemon=True).start()
        threading.Thread(target=self.relay.ping_forever, daemon=True).start()
        self.addCleanup(lambda: [s.close() for s in (self.phones, self.adb, self.adbd)])

    @staticmethod
    def echo(listener: socket.socket) -> None:
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return

            def serve(c: socket.socket) -> None:
                with c:
                    while data := c.recv(4096):
                        c.sendall(data)

            threading.Thread(target=serve, args=(conn,), daemon=True).start()

    def standby(self, name: str = "adb-phone-20") -> ssl.SSLSocket:
        """One standby connection of the phone's app, as it opens it."""
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname = False
        context.load_verify_locations(self.folder / "hub.crt")
        context.load_cert_chain(self.folder / f"{name}.crt", self.folder / f"{name}.key")
        conn = context.wrap_socket(socket.create_connection(self.phones.getsockname()))
        self.addCleanup(conn.close)
        return conn

    def app(self, name: str = "adb-phone-20") -> None:
        """The app: a standby that, on GO, opens the next one and joins adbd."""

        def run() -> None:
            try:
                conn = self.standby(name)
            except OSError:
                return  # The test is over
            try:
                while (byte := conn.recv(1)) == tunnel.KEEPALIVE:
                    pass
            except OSError:
                return
            if byte != tunnel.GO:
                return
            threading.Thread(target=run, daemon=True).start()
            try:
                tunnel.pipe(conn, socket.create_connection(self.adbd.getsockname()))
            except OSError:
                conn.close()

        threading.Thread(target=run, daemon=True).start()

    def adb_session(self, payload: bytes = b"CNXN host::\n") -> bytes:
        with socket.create_connection(self.adb.getsockname(), timeout=5) as conn:
            conn.sendall(payload)
            received = b""
            try:
                while len(received) < len(payload):
                    data = conn.recv(4096)
                    if not data:
                        break
                    received += data
            except ConnectionResetError:
                pass  # Closed with our bytes unread: closed all the same
            return received

    def test_adb_reaches_adbd_through_the_phone(self) -> None:
        self.app()
        self.assertEqual(self.adb_session(), b"CNXN host::\n")

    def test_each_adb_connection_gets_a_standby_of_its_own(self) -> None:
        self.app()
        for n in range(3):
            self.assertEqual(self.adb_session(f"session {n}".encode()), f"session {n}".encode())

    def test_adb_is_closed_when_no_phone_waits(self) -> None:
        start = time.monotonic()
        self.assertEqual(self.adb_session(), b"")
        self.assertGreaterEqual(time.monotonic() - start, 0.9)

    def test_adb_waits_for_a_phone_that_comes_a_moment_later(self) -> None:
        threading.Timer(0.3, self.app).start()
        self.assertEqual(self.adb_session(), b"CNXN host::\n")

    def test_a_certificate_not_in_the_list_gets_nothing(self) -> None:
        self.app("pi-phone-20")  # Clipboard Sync's authority, but not listed here
        self.assertEqual(self.adb_session(), b"")

    def test_the_standby_hears_a_keepalive(self) -> None:
        conn = self.standby()
        conn.settimeout(3)
        self.assertEqual(conn.recv(1), tunnel.KEEPALIVE)

    def test_a_new_standby_replaces_the_one_before(self) -> None:
        old = self.standby()
        old.settimeout(3)
        self.assertEqual(old.recv(1), tunnel.KEEPALIVE)  # Accepted
        self.standby()
        try:
            while old.recv(1) == tunnel.KEEPALIVE:
                pass  # Until the relay closes it: b"" ends the loop
        except TimeoutError:
            self.fail("the old standby is still open")
        except (OSError, ssl.SSLError):
            pass  # Closed abruptly: closed all the same


if __name__ == "__main__":
    unittest.main()
