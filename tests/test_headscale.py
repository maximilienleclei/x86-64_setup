import importlib
import unittest
from unittest.mock import patch

from config.loader import load_config
from util.testing import fake_build

services = importlib.import_module("step.nb_setup_app_services")


class HeadscaleTests(unittest.TestCase):
    def test_installs_config_scripts_and_units(self) -> None:
        with patch.object(services, "PORKBUN_KEY") as key, fake_build() as build:
            key.is_file.return_value = True
            key.read_text.return_value = '{"apikey": "pk1_x", "secretapikey": "sk1_y"}'
            services.setup_headscale()
            root = build.root
            config = (root / "etc/headscale/config.yaml").read_text()
            self.assertIn(
                "server_url: https://headscale.maximilien.leclei.net:8443", config
            )
            self.assertIn("listen_addr: 0.0.0.0:8443", config)
            self.assertIn("path: /etc/headscale/acl.hujson", config)
            policy = (root / "etc/headscale/acl.hujson").read_text()
            self.assertIn('"src": ["tag:limited"]', policy)
            self.assertIn("/run/credentials/x86-64-setup-headscale.service/cert", config)
            for name in ("x86-64-setup-headscale-ddns", "x86-64-setup-headscale-cert"):
                self.assertEqual(
                    (root / "usr/local/bin" / name).stat().st_mode & 0o777, 0o755
                )
            for link in (
                "multi-user.target.wants/x86-64-setup-headscale.service",
                "timers.target.wants/x86-64-setup-headscale-ddns.timer",
                "timers.target.wants/x86-64-setup-headscale-cert.timer",
            ):
                self.assertTrue((root / "etc/systemd/system" / link).is_symlink(), link)
            secret = root / "etc/x86-64-setup/porkbun_api.json"
            self.assertEqual(secret.stat().st_mode & 0o777, 0o600)
            sysctl = (root / "etc/sysctl.d/90-tailscale-exit-node.conf").read_text()
            self.assertIn("net.ipv4.ip_forward = 1", sysctl)
            hook = root / "etc/NetworkManager/dispatcher.d/90-headscale-return-route"
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)

    def test_packages_are_on_the_desktop_only(self) -> None:
        for package in ("headscale", "lego", "miniupnpc"):
            self.assertIn(package, load_config("desktop").packages.extra)
            self.assertNotIn(package, load_config("legion").packages.extra)

    def test_state_is_persisted_on_the_desktop_only(self) -> None:
        for path in ("/var/lib/private/headscale", "/var/lib/x86-64-setup-headscale-cert"):
            self.assertIn(path, load_config("desktop").persisting_dirs)
            for host in ("legion", "macbook", "deck"):
                self.assertNotIn(path, load_config(host).persisting_dirs)




class ClipboardRelayTests(unittest.TestCase):
    def test_installs_script_and_enabled_user_unit(self) -> None:
        with fake_build() as build:
            services.setup_kdeconnect_clipboard_relay()
            root = build.root
            script = root / "usr/local/bin/x86-64-setup-clipboard-relay"
            self.assertEqual(script.stat().st_mode & 0o777, 0o755)
            self.assertIn("sendClipboard", script.read_text())
            unit = "x86-64-setup-clipboard-relay.service"
            self.assertIn(
                "wl-paste --type text --watch /usr/local/bin/x86-64-setup-clipboard-relay",
                (root / "etc/systemd/user" / unit).read_text(),
            )
            self.assertTrue(
                (
                    root / "etc/systemd/user/graphical-session.target.wants" / unit
                ).is_symlink()
            )


if __name__ == "__main__":
    unittest.main()
