import importlib
import importlib.util
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from config.hosts import HOSTS
from test.test_build_smoke import _built_host
from util.shell import PROJECT_ROOT
from util.testing import fake_build

# Always import step modules this way: `from build import x` can return the
# step *function* of the same name instead of the module.
app_services = importlib.import_module("build.nb_setup_app_services")

_UNIT = "/etc/systemd/user/x86-64-setup-syncthing.service"
_TRAY_UNIT = "/etc/systemd/user/x86-64-setup-syncthingtray.service"

_SCRIPT = Path(__file__).parents[1] / "config/app/Syncthing/syncthing_configure.py"
_spec = importlib.util.spec_from_file_location("syncthing_configure", _SCRIPT)
configure = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(configure)


def _NO_REALIZE(path: Path) -> None:
    pass


def _SAME(path: Path) -> Path:
    return path


def _VIEW(path: Path) -> Path:
    return Path("/view") / path.name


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
            realized = []
            configure.apply_devices(api, {"phone": "ID1"})
            configure.apply_folders(api, {"phone": "ID1"}, folders, views=_VIEW, realize=realized.append)

        self.assertEqual(realized, [Path(directory)])
        self.assertEqual(api.writes, [
            ("POST", "config/devices", {"deviceID": "ID1", "name": "phone"}),
            ("POST", "config/folders", {
                "id": "a#b", "label": "a#b", "path": str(_VIEW(Path(directory))),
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
        known = api.tables["config/folders"][0]
        known["path"] = str(_VIEW(Path("/nowhere")))
        configure.apply_devices(api, {"phone": "ID1"})
        configure.apply_folders(api, {"phone": "ID1"}, folders, views=_VIEW)

        self.assertEqual(api.writes, [
            ("PATCH", "config/devices/ID1", {"name": "phone"}),
            ("PATCH", "config/folders/a%23b", {"devices": [own, {"deviceID": "ID1"}]}),
        ])

    def test_a_folder_for_some_devices_only_goes_to_them(self) -> None:
        own = {"deviceID": "SELF", "introducedBy": ""}
        api = FakeApi([], [{"id": "e", "path": "/view/e",
                            "devices": [own, {"deviceID": "T"}, {"deviceID": "P"}, {"deviceID": "HAND"}]}])
        with patch.dict(configure.FOLDER_DEVICES, {"e": {"tablet"}}):
            configure.apply_folders(api, {"tablet": "T", "phone": "P"}, {"e": (Path("/e"), "sendreceive")},
                                    retired=set(), ignores={}, views=_VIEW)
        self.assertEqual(api.writes, [
            ("PATCH", "config/folders/e", {"devices": [own, {"deviceID": "T"}, {"deviceID": "HAND"}]}),
        ])

    def test_eden_goes_to_the_tablet_only(self) -> None:
        self.assertEqual(configure.FOLDER_DEVICES, {"consume#play#digital#app#Eden": {"tablet"}})

    def test_only_retroarch_eden_and_the_rom_library_are_shared(self) -> None:
        # Files dropped for every device go through Clipboard Sync now
        self.assertEqual(
            set(configure.FOLDERS),
            {
                "consume#play#digital#app#RetroArch",
                "consume#play#digital#app#Eden",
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
            realized = []
            configure.apply_folders(api, {"phone": "ID1"}, folders, views=_VIEW, realize=realized.append)
            self.assertEqual((api.writes, realized), ([], []))
            (Path(directory) / ".stfolder").mkdir()
            configure.apply_folders(api, {"phone": "ID1"}, folders, views=_VIEW, realize=realized.append)
            # Paused while names are realized, then it looks through the view
            self.assertEqual(api.writes, [
                ("PATCH", "config/folders/a%23b", {"paused": True}),
                ("PATCH", "config/folders/a%23b", {"path": str(_VIEW(Path(directory))), "paused": False}),
            ])
            self.assertEqual(realized, [Path(directory)])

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
                configure.apply_folders(api, {"phone": "ID1"}, folders, retired=set(), ignores={"a#b": ignores}, realize=_NO_REALIZE, views=_SAME)
                # B isn't here yet: the devices would delete it, so the folder stays where it was, paused
                self.assertEqual([w for w in api.writes if "paused" in str(w)], [])
                self.assertFalse((library / ".stfolder").exists())
                (library / "PS1/B").mkdir()
                configure.apply_folders(api, {"phone": "ID1"}, folders, retired=set(), ignores={"a#b": ignores}, realize=_NO_REALIZE, views=_SAME)
            self.assertIn(("PATCH", "config/folders/a%23b", {"path": str(library), "paused": False}), api.writes)
            self.assertTrue((library / ".stfolder").is_dir())
            self.assertEqual((library / ".stignore").read_text(), "// sent\n!/PS1\n*\n")

    def test_retired_folders_are_removed_before_their_successors_are_added(self) -> None:
        with TemporaryDirectory() as directory:
            folders = {"new": (Path(directory), "sendreceive")}
            known = {"id": "old#x", "path": directory, "devices": [{"deviceID": "ID1"}]}
            api = FakeApi(folders=[known, {"id": "kept", "devices": []}])
            configure.apply_folders(api, {"phone": "ID1"}, folders, retired={"old#x", "absent"}, realize=_NO_REALIZE, views=_SAME)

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
                api, {"phone": "ID1"}, {"a": (folder, "sendreceive")}, retired=set(), ignores={"a": source}, realize=_NO_REALIZE, views=_SAME
            )
            self.assertEqual((folder / ".stignore").read_text(), "/logs\n")
            self.assertEqual([write[0] for write in api.writes], ["POST"])
            # A change in the repository's file wins over the folder's copy
            source.write_text("/temp\n")
            configure.apply_folders(
                api, {"phone": "ID1"}, {"a": (folder, "sendreceive")}, retired=set(), ignores={"a": source}, realize=_NO_REALIZE, views=_SAME
            )
            self.assertEqual((folder / ".stignore").read_text(), "/temp\n")

    def test_every_shared_folder_has_its_ignore_file(self) -> None:
        self.assertEqual(set(configure.IGNORES), set(configure.FOLDERS))
        self.assertTrue((_SCRIPT.parent / "RetroArch.stignore").is_file())
        self.assertTrue((_SCRIPT.parent / "Eden.stignore").is_file())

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

    def test_a_chosen_platform_is_sent_as_far_as_kept_here(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            library, ignores, index, chosen = (root / "content", root / "content.stignore",
                                               root / "index.sqlite", root / "content.chosen")
            (library / "PS1/A").mkdir(parents=True)
            (library / "PS2/Kept").mkdir(parents=True)
            ignores.write_text("// sent\n.proton-drive-tmp-*\n!/PS1\n!/PS2\n*\n")
            chosen.write_text("PS2\n")
            with closing(sqlite3.connect(index)) as db:
                db.execute("CREATE TABLE remote_nodes (uid TEXT, parentUid TEXT, relPath TEXT, name TEXT)")
                db.executemany("INSERT INTO remote_nodes VALUES (?, ?, ?, ?)", [
                    ("p", "c", "content/PS1", "PS1"), ("a", "p", "content/PS1/A", "A"),
                    ("q", "c", "content/PS2", "PS2"), ("k", "q", "content/PS2/Kept", "Kept"),
                    ("n", "q", "content/PS2/Not kept", "Not kept")])
                db.commit()
            with patch.object(configure, "CLOUD", root):
                self.assertTrue(configure.every_sent_folder_here(library, ignores, index, chosen))
                chosen.write_text("")
                self.assertFalse(configure.every_sent_folder_here(library, ignores, index, chosen))

    def test_every_folder_is_scanned_hourly_its_changes_told_by_the_watcher(self) -> None:
        folder_id = "consume#play#digital#app#RetroArch"
        with TemporaryDirectory() as directory:
            api = FakeApi()
            configure.apply_folders(api, {"phone": "ID1"}, {folder_id: (Path(directory), "sendreceive")},
                                    retired=set(), ignores={}, realize=_NO_REALIZE, views=_SAME)
            self.assertNotIn("rescanIntervalS", api.writes[0][2])  # Syncthing's default: the hour
            # The minute it had before the watcher goes back to the hour
            api = FakeApi(folders=[{"id": folder_id, "path": directory, "devices": [{"deviceID": "ID1"}],
                                    "rescanIntervalS": 60}])
            configure.apply_folders(api, {"phone": "ID1"}, {folder_id: (Path(directory), "sendreceive")},
                                    retired=set(), ignores={}, realize=_NO_REALIZE, views=_SAME)
            self.assertEqual(api.writes, [("PATCH", "config/folders/consume%23play%23digital%23app%23RetroArch",
                                           {"rescanIntervalS": 3600})])

    def test_a_change_in_the_real_folder_is_its_top_folder_changed(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "19830715 Family Computer").mkdir()
            (root / ".stversions/old").mkdir(parents=True)
            changes = configure.Changes({"lib": root})
            self.assertEqual(changes.wait(0.1), set())
            (root / "19830715 Family Computer/Dragon Quest.nes").write_bytes(b"x")
            self.assertEqual(changes.wait(1), {("lib", "19830715 Family Computer")})
            # A folder made since is watched too, as deep as it goes
            (root / "19941203 PlayStation/Game: One").mkdir(parents=True)
            changes.wait(1)
            while changes.wait(0.1):
                pass
            (root / "19941203 PlayStation/Game: One/Game.cue").write_text("x")
            self.assertEqual(changes.wait(1), {("lib", "19941203 PlayStation")})
            # Syncthing's own files and Proton Drive's downloads in progress are no change
            (root / "19830715 Family Computer/.syncthing.Dragon Quest.nes.tmp").write_bytes(b"x")
            (root / "19830715 Family Computer/.proton-drive-tmp-1").write_bytes(b"x")
            (root / ".stversions/old/a").write_bytes(b"x")
            self.assertEqual(changes.wait(0.2), set())
            # A file at the top is a top entry too
            (root / "a.txt").write_text("x")
            self.assertEqual(changes.wait(1), {("lib", "a.txt")})
            # A folder moved: what is below it is found at its new path
            (root / "19941203 PlayStation/Game: One").rename(root / "19830715 Family Computer/Game")
            changes.wait(1)
            while changes.wait(0.1):
                pass
            (root / "19830715 Family Computer/Game/Game.cue").write_text("y")
            self.assertEqual(changes.wait(1), {("lib", "19830715 Family Computer")})

    def test_the_scan_is_of_the_top_folder_as_the_view_shows_it(self) -> None:
        with TemporaryDirectory() as directory:
            view = Path(directory)
            (view / "19830715 Family Computer").mkdir()
            api = FakeApi()
            configure.scan(api, "a#b", "19830715 Family Computer", view)
            configure.scan(api, "a#b", "Name: Shown Otherwise", view)  # The view has it as "Name∶ ..."
            configure.scan(api, "a#b", "", view)
            self.assertEqual([write[:2] for write in api.writes], [
                ("POST", "db/scan?folder=a%23b&sub=19830715%20Family%20Computer"),
                ("POST", "db/scan?folder=a%23b"),
                ("POST", "db/scan?folder=a%23b"),
            ])

    def test_the_watcher_runs_with_syncthing(self) -> None:
        with fake_build() as build:
            app_services.setup_syncthing("max", [])

            unit = build.read("/etc/systemd/user/x86-64-setup-syncthing-scan.service")
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-syncthing-configure --watch", unit)
            self.assertIn("BindsTo=x86-64-setup-syncthing.service", unit)
            link = build.path("/etc/systemd/user/x86-64-setup-syncthing.service.wants/"
                              "x86-64-setup-syncthing-scan.service")
            self.assertEqual(str(link.readlink()), "../x86-64-setup-syncthing-scan.service")
            self.assertFalse(build.path("/etc/systemd/user/x86-64-setup-syncthing-scan.timer").exists())

    def test_syncthing_binds_to_every_configured_folders_view(self) -> None:
        unit = (_SCRIPT.parent / "x86-64-setup-syncthing.service").read_text()
        needs = {line.split("=", 1)[0]: line.split("=", 1)[1].split()
                 for line in unit.splitlines() if line.startswith(("After=x86-64-setup-syncthing-view", "BindsTo="))}
        for path, _ in configure.FOLDERS.values():
            relative = str(path.relative_to(configure.HOME))
            instance = f"x86-64-setup-syncthing-view@{relative.replace('/', '-')}.service"
            self.assertNotIn("-", relative.replace("/", ""))  # Else systemd-escape writes it otherwise
            self.assertIn(instance, needs["After"])
            self.assertIn(instance, needs["BindsTo"])
            self.assertEqual(configure.view_of(path), configure.HOME / "app/Syncthing/view" / path.name)
        self.assertNotIn("consume", unit.split("[Service]")[1])  # Only the views, inside its own home


class SyncthingTests(unittest.TestCase):
    def test_service_is_installed_enabled_and_sandboxed(self) -> None:
        with fake_build() as build:
            app_services.setup_syncthing("max", ["19941203 PlayStation", "20041121 Nintendo DS"],
                                         ["20000304 PlayStation 2"])

            # Only the platforms the devices emulate are sent of the game library (the chosen
            # ones as far as kept here), never a download in progress
            self.assertEqual(build.read("/usr/local/share/x86-64-setup/syncthing/content.stignore").splitlines()[3:],
                             [".proton-drive-tmp-*", "!/19941203 PlayStation", "!/20041121 Nintendo DS",
                              "!/20000304 PlayStation 2", "*"])
            self.assertEqual(build.read("/usr/local/share/x86-64-setup/syncthing/content.chosen"),
                             "20000304 PlayStation 2\n")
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
            self.assertTrue(build.path("/usr/local/bin/x86-64-setup-syncthing-view").is_file())
            for ignores in ("RetroArch", "Eden"):
                self.assertTrue(build.path(f"/usr/local/share/x86-64-setup/syncthing/{ignores}.stignore").is_file())
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-syncthing-view",
                          build.read("/etc/systemd/user/x86-64-setup-syncthing-view@.service"))
            self.assertIn(
                "chown max:max /home/max/app/Syncthing", build.chroot_commands
            )

    def test_the_android_saves_history_is_kept_from_the_checkout(self) -> None:
        with fake_build() as build:
            app_services.setup_syncthing("max", [])

            unit = build.read("/etc/systemd/user/x86-64-setup-retroarch-watch.service")
            folder = unit.split("WorkingDirectory=")[1].splitlines()[0]
            module = unit.split("ExecStart=/usr/bin/python -m ")[1].splitlines()[0]
            relative = Path(folder).relative_to("/home/max/produce/x86-64_setup")
            self.assertTrue((PROJECT_ROOT / relative / (module.replace(".", "/") + ".py")).is_file())
            link = build.path("/etc/systemd/user/default.target.wants/x86-64-setup-retroarch-watch.service")
            self.assertEqual(str(link.readlink()), "../x86-64-setup-retroarch-watch.service")

    def test_the_android_playlists_are_rewritten_from_the_checkout_at_each_change(self) -> None:
        with fake_build() as build:
            app_services.setup_syncthing("max", [])

            unit = build.read("/etc/systemd/user/x86-64-setup-android-playlists.service")
            folder = unit.split("WorkingDirectory=")[1].splitlines()[0]
            module, flag = unit.split("ExecStart=/usr/bin/python -m ")[1].splitlines()[0].split()
            self.assertEqual(flag, "--watch")
            # The main checkout's Digital Play Interface (this checkout's, its files the same)
            relative = Path(folder).relative_to("/home/max/produce/x86-64_setup")
            self.assertTrue((PROJECT_ROOT / relative / (module.replace(".", "/") + ".py")).is_file())
            link = build.path("/etc/systemd/user/default.target.wants/x86-64-setup-android-playlists.service")
            self.assertEqual(str(link.readlink()), "../x86-64-setup-android-playlists.service")
            self.assertFalse(build.path("/etc/systemd/user/x86-64-setup-android-playlists.timer").exists())
            # Sent with RetroArch's folder: its ignore file leaves only the devices' own playlists out
            ignores = (PROJECT_ROOT / "config/app/Syncthing/RetroArch.stignore").read_text().splitlines()
            self.assertIn("/playlists", ignores)
            self.assertFalse([line for line in ignores if "device_playlists" in line
                              and not line.endswith(("/logs", "/builtin")) and not line.startswith("//")])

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
