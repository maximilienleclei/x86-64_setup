import importlib
import importlib.util
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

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

    def test_only_retroarch_and_the_rom_library_are_shared(self) -> None:
        # Files dropped for every device go through Clipboard Sync now
        self.assertEqual(
            set(configure.FOLDERS),
            {
                "consume#play#digital#app#RetroArch",
                "consume#play#digital#content",
            },
        )

    def test_devices_dial_in_and_old_tailnet_addresses_go(self) -> None:
        # On Proton VPN with lockdown, the devices can't be dialed: they dial the desktop
        api = FakeApi([{"deviceID": "ID9", "name": "s9", "addresses": ["tcp://100.64.0.5:22000", "dynamic"]}])
        configure.apply_devices(api, {"s9": "ID9", "s10": "ID10"})

        self.assertEqual(api.writes, [
            ("PATCH", "config/devices/ID9", {"addresses": ["dynamic"]}),
            ("POST", "config/devices", {"deviceID": "ID10", "name": "s10"}),
        ])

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
                api.writes, [("PATCH", "config/folders/a%23b", {"path": directory, "paused": False})]
            )

    def test_a_folder_that_sends_moves_once_what_it_sends_is_all_here(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            library, ignores, index = root / "content", root / "content.stignore", root / "index.sqlite"
            (library / "PS1/A").mkdir(parents=True)
            ignores.write_text("// sent\n!/PS1\n*\n")
            with closing(sqlite3.connect(index)) as db:
                db.execute("CREATE TABLE remote_nodes (uid TEXT, parentUid TEXT, relPath TEXT, name TEXT)")
                db.executemany("INSERT INTO remote_nodes VALUES (?, ?, ?, ?)", [
                    ("p", "c", "content/PS1", "PS1"), ("a", "p", "content/PS1/A", "A"), ("b", "p", "content/PS1/B", "B")])
                db.commit()
            folders = {"a#b": (library, "sendonly")}
            known = {"id": "a#b", "path": "/old", "paused": True, "devices": [{"deviceID": "ID1"}]}
            with patch.object(configure, "CLOUD", root), patch.object(configure, "PROTON_DRIVE_INDEX", index):
                api = FakeApi(folders=[known])
                configure.apply_folders(api, {"phone": "ID1"}, folders, retired=set(), ignores={"a#b": ignores})
                # B isn't here yet: the devices would delete it, so the folder stays where it was, paused
                self.assertEqual([w for w in api.writes if "paused" in str(w)], [])
                self.assertFalse((library / ".stfolder").exists())
                (library / "PS1/B").mkdir()
                configure.apply_folders(api, {"phone": "ID1"}, folders, retired=set(), ignores={"a#b": ignores})
            self.assertIn(("PATCH", "config/folders/a%23b", {"path": str(library), "paused": False}), api.writes)
            self.assertTrue((library / ".stfolder").is_dir())
            self.assertEqual((library / ".stignore").read_text(), "// sent\n!/PS1\n*\n")

    def test_retired_folders_are_removed_before_their_successors_are_added(self) -> None:
        with TemporaryDirectory() as directory:
            folders = {"new": (Path(directory), "sendreceive")}
            known = {"id": "old#x", "path": directory, "devices": [{"deviceID": "ID1"}]}
            api = FakeApi(folders=[known, {"id": "kept", "devices": []}])
            configure.apply_folders(api, {"phone": "ID1"}, folders, retired={"old#x", "absent"})

        self.assertEqual(api.writes, [
            ("DELETE", "config/folders/old%23x", None),
            ("POST", "config/folders", {
                "id": "new", "label": "new", "path": directory,
                "type": "sendreceive", "devices": [{"deviceID": "ID1"}],
            }),
        ])

    def test_the_ignore_file_is_written_before_its_folder_is_added(self) -> None:
        with TemporaryDirectory() as directory:
            folder, source = Path(directory) / "RetroArch", Path(directory) / "RetroArch.stignore"
            folder.mkdir()
            source.write_text("/logs\n")
            api = FakeApi()
            configure.apply_folders(
                api, {"phone": "ID1"}, {"a": (folder, "sendreceive")}, retired=set(), ignores={"a": source}
            )
            self.assertEqual((folder / ".stignore").read_text(), "/logs\n")
            self.assertEqual([write[0] for write in api.writes], ["POST"])
            # A change in the repository's file wins over the folder's copy
            source.write_text("/temp\n")
            configure.apply_folders(
                api, {"phone": "ID1"}, {"a": (folder, "sendreceive")}, retired=set(), ignores={"a": source}
            )
            self.assertEqual((folder / ".stignore").read_text(), "/temp\n")

    def test_retroarchs_ignore_file_is_installed(self) -> None:
        self.assertEqual(
            set(configure.IGNORES), {"consume#play#digital#app#RetroArch", "consume#play#digital#content"}
        )
        self.assertTrue((_SCRIPT.parent / "RetroArch.stignore").is_file())

    def test_retired_folders_are_not_configured_ones(self) -> None:
        self.assertFalse(configure.RETIRED_FOLDERS & set(configure.FOLDERS))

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
            app_services.setup_syncthing("max", ["19941203 PlayStation", "20041121 Nintendo DS"])

            # Only the platforms the devices emulate are sent of the game library
            self.assertEqual(build.read("/usr/local/share/x86-64-setup/syncthing/content.stignore").splitlines()[2:],
                             ["!/19941203 PlayStation", "!/20041121 Nintendo DS", "*"])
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
            app_services.setup_syncthing("max", [])

            unit = build.read(_TRAY_UNIT)
            self.assertIn("ExecStart=/usr/bin/syncthingtray", unit)
            self.assertIn(
                "Environment=XDG_CONFIG_HOME=%h/app/Syncthing/.config", unit
            )
            link = build.path(
                "/etc/systemd/user/graphical-session.target.wants/"
                "x86-64-setup-syncthingtray.service"
            )
            self.assertTrue(link.is_symlink())
            self.assertFalse((build.home() / "app/SyncthingTray").exists())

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
