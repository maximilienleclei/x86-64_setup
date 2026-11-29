import importlib.machinery
import importlib.util
import importlib
import json
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

from util.testing import fake_build

services = importlib.import_module("step.nb_setup_app_services")


_PATH = Path(__file__).parents[1] / "app/AndroidScreen.py"
_loader = importlib.machinery.SourceFileLoader("android_screen", str(_PATH))
_spec = importlib.util.spec_from_loader(_loader.name, _loader)
screen = importlib.util.module_from_spec(_spec)
sys.modules[_loader.name] = screen  # dataclasses look the module up
_loader.exec_module(screen)


class FakeAdb:
    """adb, tailscale and the devices they reach.

    ``reachable`` maps an address to the model adb finds there.
    """

    def __init__(self, connected=(), reachable=None, mdns=(), tailnet=None):
        self.connected = dict(connected)  # serial -> "model:X usb:1-2" etc.
        self.reachable = reachable or {}
        self.mdns = list(mdns)
        self.tailnet = tailnet or {}
        self.disconnected = []

    def tailnet_status(self):
        peers = {
            name: {
                "DNSName": f"{name}.tailnet.example.",
                "Online": True,
                "TailscaleIPs": [ip, "fd7a::1"],
            }
            for name, ip in self.tailnet.items()
        }
        return json.dumps({"Peer": peers})

    def __call__(self, *command, timeout=10):
        args = command[1:]
        if args == ("devices", "-l"):
            lines = [f"{s} device {a}" for s, a in self.connected.items()]
            return "List of devices attached\n" + "\n".join(lines) + "\n"
        if args == ("mdns", "services"):
            lines = ["\t".join(service) for service in self.mdns]
            return "List of discovered mdns services\n" + "\n".join(lines) + "\n"
        if args[0] == "connect":
            if args[1] in self.reachable:
                self.connected[args[1]] = f"model:{self.reachable[args[1]]}"
            return ""
        if args[0] == "disconnect":
            self.disconnected.append(args[1])
            self.connected.pop(args[1], None)
            return ""
        if args[0] == "-s":
            return "" if args[1] in self.connected else None
        raise AssertionError(command)


def best(device, adb, open_hosts=()):
    status = {screen.TAILNET_STATUS: adb.tailnet_status()}
    with (
        mock.patch.object(screen, "run", adb),
        mock.patch.object(screen, "open_hosts", lambda: list(open_hosts)),
        mock.patch.dict(os.environ, status),
    ):
        return screen.best_serial(screen.DEVICES[device])


class AndroidScreenTests(unittest.TestCase):
    def test_usb_cable_wins(self):
        adb = FakeAdb(
            connected={
                "100.64.0.7:5555": "model:SM_X810",
                "192.168.2.9:5555": "model:SM_X810",
                "R52": "usb:1-2 product:x model:SM_X810",
            }
        )
        self.assertEqual(best("tablet", adb), "R52")

    def test_home_network_before_tailnet(self):
        adb = FakeAdb(
            connected={"100.64.0.7:5555": "model:SM_X810"},
            reachable={"192.168.2.9:5555": "SM_X810", "100.64.0.7:5555": "SM_X810"},
            mdns=[("adb-R52", "_adb._tcp", "192.168.2.9:5555")],
            tailnet={"tablet": "100.64.0.7"},
        )
        self.assertEqual(best("tablet", adb), "192.168.2.9:5555")

    def test_other_devices_found_on_the_way_are_disconnected(self):
        adb = FakeAdb(
            reachable={"192.168.2.5:5555": "SM_G960F", "192.168.2.6:5555": "SM_G973F"},
            mdns=[
                ("adb-A", "_adb._tcp", "192.168.2.5:5555"),
                ("adb-B", "_adb._tcp", "192.168.2.6:5555"),
            ],
        )
        self.assertEqual(best("s10", adb), "192.168.2.6:5555")
        self.assertEqual(adb.disconnected, ["192.168.2.5:5555"])

    def test_tailnet_away_from_home(self):
        adb = FakeAdb(
            reachable={"100.64.0.5:5555": "SM_G960F"},
            tailnet={"s9": "100.64.0.5", "s10": "100.64.0.6"},
        )
        self.assertEqual(best("s9", adb), "100.64.0.5:5555")

    def test_paired_wireless_debugging_connection_is_reused(self):
        serial = "adb-3919-x._adb-tls-connect._tcp"
        adb = FakeAdb(
            connected={serial: "model:Pixel_8"},
            mdns=[("adb-3919-x", "_adb-tls-connect._tcp", "192.168.2.48:40000")],
        )
        self.assertEqual(best("pixel8", adb), serial)

    def test_a_stale_mdns_address_is_passed_over_for_the_scanned_one(self):
        # The Pixel moved to another address with a profile switch; mDNS
        # still gives the old one.
        adb = FakeAdb(
            reachable={"192.168.2.26:5555": "Pixel_8", "192.168.2.47:5555": "SM_G960F"},
            mdns=[("adb-3919", "_adb._tcp", "192.168.2.25:5555")],
        )
        serial = best("pixel8", adb, open_hosts=["192.168.2.26", "192.168.2.47"])
        self.assertEqual(serial, "192.168.2.26:5555")

    def test_other_devices_found_by_the_scan_are_disconnected(self):
        adb = FakeAdb(reachable={"192.168.2.47:5555": "SM_G960F", "192.168.2.26:5555": "Pixel_8"})
        self.assertEqual(best("pixel8", adb, open_hosts=["192.168.2.47", "192.168.2.26"]), "192.168.2.26:5555")
        self.assertEqual(adb.disconnected, ["192.168.2.47:5555"])

    def test_not_found(self):
        self.assertIsNone(best("tv", FakeAdb()))

    def test_every_device_has_a_menu_entry(self):
        apps = Path(__file__).parents[1] / "home_file/all/.local/share/applications"
        for key in screen.DEVICES:
            entry = (apps / f"android-screen-{key}.desktop").read_text()
            self.assertIn(
                f"Exec=/usr/local/bin/x86-64-setup-scrcpy {key}\n", entry
            )


class AdbServerTests(unittest.TestCase):
    def test_server_runs_with_its_home_in_app(self):
        with fake_build() as build:
            services.setup_adb_server()

            unit = build.read("/etc/systemd/user/x86-64-setup-adb-server.service")
            self.assertIn("Environment=HOME=%h/app/adb\n", unit)
            self.assertIn("TemporaryFileSystem=%h:ro\n", unit)
            wants = build.path(
                "/etc/systemd/user/default.target.wants/x86-64-setup-adb-server.service"
            )
            self.assertTrue(wants.is_symlink())

    def test_server_replaces_a_stray_one_and_survives_kill_server(self):
        with fake_build() as build:
            services.setup_adb_server()

            unit = build.read("/etc/systemd/user/x86-64-setup-adb-server.service")
            self.assertIn("ExecStartPre=-/usr/bin/adb kill-server\n", unit)
            self.assertIn("Restart=always\n", unit)


if __name__ == "__main__":
    unittest.main()
