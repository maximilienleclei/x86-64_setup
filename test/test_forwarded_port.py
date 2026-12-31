import base64
import hashlib
import importlib
import importlib.util
import re
import socket
import struct
import threading
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from test.fake_qbittorrent import FakeQBittorrent
from util.testing import fake_build

app_services = importlib.import_module("build.nb_setup_app_services")
PROJECT_ROOT = Path(__file__).parents[1]
_spec = importlib.util.spec_from_file_location(
    "forwarded_port", PROJECT_ROOT / "config/service/forwarded_port/forwarded_port.py"
)
ports = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ports)
OWN_TUNNEL = ports.OWN_TUNNEL  # The real one: patched below


class ForwardedPortTests(unittest.TestCase):
    def setUp(self) -> None:
        # qBittorrent shares the port with Nicotine+, whatever machine the tests run on.
        shared = patch.object(ports, "OWN_TUNNEL", Path("/nonexistent/x86-64-setup-nicotine-netns"))
        shared.start()
        self.addCleanup(shared.stop)

    def _answer(self, answer: bytes) -> int | None:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as server:
            server.bind(("127.0.0.1", 0))

            def reply() -> None:
                _, client = server.recvfrom(64)
                server.sendto(answer, client)

            thread = threading.Thread(target=reply)
            thread.start()
            port = ports.forwarded_port(server.getsockname())
            thread.join()
        return port

    def test_reads_the_gateways_answer(self) -> None:
        pack = struct.Struct("!BBHIHHI").pack
        self.assertEqual(self._answer(pack(0, 130, 0, 1, 59143, 59143, 60)), 59143)
        self.assertIsNone(self._answer(pack(0, 130, 2, 1, 0, 0, 0)))
        self.assertIsNone(self._answer(b"short"))

    def test_settings_are_set_without_losing_others(self) -> None:
        text = "[A]\nx=1\n\n[B]\nx = 2\ny=3\n"
        self.assertEqual(ports.set_key(text, "B", "x", "9"), "[A]\nx=1\n\n[B]\nx=9\ny=3\n")
        self.assertEqual(ports.set_key(text, "A", "z", "9"), "[A]\nx=1\n\nz=9\n[B]\nx = 2\ny=3\n")
        self.assertEqual(ports.set_key(text, "C", "z", "9"), text + "[C]\nz=9\n")

    def test_nicotine_gets_the_port_and_qbittorrent_lets_go_of_it(self) -> None:
        with TemporaryDirectory() as directory:
            config = Path(directory) / "config"
            config.write_text("[server]\nportrange = (2234, 2234)\nlogin = a\nupnp = True\n")
            with (
                patch.object(ports, "forwarded_port", return_value=4000),
                patch.object(ports, "set_qbittorrent_port") as set_port,
                patch.object(ports, "WANTED", Path(directory) / "wanted"),
                patch.object(ports, "STARTED", Path(directory) / "started"),
                patch.object(ports, "is_running", return_value=False),
            ):
                ports.prepare_nicotine(config)
            set_port.assert_called_once_with(ports.DEFAULT_PORT)
            self.assertEqual(config.read_text(), "[server]\nportrange=(4000, 4000)\nlogin = a\nupnp=False\n")

    def test_nicotine_starts_disconnected_at_login_only(self) -> None:
        with TemporaryDirectory() as directory:
            config = Path(directory) / "config"
            config.write_text("[server]\nauto_connect_startup = True\n")
            with (
                patch.object(ports, "forwarded_port", return_value=4000),
                patch.object(ports, "release") as release,
                patch.object(ports, "STARTED", Path(directory) / "started"),
                patch.object(ports, "is_running", return_value=False),
            ):
                for _ in range(2):  # Two logins without a start by hand between
                    ports.prepare_nicotine(config, at_login=True)
                    self.assertIn("auto_connect_startup=False\n", config.read_text())
                release.assert_not_called()  # qBittorrent keeps the port
                ports.prepare_nicotine(config)
                self.assertIn("auto_connect_startup=True\n", config.read_text())
                release.assert_called_once_with()
                # Turned off in its preferences: stays off.
                config.write_text("[server]\nauto_connect_startup = False\n")
                ports.prepare_nicotine(config, at_login=True)
                ports.prepare_nicotine(config)
                self.assertNotIn("True", config.read_text())

    def test_only_the_desktop_starts_them_at_login(self) -> None:
        for name in ("qBittorrent", "Nicotine+"):
            entry = f".config/autostart/{name}.desktop"
            self.assertFalse((PROJECT_ROOT / "config/home" / entry).exists())  # Every machine's
            files = sorted(PROJECT_ROOT.glob(f"config/host/*/home/{entry}"))
            self.assertEqual([f.relative_to(PROJECT_ROOT / "config/host").parts[0] for f in files], ["desktop"])

    def _qbittorrent(self, nicotine: bool) -> tuple[str, int, str, int]:
        with TemporaryDirectory() as directory:
            conf, secret = Path(directory) / "conf", Path(directory) / "secret"
            conf.write_text("[BitTorrent]\na=1\n\n[Preferences]\nWebUI\\Enabled=false\n")
            with (
                patch.object(ports, "forwarded_port", return_value=4000),
                patch.object(ports, "is_running", return_value=False),
                patch.object(ports, "nicotine_has_it", return_value=nicotine),
                patch.object(ports, "PASSWORD_FILE", secret),
            ):
                ports.prepare_qbittorrent(conf)
            return (conf.read_text(), conf.stat().st_mode & 0o777,
                    secret.read_text(), secret.stat().st_mode & 0o777)

    def test_qbittorrent_gets_the_port_unless_nicotine_has_it(self) -> None:
        text, mode, password, secret_mode = self._qbittorrent(nicotine=False)
        self.assertIn("Session\\Port=4000\n", text)
        webui = text.split("[WebUI]\n", 1)[1].split("\n[", 1)[0]
        for line in ("Address=127.0.0.1", "LocalHostAuth=true", "Enabled=true", "Username=admin"):
            self.assertIn(line + "\n", webui)
        salt, digest = re.search(r"Password_PBKDF2=\"@ByteArray\((.+):(.+)\)\"", webui).groups()
        self.assertEqual(  # The password the service logs in with is the one qBittorrent checks
            hashlib.pbkdf2_hmac("sha512", password.encode(), base64.b64decode(salt), 100000, 64),
            base64.b64decode(digest),
        )
        self.assertNotIn("WebUI\\", text)  # qBittorrent < 5.3's keys, which it would migrate
        self.assertNotIn(password, text)
        self.assertEqual((mode, secret_mode), (0o600, 0o600))
        self.assertIn(f"Session\\Port={ports.DEFAULT_PORT}\n", self._qbittorrent(nicotine=True)[0])

    def _web(self, directory: str, password: str = "secret"):
        secret = Path(directory) / "secret"
        secret.write_text(password)
        web = FakeQBittorrent()
        web.answers["app/preferences"] = '{"listen_port": 4000}'
        return secret, web

    def test_qbittorrent_s_port_is_kept_current_with_one_login(self) -> None:
        with TemporaryDirectory() as directory:
            secret, web = self._web(directory)
            with web, patch.object(ports, "WEBUI", web.url), patch.object(ports, "PASSWORD_FILE", secret):
                interface = ports.WebInterface()
                for _ in range(20):  # More checks than qBittorrent keeps logins: the others' would go
                    self.assertTrue(ports.set_qbittorrent_port(4000, interface))
                self.assertEqual(web.logins, 1)
                web.forget_all()  # Forgotten anyway: logged in again
                self.assertTrue(ports.set_qbittorrent_port(5000, interface))
                self.assertEqual(web.logins, 2)
                self.assertEqual(web.requests[-1], "app/setPreferences")
                web.password = "new"  # qBittorrent started again
                secret.write_text("new")
                self.assertTrue(ports.set_qbittorrent_port(4000, interface))
                self.assertEqual(web.logins, 3)

    def test_a_refused_password_isnt_tried_again_for_an_hour(self) -> None:
        with TemporaryDirectory() as directory:
            secret, web = self._web(directory, "wrong")
            clock = [0.0]
            with (web, patch.object(ports, "WEBUI", web.url), patch.object(ports, "PASSWORD_FILE", secret),
                  patch.object(ports.time, "monotonic", lambda: clock[0])):
                interface = ports.WebInterface()
                for _ in range(5):  # As many as qBittorrent's ban takes
                    self.assertFalse(ports.set_qbittorrent_port(4000, interface))
                self.assertEqual(web.logins, 1)
                clock[0] = ports.REFUSED_WAIT
                self.assertFalse(ports.set_qbittorrent_port(4000, interface))
                self.assertEqual(web.logins, 2)
                secret.write_text("secret")  # Another password: tried at once
                self.assertTrue(ports.set_qbittorrent_port(4000, interface))
                self.assertEqual(web.logins, 3)

    def test_nicotine_has_it_while_connected_or_about_to_be(self) -> None:
        with TemporaryDirectory() as directory:
            wanted = Path(directory) / "wanted"
            me = Path("/proc/self")
            with patch.object(ports, "WANTED", wanted), patch.object(
                ports, "processes", return_value=[me]
            ):
                self.assertFalse(ports.nicotine_has_it())  # Disconnected
                with socket.socket() as server:
                    server.bind(("127.0.0.1", 0))
                    server.listen()
                    self.assertTrue(ports.nicotine_has_it())  # Connected
                self.assertFalse(ports.nicotine_has_it())
                wanted.touch()
                self.assertTrue(ports.nicotine_has_it())  # Wants to connect
            with patch.object(ports, "WANTED", wanted), patch.object(
                ports, "processes", return_value=[]
            ):
                self.assertFalse(ports.nicotine_has_it())  # Closed

    def test_qbittorrent_lets_go_when_nicotine_cannot_listen(self) -> None:
        with patch.object(ports, "release") as release:
            ports.watch(["Listening on port: 5\n", "Cannot listen on port 5. Ensure\n"])
        release.assert_called_once_with()

    def test_launchers_and_the_service_use_it(self) -> None:
        for app in ("Nicotine+", "qBittorrent"):
            launcher = (PROJECT_ROOT / f"config/app/{app}/{app}.sh").read_text()
            self.assertIn("x86-64-setup-forwarded-port", launcher)
        with fake_build() as build:
            app_services.setup_forwarded_port()
            self.assertEqual(
                build.path("/usr/local/bin/x86-64-setup-forwarded-port").stat().st_mode & 0o777, 0o755
            )
            link = "/etc/systemd/user/graphical-session.target.wants/x86-64-setup-forwarded-port.service"
            self.assertTrue(build.path(link).is_symlink())


