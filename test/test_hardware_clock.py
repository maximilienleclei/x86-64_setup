import importlib
import importlib.machinery
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from config.hosts import HOSTS
from config.loader import load_config
from util.testing import fake_build

j_configure_system = importlib.import_module("build.j_configure_system")
SCRIPT = Path(__file__).resolve().parents[1] / "config/system/timezone/x86-64-setup-timezone"


def _timezone_script():
    loader = importlib.machinery.SourceFileLoader("x86_64_setup_timezone", str(SCRIPT))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class HardwareClockTests(unittest.TestCase):
    def test_the_hardware_clock_keeps_local_time_as_windows_does_and_the_build_never_writes_it(self) -> None:
        with fake_build() as build:
            j_configure_system._set_timezone()

            self.assertEqual(build.read("/etc/adjtime").splitlines()[2], "LOCAL")
            self.assertEqual(build.chroot_commands, [])

    def test_shutdown_writes_the_clock_in_local_time_once_the_networks_time_came(self) -> None:
        with fake_build() as build:
            j_configure_system._install_timezone_follower()
            unit = build.read("/etc/systemd/system/x86-64-setup-timezone-restore.service")
        self.assertIn("ExecStop=/usr/local/bin/x86-64-setup-timezone save", unit)
        self.assertIn("Conflicts=shutdown.target", unit)

        script = _timezone_script()
        with tempfile.TemporaryDirectory() as tmp:
            flag = Path(tmp) / "synchronized"
            with mock.patch.object(script, "SYNCHRONIZED", flag), mock.patch.object(script.subprocess, "run") as run:
                script.save_clock()
                run.assert_not_called()  # The clock's own time, wrong or not, is kept
                flag.touch()
                script.save_clock()
                run.assert_called_once_with(["hwclock", "--systohc", "--localtime"], check=True)


class TimezoneFollowerTests(unittest.TestCase):
    def test_it_runs_on_each_network_joined_and_its_zone_is_set_again_at_boot(self) -> None:
        with fake_build() as build:
            j_configure_system._install_timezone_follower()

            self.assertTrue(os.access(build.path("/usr/local/bin/x86-64-setup-timezone"), os.X_OK))
            geoclue = build.read("/etc/geoclue/conf.d/90-x86-64-setup-timezone.conf")
            self.assertIn("[x86-64-setup-timezone]\nallowed=true\nsystem=true", geoclue)
            self.assertIn("[ip]\nenable=false", geoclue)  # Through the VPN: the VPN server's country
            dispatcher = "/etc/NetworkManager/dispatcher.d/90-x86-64-setup-timezone"
            self.assertTrue(os.access(build.path(dispatcher), os.X_OK))
            self.assertIn("== up ]]", build.read(dispatcher))
            self.assertIn("systemctl start --no-block x86-64-setup-timezone.service", build.read(dispatcher))
            self.assertFalse(Path(build.path("/etc/systemd/system/x86-64-setup-timezone.timer")).exists())
            restore = build.read("/etc/systemd/system/x86-64-setup-timezone-restore.service")
            self.assertIn("Before=time-set.target", restore)
            self.assertEqual(build.chroot_commands, [
                "systemctl enable x86-64-setup-timezone-restore.service"])

    def test_the_zone_is_the_nearest_zones_city(self) -> None:
        script = _timezone_script()
        for (lat, lon), zone in {(48.85, 2.35): "Europe/Paris", (35.68, 139.69): "Asia/Tokyo",
                                 (49.28, -123.12): "America/Vancouver", (43.65, -79.38): "America/Toronto",
                                 (45.5, -73.57): "America/Toronto"}.items():
            self.assertEqual(script.nearest_zone(lat, lon), zone, (lat, lon))

    def test_the_country_is_the_one_most_access_points_say(self) -> None:
        script = _timezone_script()
        heard = ("BSS 0c:ac:8a:7f:3c:de(on wlo1)\n\tCountry: CA\tEnvironment: bogus\n"
                 "BSS e8:d2:ff:af:a6:ae(on wlo1)\n\tCountry: CA\tEnvironment: Indoor/Outdoor\n"
                 "BSS 34:60:f9:3c:79:b2(on wlo1)\n\tCountry: US\tEnvironment: Indoor/Outdoor\n"
                 "BSS 11:22:33:44:55:66(on wlo1)\n\tSSID: no country\n")
        self.assertEqual(script.wifi_country([heard]), "CA")
        self.assertIsNone(script.wifi_country(["BSS a\n\tCountry: FR\tEnvironment: Indoor\n"]))  # One alone
        self.assertIsNone(script.wifi_country(["\tCountry: FR\n\tCountry: FR\n\tCountry: DE\n\tCountry: DE\n"]))
        self.assertIsNone(script.wifi_country(["\tCountry: XX\n\tCountry: XX\n\tCountry: 00\n"]))  # No country
        self.assertIsNone(script.wifi_country([""]))

    def test_a_countrys_zones(self) -> None:
        script = _timezone_script()
        self.assertEqual(script.country_zones("FR"), ["Europe/Paris"])
        canada = script.country_zones("CA")
        self.assertIn("America/Toronto", canada)
        self.assertIn("America/Vancouver", canada)
        # Detroit is nearer to Windsor than Toronto is, but Canada's zones only
        self.assertEqual(script.nearest_zone(42.30, -83.03, country="CA"), "America/Toronto")

    def test_zone_tab_coordinates_in_both_spellings(self) -> None:
        script = _timezone_script()
        self.assertAlmostEqual(script._coordinate("+4339", 2), 43.65)
        self.assertAlmostEqual(script._coordinate("-0791523", 3), -(79 + 15 / 60 + 23 / 3600))

    def test_a_zone_set_is_saved_the_clock_saved_apart(self) -> None:
        script = _timezone_script()
        with tempfile.TemporaryDirectory() as tmp:
            script.SAVED, script.ASKED = Path(tmp) / "zone", Path(tmp) / "asked"
            with mock.patch.object(script, "current_zone", lambda: "America/Toronto"):
                script.set_zone("America/Toronto")
            self.assertEqual(script.SAVED.read_text(), "America/Toronto\n")

    def test_its_saved_zone_is_persisted(self) -> None:
        script = _timezone_script()
        for host in HOSTS:
            self.assertIn(str(script.SAVED.parent), load_config(host).persisting_dirs, host)


if __name__ == "__main__":
    unittest.main()
