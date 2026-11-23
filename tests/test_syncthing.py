import importlib
import unittest

from config.hosts import HOSTS
from tests.test_build_smoke import _built_host
from util.testing import fake_build

# Always import step modules this way: `from step import x` can return the
# step *function* of the same name instead of the module.
app_services = importlib.import_module("step.nb_setup_app_services")

_UNIT = "/etc/systemd/user/x86-64-setup-syncthing.service"
_TRAY_UNIT = "/etc/systemd/user/x86-64-setup-syncthingtray.service"


class SyncthingTests(unittest.TestCase):
    def test_service_is_installed_enabled_and_sandboxed(self) -> None:
        with fake_build() as build:
            app_services.setup_syncthing("max")

            unit = build.read(_UNIT)
            self.assertIn("ExecStart=/usr/bin/syncthing serve", unit)
            self.assertIn("--home=%h/app/Syncthing", unit)
            # The rest of the home stays out of a network-facing service.
            self.assertIn("TemporaryFileSystem=%h:ro", unit)
            link = build.path(
                "/etc/systemd/user/default.target.wants/"
                "x86-64-setup-syncthing.service"
            )
            self.assertEqual(
                str(link.readlink()), "../x86-64-setup-syncthing.service"
            )
            self.assertTrue((build.home() / "app/Syncthing").is_dir())
            self.assertIn(
                "chown max:max /home/max/app/Syncthing", build.chroot_commands
            )

    def test_tray_starts_with_the_session_and_keeps_its_settings(self) -> None:
        with fake_build() as build:
            app_services.setup_syncthing("max")

            unit = build.read(_TRAY_UNIT)
            self.assertIn("ExecStart=/usr/bin/syncthingtray", unit)
            self.assertIn(
                "Environment=XDG_CONFIG_HOME=%h/app/SyncthingTray/.config", unit
            )
            link = build.path(
                "/etc/systemd/user/graphical-session.target.wants/"
                "x86-64-setup-syncthingtray.service"
            )
            self.assertTrue(link.is_symlink())
            self.assertTrue((build.home() / "app/SyncthingTray").is_dir())

    def test_only_the_desktop_runs_syncthing_with_its_package(self) -> None:
        for host in HOSTS:
            with self.subTest(host=host), _built_host(host) as (build, config):
                installed = build.path(_UNIT).is_file()
                self.assertEqual(installed, host == "desktop")
                for package in ("syncthing", "syncthingtray"):
                    self.assertEqual(package in config.packages.extra, installed)
                self.assertEqual(build.path(_TRAY_UNIT).is_file(), installed)


if __name__ == "__main__":
    unittest.main()