class OwnTunnelTests(unittest.TestCase):
    """Where Nicotine+ has a Proton VPN tunnel of its own (the desktop): the main one's port is qBittorrent's."""

    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        marker = self.directory / "netns"
        marker.touch()
        own = patch.object(ports, "OWN_TUNNEL", marker)
        own.start()
        self.addCleanup(own.stop)

    def test_nicotine_takes_nothing_from_qbittorrent(self) -> None:
        config = self.directory / "config"
        config.write_text("[server]\nportrange = (2234, 2234)\n")
        with (
            patch.object(ports, "forwarded_port", return_value=4000),
            patch.object(ports, "set_qbittorrent_port") as set_port,
            patch.object(ports, "WANTED", self.directory / "wanted"),
            patch.object(ports, "STARTED", self.directory / "started"),
            patch.object(ports, "is_running", return_value=False),
        ):
            ports.prepare_nicotine(config)  # In its tunnel: that tunnel's port
            ports.watch(["Cannot listen on port 4000. Ensure\n"])
        set_port.assert_not_called()
        self.assertIn("portrange=(4000, 4000)\n", config.read_text())

    def test_qbittorrent_keeps_the_main_port_whatever_nicotine_does(self) -> None:
        conf, secret = self.directory / "conf", self.directory / "secret"
        conf.write_text("[BitTorrent]\n")
        with (
            patch.object(ports, "forwarded_port", return_value=5000),
            patch.object(ports, "is_running", return_value=False),
            patch.object(ports, "nicotine_has_it", return_value=True),
            patch.object(ports, "PASSWORD_FILE", secret),
        ):
            ports.prepare_qbittorrent(conf)
        self.assertIn("Session\\Port=5000\n", conf.read_text())

    def test_the_main_service_gives_qbittorrent_the_port_and_leaves_nicotine_be(self) -> None:
        with (
            patch.object(ports, "forwarded_port", return_value=5000),
            patch.object(ports, "nicotine_has_it", return_value=True),
            patch.object(ports, "set_qbittorrent_port") as set_port,
            patch.object(ports, "tell_nicotine") as tell,
            patch.object(ports.time, "sleep", side_effect=[None, StopIteration]),
            self.assertRaises(StopIteration),
        ):
            ports.run()
        self.assertEqual(set_port.call_count, 2)
        tell.assert_not_called()

    def test_the_tunnel_s_service_tells_of_another_port_and_ends_once_unanswered(self) -> None:
        started = self.directory / "started"
        started.write_text("5000")
        answers = iter([5000, 6000, None, 6000] + [None] * ports.TUNNEL_TRIES)
        with (
            patch.object(ports, "forwarded_port", lambda: next(answers)),
            patch.object(ports, "STARTED", started),
            patch.object(ports, "is_running", return_value=True),
            patch.object(ports.subprocess, "run") as notify,
            patch.object(ports.time, "sleep"),
            self.assertRaises(SystemExit),
        ):
            ports.run_in_tunnel()
        self.assertEqual(notify.call_count, 1)  # 6000, once
        self.assertIn("(6000)", notify.call_args.args[0][-1])
        self.assertIsNone(next(answers, None))  # Every answer asked for

    def test_the_build_installs_it_with_its_configuration_only(self) -> None:
        secret = self.directory / "nicotine_wireguard.conf"
        with fake_build() as build, patch.object(app_services, "NICOTINE_WIREGUARD", secret):
            app_services.setup_nicotine_tunnel()
            self.assertFalse(build.path(str(OWN_TUNNEL)).exists())
            secret.write_text("[Interface]\nAddress = 10.2.0.2/32\n")
            app_services.setup_nicotine_tunnel()
            conf = build.path("/etc/x86-64-setup/wg-nicotine.conf")
            self.assertEqual(conf.stat().st_mode & 0o777, 0o600)
            # The launcher and this script know it from this file.
            self.assertEqual(build.path(str(OWN_TUNNEL)).stat().st_mode & 0o777, 0o755)
            self.assertIn(str(OWN_TUNNEL), (PROJECT_ROOT / "config/app/Nicotine+/Nicotine+.sh").read_text())
            for link in (
                "/etc/systemd/system/multi-user.target.wants/x86-64-setup-nicotine-tunnel.service",
                "/etc/systemd/user/graphical-session.target.wants/x86-64-setup-nicotine-port.service",
            ):
                self.assertTrue(build.path(link).is_symlink(), link)
