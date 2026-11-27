import importlib
import importlib.util
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from config.hosts import HOSTS
from tests.test_build_smoke import _built_host
from util.testing import fake_build

# Always import step modules this way: `from step import x` can return the
# step *function* of the same name instead of the module.
app_services = importlib.import_module("step.nb_setup_app_services")

_UNIT = "/etc/systemd/user/x86-64-setup-syncthing.service"
_TRAY_UNIT = "/etc/systemd/user/x86-64-setup-syncthingtray.service"

_SCRIPT = Path(__file__).parents[1] / "config/syncthing/syncthing_configure.py"
_spec = importlib.util.spec_from_file_location("syncthing_configure", _SCRIPT)
configure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(configure)


class FakeApi:
    """Syncthing's configuration, changed by the calls the script makes."""

    def __init__(self, devices=(), folders=()) -> None:
        self.tables = {
            "config/devices": list(devices), "config/folders": list(folders),
        }
        self.writes = []

    def __call__(self, method, path, body=None):
        if method == "GET":
            return self.tables[path]
        self.writes.append((method, path, body))


class SyncthingConfigureTests(unittest.TestCase):
    def test_fresh_syncthing_gets_devices_and_folders(self) -> None:
        with TemporaryDirectory() as directory:
            api = FakeApi()
            folders = {
                "a#b": (Path(directory), "sendonly"),
                "gone": (Path(directory) / "gone", "sendreceive"),
            }
            configure.apply_devices(api, {"phone": "ID1"})
            configure.apply_folders(api, {"phone": "ID1"}, folders)

        self.assertEqual(api.writes, [
            ("POST", "config/devices", {"deviceID": "ID1", "name": "phone"}),
            ("POST", "config/folders", {
                "id": "a#b", "label": "a#b", "path": directory,
                "type": "sendonly", "devices": [{"deviceID": "ID1"}],
            }),
        ])

    def test_existing_setup_is_left_alone_except_for_what_is_missing(self) -> None:
        own = {"deviceID": "SELF", "introducedBy": ""}
        api = FakeApi(
            [{"deviceID": "ID1", "name": "old"}, {"deviceID": "X", "name": "x"}],
            [{"id": "a#b", "devices": [own]}],
        )
        folders = {"a#b": (Path("/nowhere"), "sendonly")}
        configure.apply_devices(api, {"phone": "ID1"})
        configure.apply_folders(api, {"phone": "ID1"}, folders)

        self.assertEqual(api.writes, [
            ("PATCH", "config/devices/ID1", {"name": "phone"}),
            ("PATCH", "config/folders/a%23b", {"devices": [own, {"deviceID": "ID1"}]}),
        ])

    def test_phone_profiles_get_only_the_syncthing_folder(self) -> None:
        with TemporaryDirectory() as directory:
            api = FakeApi([], [{"id": "Syncthing", "devices": []}])
            folders = {
                "Syncthing": (Path(directory), "sendreceive"),
                "a#b": (Path(directory), "sendonly"),
            }
            configure.apply_folders(api, {"phone": "ID1", "phone-10": "ID2"}, folders)

        self.assertEqual(api.writes, [
            ("PATCH", "config/folders/Syncthing",
             {"devices": [{"deviceID": "ID1"}, {"deviceID": "ID2"}]}),
            ("POST", "config/folders", {
                "id": "a#b", "label": "a#b", "path": directory,
                "type": "sendonly", "devices": [{"deviceID": "ID1"}],
            }),
        ])

    def test_tailnet_devices_are_dialed_at_their_tailnet_address_first(self) -> None:
        api = FakeApi([{"deviceID": "ID9", "name": "s9", "addresses": ["dynamic"]}])
        configure.apply_devices(api, {"s9": "ID9", "s10": "ID10", "deck": "IDDECK"})

        self.assertEqual(api.writes, [
            ("PATCH", "config/devices/ID9",
             {"addresses": ["tcp://100.64.0.5:22000", "dynamic"]}),
            ("POST", "config/devices", {
                "deviceID": "ID10", "name": "s10",
                "addresses": ["tcp://100.64.0.6:22000", "dynamic"],
            }),
            ("POST", "config/devices", {"deviceID": "IDDECK", "name": "deck"}),
        ])

    def test_phone_profiles_are_dialed_at_their_own_port(self) -> None:
        self.assertEqual(
            configure.addresses("phone-10"), ["tcp://100.64.0.8:22110", "dynamic"],
        )

    def test_a_folder_moves_only_where_its_marker_is(self) -> None:
        with TemporaryDirectory() as directory:
            folders = {"a#b": (Path(directory), "sendonly")}
            known = {"id": "a#b", "path": "/old", "devices": [{"deviceID": "ID1"}]}
            api = FakeApi(folders=[known])
            configure.apply_folders(api, {"phone": "ID1"}, folders)
            self.assertEqual(api.writes, [])
            (Path(directory) / ".stfolder").mkdir()
            configure.apply_folders(api, {"phone": "ID1"}, folders)
            self.assertEqual(
                api.writes, [("PATCH", "config/folders/a%23b", {"path": directory})]
            )

    def test_tray_connection_is_private_and_kept(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "tray/syncthingtray.ini"
            configure.write_tray_connection(path, "http://x", "KEY")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            path.write_text("KEY and the user's settings")
            configure.write_tray_connection(path, "http://x", "KEY")
            self.assertIn("user's settings", path.read_text())

    def test_every_configured_folder_is_bound_into_the_sandbox(self) -> None:
        unit = (_SCRIPT.parent / "x86-64-setup-syncthing.service").read_text()
        for path, _ in configure.FOLDERS.values():
            self.assertIn(f'="-%h/{path.relative_to(configure.HOME)}"\n', unit)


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
                "/etc/systemd/user/x86-64-setup-proton-drive-ready.service.wants/"
                "x86-64-setup-syncthing.service"
            )
            self.assertEqual(
                str(link.readlink()), "../x86-64-setup-syncthing.service"
            )
            self.assertTrue((build.home() / "app/Syncthing").is_dir())
            self.assertTrue(
                build.path("/usr/local/bin/x86-64-setup-syncthing-configure").is_file()
            )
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
