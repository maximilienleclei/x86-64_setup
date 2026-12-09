import importlib.util
import subprocess
import unittest

from config.apps import APPS
from config.hosts import HOSTS
from config.loader import load_config
import step.nb_setup_app_services as services
from util.testing import fake_build
from util.shell import PROJECT_ROOT


def _load(path: str):
    spec = importlib.util.spec_from_file_location("fortivpn_" + path.split()[-1].split(".")[0], PROJECT_ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_login():
    return _load("config/app/FortiGate VPN/FortiGate VPN login.py")


def _has_webengine() -> bool:
    try:
        return importlib.util.find_spec("PyQt6.QtWebEngineCore") is not None
    except ModuleNotFoundError:
        return False


class FortiGateVpnTests(unittest.TestCase):
    def test_the_hosts_with_openfortivpn_also_get_the_login_window(self) -> None:
        with_vpn = []
        for host in HOSTS:
            packages = load_config(host).packages.extra
            self.assertNotIn("forticlient-vpn", packages, host)
            if "openfortivpn" in packages:
                with_vpn.append(host)
                self.assertIn("python-pyqt6-webengine", packages, host)
        self.assertEqual(sorted(with_vpn), ["desktop", "legion", "macbook"])

    def test_registered_with_its_three_commands(self) -> None:
        app = next(app for app in APPS if app.name == "FortiGate VPN")
        self.assertEqual(app.package, "openfortivpn")
        self.assertEqual(app.launcher, "fortivpn")
        for command, script in app.wrappers.items():
            self.assertTrue((PROJECT_ROOT / script).is_file(), command)

    def test_the_login_window_is_sandboxed_without_the_session_bus(self) -> None:
        signin = (PROJECT_ROOT / "config/app/FortiGate VPN/FortiGate VPN sign-in.sh").read_text()
        self.assertIn('--bind "$vpn_home" "$sandbox_home"', signin)
        self.assertIn("--unsetenv DBUS_SESSION_BUS_ADDRESS", signin)
        self.assertNotIn("sandbox_session_bus", signin)
        self.assertNotIn("/bus", signin)

    def test_the_sign_in_refuses_anything_but_a_host_name(self) -> None:
        signin = PROJECT_ROOT / "config/app/FortiGate VPN/FortiGate VPN sign-in.sh"
        for gateway in ("", "--pppd-plugin=/tmp/x.so", "vpn.example.org; reboot"):
            with self.subTest(gateway=gateway):
                result = subprocess.run(["bash", str(signin), gateway], capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)

    def test_the_tray_connects_through_sudo_with_the_cookie_on_its_input(self) -> None:
        tray = (PROJECT_ROOT / "config/app/FortiGate VPN/FortiGate VPN tray.py").read_text()
        # The cookie goes to the root helper through a pipe, never as an argument.
        self.assertIn('self.connection.start("sudo", ["-n", CONNECT, self.gateway])', tray)
        self.assertIn('self.connection.write((cookie + "\\n").encode())', tray)

    def test_the_tray_is_there_only_once_the_app_is_opened(self) -> None:
        # Shown from login, the icon sat in the tray of every host with the VPN
        # though it is seldom used: nothing starts it but the menu entry
        with fake_build() as build:
            for name in dir(services):
                if name.startswith("setup_") and "fortivpn" in name:
                    getattr(services, name)()
            for folder in ("/etc/systemd/user", "/etc/xdg/autostart", "/home/max/.config/autostart"):
                found = [p.name for p in build.path(folder).rglob("*") if "fortivpn" in p.name] if build.path(folder).exists() else []
                self.assertEqual(found, [], folder)
        self.assertFalse((PROJECT_ROOT / "config/fortivpn").exists())

    def test_the_root_helper_refuses_anything_but_a_host_name(self) -> None:
        helper = PROJECT_ROOT / "config/app/FortiGate VPN/FortiGate VPN connect.sh"
        for gateway in ("", "--pppd-plugin=/tmp/x.so", "vpn.example.org; reboot", "host:port", "-x"):
            with self.subTest(gateway=gateway):
                result = subprocess.run(["bash", str(helper), gateway], input="", capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)

    def test_the_root_helper_stops_openfortivpn_cleanly_on_hangup(self) -> None:
        helper = (PROJECT_ROOT / "config/app/FortiGate VPN/FortiGate VPN connect.sh").read_text()
        self.assertIn("trap stop HUP INT TERM", helper)
        self.assertIn('kill -INT "$vpn"', helper)
        self.assertIn("--cookie-on-stdin", helper)

    def test_menu_entry_asks_the_tray_to_connect(self) -> None:
        entry = (PROJECT_ROOT / "config/home/all/.local/share/applications/fortivpn.desktop").read_text()
        self.assertIn("Exec=/usr/local/bin/x86-64-setup-fortivpn --connect\n", entry)

    def test_the_tray_names_why_openfortivpn_stopped(self) -> None:
        tray = _load("config/app/FortiGate VPN/FortiGate VPN tray.py")
        output = "INFO:   Connected to gateway.\nERROR:  Could not authenticate to gateway. Please check the password\n"
        self.assertEqual(tray.last_error(output), "Could not authenticate to gateway. Please check the password")
        self.assertEqual(tray.last_error("INFO: bye\n"), "")
        self.assertTrue(tray.valid_gateway("vpnssl.example.com"))
        self.assertTrue(tray.valid_gateway("vpn.example.com:10443"))
        for gateway in ("", "vpn example", "vpn;reboot", "a:b:c", "--opt", "vpn.example.com:x"):
            self.assertFalse(tray.valid_gateway(gateway), gateway)

    @unittest.skipUnless(_has_webengine(), "python-pyqt6-webengine is not installed")
    def test_only_the_gateways_non_empty_session_cookie_counts(self) -> None:
        from PyQt6.QtNetwork import QNetworkCookie

        login = _load_login()

        def cookie(name: bytes, value: bytes, domain: str) -> QNetworkCookie:
            result = QNetworkCookie(name, value)
            result.setDomain(domain)
            return result

        host = "vpn.example.org"
        self.assertEqual(login.gateway_cookie(cookie(b"SVPNCOOKIE", b"abc", "vpn.example.org"), host), "abc")
        self.assertEqual(login.gateway_cookie(cookie(b"SVPNCOOKIE", b"abc", ".example.org"), host), "abc")
        self.assertIsNone(login.gateway_cookie(cookie(b"SVPNCOOKIE", b"", "vpn.example.org"), host))
        self.assertIsNone(login.gateway_cookie(cookie(b"SVPNCOOKIE", b"abc", "idp.example.com"), host))
        self.assertIsNone(login.gateway_cookie(cookie(b"session", b"abc", "vpn.example.org"), host))


if __name__ == "__main__":
    unittest.main()
