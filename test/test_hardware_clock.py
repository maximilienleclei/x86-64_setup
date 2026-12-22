import importlib
import importlib.machinery
import importlib.util
import os
import unittest
from pathlib import Path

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


class TimezoneFollowerTests(unittest.TestCase):
    def test_it_runs_every_hour_and_its_zone_is_set_again_at_boot(self) -> None:
        with fake_build() as build:
            j_configure_system._install_timezone_follower()

            self.assertTrue(os.access(build.path("/usr/local/bin/x86-64-setup-timezone"), os.X_OK))
            geoclue = build.read("/etc/geoclue/conf.d/90-x86-64-setup-timezone.conf")
            self.assertIn("[x86-64-setup-timezone]\nallowed=true\nsystem=true", geoclue)
            self.assertIn("[ip]\nenable=false", geoclue)  # Through the VPN: the VPN server's country
            timer = build.read("/etc/systemd/system/x86-64-setup-timezone.timer")
            self.assertIn("OnUnitActiveSec=1h", timer)
            restore = build.read("/etc/systemd/system/x86-64-setup-timezone-restore.service")
            self.assertIn("Before=time-set.target", restore)
            self.assertEqual(build.chroot_commands, [
                "systemctl enable x86-64-setup-timezone.timer x86-64-setup-timezone-restore.service"])

    def test_the_zone_is_the_nearest_zones_city(self) -> None:
        script = _timezone_script()
        for (lat, lon), zone in {(48.85, 2.35): "Europe/Paris", (35.68, 139.69): "Asia/Tokyo",
                                 (49.28, -123.12): "America/Vancouver", (43.65, -79.38): "America/Toronto",
                                 (45.5, -73.57): "America/Toronto"}.items():
            self.assertEqual(script.nearest_zone(lat, lon), zone, (lat, lon))

    def test_zone_tab_coordinates_in_both_spellings(self) -> None:
        script = _timezone_script()
        self.assertAlmostEqual(script._coordinate("+4339", 2), 43.65)
        self.assertAlmostEqual(script._coordinate("-0791523", 3), -(79 + 15 / 60 + 23 / 3600))

    def test_its_saved_zone_is_persisted(self) -> None:
        script = _timezone_script()
        for host in HOSTS:
            self.assertIn(str(script.SAVED.parent), load_config(host).persisting_dirs, host)


if __name__ == "__main__":
    unittest.main()
