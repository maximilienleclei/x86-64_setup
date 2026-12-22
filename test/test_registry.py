"""Consistency checks for the registries in ``config/``.

These test fail when an entry in ``config/apps.py`` or ``config/hosts.py``
does not match the files and package lists in the repository. The failure
message says which entry to fix.
"""

import unittest
from pathlib import Path

from config.apps import APPS, app_wrappers
from config.hosts import HOSTS, TAILSCALE_HOSTS
from config.loader import load_config
from util.testing import fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _host_packages() -> dict[str, set[str]]:
    """Return every package installed on each host."""
    packages = {}
    # load_config() probes the hardware through run_cmd(); keep that inert.
    with fake_build():
        for host in HOSTS:
            config = load_config(host)
            packages[host] = set(config.packages.core) | set(config.packages.extra)
    return packages


class AppRegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.host_packages = _host_packages()
        cls.all_packages = set().union(*cls.host_packages.values())

    def test_app_names_are_unique(self) -> None:
        names = [app.name for app in APPS]
        self.assertEqual(len(names), len(set(names)))

    def test_wrapper_commands_are_unique_across_apps(self) -> None:
        commands = [command for app in APPS for command in app.wrappers]
        duplicates = {name for name in commands if commands.count(name) > 1}
        self.assertFalse(
            duplicates, f"commands registered by more than one app: {duplicates}"
        )
        self.assertEqual(len(commands), len(app_wrappers()))

    def test_every_wrapper_script_exists(self) -> None:
        for command, script in app_wrappers().items():
            with self.subTest(command=command):
                self.assertTrue(
                    (PROJECT_ROOT / script).is_file(),
                    f"config/apps.py: wrapper script {script} does not exist",
                )

    def test_every_package_is_installed_on_some_host(self) -> None:
        for app in APPS:
            if app.package is None:
                continue
            with self.subTest(app=app.name):
                self.assertIn(
                    app.package,
                    self.all_packages,
                    f"config/apps.py: {app.name} names package {app.package}, "
                    "which is in no package list (config/base.toml, "
                    "config/host/*/*.toml, config/emulator.toml)",
                )

    def test_every_launcher_has_a_desktop_file_and_a_package(self) -> None:
        for app in APPS:
            if app.launcher is None:
                continue
            with self.subTest(app=app.name):
                self.assertIsNotNone(
                    app.package,
                    f"config/apps.py: {app.name} sets launcher but no package",
                )
                entry = f".local/share/applications/{app.launcher}.desktop"
                matches = [
                    *PROJECT_ROOT.glob(f"config/home/{entry}"),
                    *PROJECT_ROOT.glob(f"config/host/*/home/{entry}"),
                ]
                self.assertTrue(
                    matches,
                    f"config/apps.py: {app.name} sets launcher={app.launcher!r} "
                    f"but neither config/home/ nor config/host/*/home/ has .local/share/applications/"
                    f"{app.launcher}.desktop does not exist",
                )


class DesktopFileNameTests(unittest.TestCase):
    def test_no_menu_entry_has_a_space_in_its_file_name(self) -> None:
        """Plasma's taskbar finds an app's entry from the name its launch ran under
        (app-<entry>@...service), where a space is escaped: such an entry's window had no icon."""
        entries = [*PROJECT_ROOT.glob("config/home/.local/share/applications/*.desktop"),
                   *PROJECT_ROOT.glob("config/host/*/home/.local/share/applications/*.desktop")]
        self.assertTrue(entries)
        self.assertEqual([str(e.relative_to(PROJECT_ROOT)) for e in entries if " " in e.name], [])


class HardCodedUserTests(unittest.TestCase):
    def test_configured_user_matches_the_hard_coded_home(self) -> None:
        """app/*.sh and several config/home/ entries contain /home/max."""
        with fake_build():
            username = load_config(HOSTS[0]).username
        self.assertEqual(
            username,
            "max",
            "Changing the user name also requires replacing /home/max in "
            "app/, config/home/ and config/ (rg -n '/home/max').",
        )


class HostRegistryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.host_packages = _host_packages()

    def test_every_host_has_a_config_file(self) -> None:
        configured = {
            path.stem for path in (PROJECT_ROOT / "config/host").glob("*/*.toml")
        }
        self.assertEqual(configured, set(HOSTS))

    def test_tailscale_hosts_install_tailscale(self) -> None:
        for host in TAILSCALE_HOSTS:
            self.assertIn("tailscale", self.host_packages[host], host)


if __name__ == "__main__":
    unittest.main()
