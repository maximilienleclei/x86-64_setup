import importlib.util
import subprocess
import unittest

from config.apps import APPS
from config.hosts import HOSTS
from config.loader import load_config
from util.shell import PROJECT_ROOT


def _load_login():
    spec = importlib.util.spec_from_file_location("fortivpn_login", PROJECT_ROOT / "app/FortiGate VPN login.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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
        launcher = (PROJECT_ROOT / "app/FortiGate VPN.sh").read_text()
        self.assertIn('--bind "$vpn_home" "$sandbox_home"', launcher)
        self.assertIn("--unsetenv DBUS_SESSION_BUS_ADDRESS", launcher)
        self.assertNotIn("sandbox_session_bus", launcher)
        self.assertNotIn("/bus", launcher)
        # The cookie goes to the root helper through a pipe, never as an argument.
        self.assertIn(
            'printf \'%s\\n\' "$cookie" | sudo -n /usr/local/bin/x86-64-setup-fortivpn-connect "$gateway"',
            launcher,
        )

    def test_the_root_helper_refuses_anything_but_a_host_name(self) -> None:
        helper = PROJECT_ROOT / "app/FortiGate VPN connect.sh"
        for gateway in ("", "--pppd-plugin=/tmp/x.so", "vpn.example.org; reboot", "host:port"):
            with self.subTest(gateway=gateway):
                result = subprocess.run(["bash", str(helper), gateway], input="", capture_output=True, text=True)
                self.assertEqual(result.returncode, 2)

    def test_the_root_helper_stops_openfortivpn_cleanly_on_hangup(self) -> None:
        helper = (PROJECT_ROOT / "app/FortiGate VPN connect.sh").read_text()
        self.assertIn("trap stop HUP INT TERM", helper)
        self.assertIn('kill -INT "$vpn"', helper)
        self.assertIn("--cookie-on-stdin", helper)

    def test_menu_entry_opens_a_terminal(self) -> None:
        entry = (PROJECT_ROOT / "home_file/all/.local/share/applications/fortivpn.desktop").read_text()
        self.assertIn("Exec=konsole --separate -e /usr/local/bin/x86-64-setup-fortivpn\n", entry)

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
