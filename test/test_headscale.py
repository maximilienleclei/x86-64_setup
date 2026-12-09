from pathlib import Path
import importlib
import unittest
from unittest.mock import patch

from config.loader import load_config
from util.testing import fake_build

services = importlib.import_module("build.nb_setup_app_services")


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
            self.assertNotIn("tag:limited", policy)  # Only the computers are on the tailnet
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
            timer = (root / "etc/systemd/system/x86-64-setup-headscale-cert.timer").read_text()
            self.assertIn("OnUnitActiveSec=7d\n", timer)  # Weekly: lego renews 30 days ahead
            secret = root / "etc/x86-64-setup/porkbun_api.json"
            self.assertEqual(secret.stat().st_mode & 0o777, 0o600)
            sysctl = (root / "etc/sysctl.d/90-tailscale-exit-node.conf").read_text()
            self.assertIn("net.ipv4.ip_forward = 1", sysctl)
            hook = root / "etc/NetworkManager/dispatcher.d/90-headscale-return-route"
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)

    def test_the_router_forwards_and_the_reply_route_cover_the_same_ports(self) -> None:
        import importlib.util
        import re
        root = Path(__file__).parents[1]
        spec = importlib.util.spec_from_file_location("headscale_ddns", root / "config/app/Headscale/headscale_ddns.py")
        ddns = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ddns)
        hook = (root / "config/host/desktop/NetworkManager/dispatcher.d/90-headscale-return-route").read_text()
        marked = re.search(r"tcp dport \{ ([0-9, ]+) \}", hook).group(1)
        # Syncthing too: the devices on Proton VPN reach the desktop only through the internet
        self.assertEqual({p.strip() for p in marked.split(",")}, set(ddns.PORTS))
        self.assertIn("22000", ddns.PORTS)
        # Jellyfin's proxy, for the same devices
        self.assertIn("8920", ddns.PORTS)

    def test_the_certificate_script_has_every_command_it_runs(self) -> None:
        # Without jq it failed at its first line and the certificate was never renewed
        from config.loader import load_config
        from util.testing import fake_build
        with fake_build():
            packages = load_config("desktop").packages.extra
        for command in ("lego", "jq"):
            self.assertIn(command, packages)

    def test_state_folder_is_left_to_systemd(self) -> None:
        with patch.object(services, "PORKBUN_KEY") as key, fake_build() as build:
            key.is_file.return_value = False
            # What the package's tmpfiles entry made at install (pacman's hook)
            build.path("/var/lib/headscale").mkdir(parents=True)
            services.setup_headscale()
            # DynamicUser= links it to /var/lib/private/headscale itself: a real
            # folder there and the service never starts.
            self.assertFalse(build.path("/var/lib/headscale").exists())
            masked = build.path("/etc/tmpfiles.d/headscale.conf")
            self.assertEqual(str(masked.readlink()), "/dev/null")

    def test_a_state_folder_with_something_in_it_stops_the_build(self) -> None:
        with patch.object(services, "PORKBUN_KEY") as key, fake_build() as build:
            key.is_file.return_value = False
            build.path("/var/lib/headscale").mkdir(parents=True)
            (build.path("/var/lib/headscale") / "db.sqlite").write_text("")
            with self.assertRaises(OSError):
                services.setup_headscale()
            self.assertTrue((build.path("/var/lib/headscale") / "db.sqlite").exists())

    def test_packages_are_on_the_desktop_only(self) -> None:
        for package in ("headscale", "lego", "miniupnpc"):
            self.assertIn(package, load_config("desktop").packages.extra)
            self.assertNotIn(package, load_config("legion").packages.extra)

    def test_state_is_persisted_on_the_desktop_only(self) -> None:
        for path in ("/var/lib/private/headscale", "/var/lib/x86-64-setup-headscale-cert"):
            self.assertIn(path, load_config("desktop").persisting_dirs)
            for host in ("legion", "macbook", "deck"):
                self.assertNotIn(path, load_config(host).persisting_dirs)




if __name__ == "__main__":
    unittest.main()
