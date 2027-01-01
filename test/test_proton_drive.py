import fnmatch
import http.server
import itertools
import importlib
import json
import importlib.util
import socket
import sqlite3
import sys
import tempfile
import threading
import unittest
from configparser import ConfigParser
from pathlib import Path
from unittest.mock import patch

from config.config import ProtonDriveSetup
from config.hosts import HOSTS
from config.loader import load_config
from util.testing import fake_build

app_services = importlib.import_module("build.nb_setup_app_services")
install_packages = importlib.import_module("build.h_install_packages")
proton_drive = importlib.import_module("build.hc_proton_drive")

_ROOT = Path(__file__).parents[1]
_READY = "x86-64-setup-proton-drive-ready.service"
_DROPIN = "/etc/systemd/user/proton_drive.service.d/10-x86-64-setup.conf"


def _load_ready_script():
    spec = importlib.util.spec_from_file_location(
        "proton_drive_ready", _ROOT / "config/app/Proton Drive/system/proton_drive_ready.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_DEFAULT_IGNORED = set(_load_ready_script().IGNORED)


class ProtonDriveTests(unittest.TestCase):
    def test_every_host_has_the_package_and_keeps_its_state(self) -> None:
        for host in HOSTS:
            with fake_build():
                config = load_config(host)
            with self.subTest(host=host):
                self.assertIn(proton_drive.PROTON_DRIVE_PACKAGE, config.packages.extra)

    def test_each_host_includes_this_repository_and_what_it_keeps(self) -> None:
        for host in HOSTS:
            with fake_build():
                setup = load_config(host).proton_drive
                included, listed = setup.include, setup.listed
            with self.subTest(host=host):
                # Every machine builds itself from this checkout, with its private/secrets/
                self.assertIn("produce/x86-64_setup", included)
                self.assertEqual(len(included), len(set(included)))
                # The game library's platform folders list the games: each one kept or not by
                # Digital Play Interface, never the whole library (more than any disk)
                self.assertEqual(listed, ["consume/play/digital/content/*"])
                self.assertFalse([p for p in included if p.startswith("consume/play/digital/content")])
                # The shows are more than a machine needs
                self.assertFalse([p for p in included if p.startswith("consume/watch/content") or p == "consume/watch"])
        # games.tsv is in the checkout now (the Digital Play Interface's data/)
        every = ["produce/x86-64_setup", "consume/play/digital/app/RetroArch", "consume/play/digital/app/Ludusavi"]
        with fake_build():
            selection = {host: load_config(host).proton_drive.include for host in HOSTS}
        self.assertEqual(selection["deck"], every)
        self.assertEqual(selection["macbook"], [*every, "exist"])
        self.assertEqual(selection["legion"], [*every, "exist"])
        self.assertEqual(selection["desktop"][:len(every) + 1], [*every, "exist"])
        self.assertIn("consume/app/Jellyfin", selection["desktop"])

    def test_package_is_built_from_this_repositorys_code(self) -> None:
        recipe = (_ROOT / "config/app/Proton Drive/package" / proton_drive.PROTON_DRIVE_PACKAGE / "PKGBUILD").read_text()
        # The code next to the recipe (build/hc_proton_drive.py puts it there), nothing downloaded
        self.assertIn('cp -a "$startdir/proton_drive" "$srcdir/proton_drive"', recipe)
        self.assertNotIn("source=", recipe)
        self.assertIn("makedepends=('bun')", recipe)
        self.assertIn('install -Dm755 release/proton_drive "$pkgdir/usr/bin/proton_drive"', recipe)
        # The daemon, its tray and Choose files; no app, no FUSE helper, no Dolphin right-click menu
        self.assertIn("linux/chooser/choose_files.py", recipe)
        self.assertIn("linux/tray/proton_drive_tray.py", recipe)
        self.assertIn("'python-pyqt6'", recipe)
        for gone in ("protondrive-gui", "protondrive-vfs", "cargo", "fuse3", "servicemenus"):
            self.assertNotIn(gone, recipe)
        # Choose files' hidden desktop entry, under the name its window gives (KDE's icon and name for it, and the
        # desktop portal's registration of it)
        chooser = (_ROOT / "config/app/Proton Drive/linux/chooser/choose_files.py").read_text()
        self.assertIn('DESKTOP_FILE_NAME = "proton_drive-choose-files"', chooser)
        self.assertIn(
            "install -Dm644 linux/chooser/proton_drive-choose-files.desktop"
            ' "$pkgdir/usr/share/applications/proton_drive-choose-files.desktop"',
            recipe,
        )
        self.assertTrue((_ROOT / "config/app/Proton Drive/linux/chooser/proton_drive-choose-files.desktop").is_file())
        # The daemon is a Bun executable, broken by strip.
        self.assertIn("'!strip'", recipe)
        # It takes the place of the client it came from
        self.assertIn("replaces=('kosidhar-protondrive')", recipe)
        code = _ROOT / "config/app/Proton Drive"
        self.assertTrue((code / "LICENSE").is_file())
        self.assertIn("kosidhar", (code / "README.md").read_text())

    def test_a_change_to_the_code_or_recipe_builds_it_again(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            recipe, code = Path(directory) / "recipe", Path(directory) / "code"
            (code / "src").mkdir(parents=True)
            recipe.mkdir()
            (recipe / "PKGBUILD").write_text("pkgver=0.1.0\npkgrel=1\n")
            (code / "src/a.ts").write_text("a")
            with patch.object(proton_drive, "_RECIPE", recipe), patch.object(proton_drive, "_CODE", code):
                first = proton_drive.fingerprint()
                (code / "node_modules").mkdir()
                (code / "node_modules/x.js").write_text("not code")
                self.assertEqual(proton_drive.fingerprint(), first)
                (code / "src/a.ts").write_text("b")
                self.assertNotEqual(proton_drive.fingerprint(), first)

    def test_only_games_are_publishable_on_every_host(self) -> None:
        # The game library's platform folders are fixed: a game a machine adds may be published, never a platform folder
        for host in HOSTS:
            with fake_build():
                setup = load_config(host).proton_drive
            self.assertEqual(setup.publishable, ["consume/play/digital/content/*"], host)
            self.assertTrue(set(setup.publishable) <= set(setup.frozen), host)  # The client refuses any other

    def test_only_the_desktop_keeps_a_folder_on_another_drive(self) -> None:
        # The music library, on its HDD: always kept there, never left out by Choose files
        for host in HOSTS:
            with fake_build():
                config = load_config(host)
            if host == "desktop":
                self.assertEqual(config.proton_drive.mounted, ["consume/listen/content"])
                self.assertIn("consume/listen/content", config.proton_drive.always)
            else:
                self.assertEqual(config.proton_drive.mounted, [], host)

    def test_game_and_music_libraries_are_out_of_the_snapshots_unless_on_another_drive(self) -> None:
        # The desktop's music is on its HDD, in no snapshot of /persist: never made a subvolume there
        for host in HOSTS:
            with fake_build():
                setup = load_config(host).proton_drive
            expected = ["consume/play/digital/content"]
            if "consume/listen/content" not in setup.mounted:
                expected.append("consume/listen/content")
            self.assertEqual(setup.unsnapshotted, expected, host)
            if host == "desktop":
                self.assertEqual(setup.unsnapshotted, ["consume/play/digital/content"])

    def test_service_syncs_the_chosen_folder_with_what_it_includes(self) -> None:
        with fake_build() as build:
            app_services.setup_proton_drive(ProtonDriveSetup(
                ["produce/x86-64_setup", "exist"], ["consume/play/digital/content/*"],
                always=["consume/play/digital/content/19941203 PlayStation/*"], sync_only=["consume", "exist", "produce"],
                frozen=["consume/play/digital/content", "consume/play/digital/content/*"],
                publishable=["consume/play/digital/content/*"], unsnapshotted=["consume/play/digital/content"],
                mounted=["consume/listen/content"]), "max")

            dropin = build.read(_DROPIN)
            self.assertNotIn('Environment="PROTON_DRIVE_SYNC_DIR', dropin)  # The session's (environment.d), for the CLI too
            # Its folder is the home, of which only the allowed folders sync; the game library's list is fixed
            self.assertEqual(build.read("/etc/environment.d/60-x86-64-setup-proton-drive.conf").splitlines()[1:], [
                "PROTON_DRIVE_SYNC_DIR=/home/max", "PROTONDRIVE_SYNC_ONLY=consume,exist,produce",
                "PROTONDRIVE_FROZEN=consume/play/digital/content,consume/play/digital/content/*",
                # A game a machine adds may be published, never a platform folder
                "PROTONDRIVE_PUBLISHABLE=consume/play/digital/content/*",
                # A folder another disk is mounted at: left out while nothing is
                "PROTONDRIVE_MOUNTED=consume/listen/content"])
            self.assertEqual(build.read("/etc/x86-64-setup/proton-drive-always"),
                             "consume/play/digital/content/19941203 PlayStation/*\n")
            # Every computer tells the others of its changes; each leaves its own address out
            self.assertIn('Environment="PROTONDRIVE_PEERS=100.64.0.1,100.64.0.2,100.64.0.3,100.64.0.4"\n', dropin)
            # Paused before its first start, so the first sync waits for the selection.
            self.assertIn("ExecStartPre=/usr/local/bin/x86-64-setup-proton-drive-first-run\n", dropin)
            self.assertIn("ExecStartPre=-/usr/local/bin/x86-64-setup-proton-drive-wait\n", dropin)
            # A swelling daemon is restarted before it makes the machine swap
            self.assertIn("MemoryMax=3G\nMemorySwapMax=512M\n", dropin)
            self.assertEqual(build.read("/etc/x86-64-setup/proton-drive-include"), "produce/x86-64_setup\nexist\n")
            self.assertEqual(build.read("/etc/x86-64-setup/proton-drive-listed"), "consume/play/digital/content/*\n")
            # The game library out of the hourly snapshots (a subvolume of its own)
            self.assertEqual(build.read("/etc/x86-64-setup/proton-drive-unsnapshotted"), "consume/play/digital/content\n")
            for command in ("wait", "first-run", "ready", "unsnapshot"):
                script = build.path(f"/usr/local/bin/x86-64-setup-proton-drive-{command}")
                self.assertEqual(script.stat().st_mode & 0o777, 0o755)
            unit = build.read(f"/etc/systemd/user/{_READY}")
            # No "wants" on the drive's services without the client.
            self.assertIn("BindsTo=proton_drive.service", unit)
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-proton-drive-ready\n", unit)
            # Started by the client's service itself: wanted by the target, it
            # would be in an ordering cycle and dropped.
            self.assertIn(f"[Unit]\nUpholds={_READY}\n", dropin)
            self.assertNotIn("[Install]", unit)
            wants = build.path("/etc/systemd/user/graphical-session.target.wants")
            self.assertFalse((wants / _READY).is_symlink())
            self.assertEqual(
                str((wants / "proton_drive.service").readlink()),
                "/usr/lib/systemd/user/proton_drive.service",
            )
            hook = build.path("/usr/local/lib/x86-64-setup/git-hooks/pre-push")
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
            # No FUSE mount any more, for root to read.
            self.assertFalse(build.path("/etc/fuse.conf").exists())
            # The selection is applied when the client starts (the ready unit), never on a schedule
            self.assertFalse(build.path("/etc/systemd/user/x86-64-setup-proton-drive-apply.timer").exists())
            self.assertFalse(build.path("/etc/systemd/user/timers.target.wants/x86-64-setup-proton-drive-apply.timer").exists())

    def _install(self, cached: bool) -> str:
        with fake_build() as build:
            archive = (
                f"/home/max/.cache/paru/clone/x86-64-setup-proton_drive/{proton_drive.fingerprint()}/"
                f"proton_drive-{proton_drive._version()}-x86_64.pkg.tar.zst"
            )
            if cached:
                build.path(archive).parent.mkdir(parents=True)
                build.path(archive).write_text("package")
            proton_drive.install_proton_drive("max")
            self.assertIn(f"pacman -U --noconfirm {archive}", build.chroot_commands)
            return "\n".join(map(str, build.commands))

    def test_packages_only_when_not_cached(self) -> None:
        self.assertIn("makepkg", self._install(cached=False))
        self.assertNotIn("makepkg", self._install(cached=True))

    def test_never_installed_from_the_repositories(self) -> None:
        with (
            fake_build(),
            patch.object(install_packages, "_repository_install") as repository,
            patch.object(install_packages, "install_proton_drive") as install,
            patch.object(install_packages, "_install_supported_protonvpn_stack"),
            patch.object(
                install_packages, "_install_qca_openssl_compatibility_package"
            ),
            patch.object(install_packages, "_install_patched_packages"),
        ):
            install_packages.h_install_packages(
                ["foo", proton_drive.PROTON_DRIVE_PACKAGE], "max"
            )
        repository.assert_called_once_with(["foo"])
        install.assert_called_once_with("max")

    def test_secret_service_requests_start_kwallet(self) -> None:
        home = _ROOT / "config/home"
        service = ConfigParser()
        service.optionxform = str
        service.read(home / ".local/share/dbus-1/services/org.freedesktop.secrets.service")
        section = service["D-BUS Service"]
        self.assertEqual(section["Name"], "org.freedesktop.secrets")
        # The unit systemd generates from this autostart entry.
        unit = section["SystemdService"]
        self.assertEqual(unit, "app-ksecretd@autostart.service")
        self.assertTrue((home / ".config/autostart/ksecretd.desktop").is_file())


class _FakeDaemon:
    """The client as the readiness script sees it: settings, pause, sync passes, pin / unpin / hide / unhide / keep,
    listing Proton Drive, and its index (the daemon's own tables, in a real database, as the script reads them). As
    the client, a pass downloads a file only where it is kept: by its nearest mark, the drive's own at the top."""

    def __init__(self, drive: dict[str, str], index: Path):
        self.drive = drive  # What Proton Drive has: path -> 'folder' or 'file'
        self.index = index
        self.ignored: list[str] = []
        self.paused = True
        self.synced = False
        self.hidden: set[str] = set()
        self.events: list[str] = []
        self.downloaded: set[str] = set()
        with sqlite3.connect(index) as db:
            db.execute("CREATE TABLE remote_nodes (uid TEXT PRIMARY KEY, parentUid TEXT, relPath TEXT NOT NULL UNIQUE,"
                       " name TEXT NOT NULL, type TEXT NOT NULL, size INTEGER NOT NULL, mtimeMs INTEGER NOT NULL, sha1 TEXT)")
            db.execute("CREATE TABLE availability (nodeUid TEXT PRIMARY KEY, pin TEXT, hide TEXT)")
            db.execute("INSERT INTO remote_nodes VALUES ('root', NULL, '', '', 'folder', 0, 0, NULL)")
            db.execute("INSERT INTO availability VALUES ('root', 'pinned', NULL)")  # the first sync keeps everything

    def _ignored(self, path: str) -> bool:
        return any(fnmatch.fnmatchcase(path, p.replace("\\[", "[[]").replace("\\]", "[]]")) for p in self.ignored)

    def _kept(self, db, path: str) -> bool:
        flags = dict(db.execute("SELECT nodeUid, pin FROM availability WHERE pin IS NOT NULL"))
        while True:
            if (path or "root") in flags:
                return flags[path or "root"] == "pinned"
            if not path:
                return False
            path = path.rpartition("/")[0]

    def _sync_pass(self) -> None:
        # What a pass lists (records in the index) and downloads: below nothing ignored or hidden, and only what is
        # kept is downloaded; a hidden or ignored item itself is listed, never what it holds
        with sqlite3.connect(self.index) as db:
            for path, kind in sorted(self.drive.items()):
                parents = [path.rsplit("/", n)[0] for n in range(1, path.count("/") + 1)]
                if any(self._ignored(q) or q in self.hidden for q in parents):
                    continue
                parent = path.rpartition("/")[0]
                db.execute("INSERT OR IGNORE INTO remote_nodes VALUES (?, ?, ?, ?, ?, 0, 0, NULL)",
                           (path, parent or "root", path, path.rpartition("/")[2], kind))
                if not self._ignored(path) and path not in self.hidden and kind == "file" and self._kept(db, path):
                    self.downloaded.add(path)
        self.synced = True

    def _flag(self, path: str, pin: str) -> None:
        with sqlite3.connect(self.index) as db:
            db.execute("INSERT INTO availability VALUES (?, ?, NULL) ON CONFLICT(nodeUid) DO UPDATE SET pin = ?",
                       (path or "root", pin, pin))

    def control(self, method, route, body=None):
        if route == "/drive/settings":
            self.ignored = list(body["ignorePatterns"])
            # The patterns of a path the selection added (the default list's stay out)
            added = (p for p in self.ignored if '/' in p and not p.endswith('**') and p not in _DEFAULT_IGNORED)
            self.events.append(f"ignore {sorted(added)}")
            return {"ok": True}
        if route == "/availability/hidden":
            return {"items": [{"path": p, "state": "hidden"} for p in sorted(self.hidden)]}
        raise AssertionError(route)

    def protondrive(self, *args):
        if args == ("resume",):
            self.paused = False
            self.events.append("resume")
            self._sync_pass()
            return ""
        action, path = args[0], args[1].removeprefix("/my-files").lstrip("/")
        if path and path not in self.drive:
            raise RuntimeError(f"Not in Proton Drive: {path}")
        if action == "ls":
            prefix = f"{path}/" if path else ""
            return json.dumps([{"name": p[len(prefix):], "type": kind} for p, kind in sorted(self.drive.items())
                               if p.startswith(prefix) and "/" not in p[len(prefix):]])
        if action == "hide":
            self.hidden = {h for h in self.hidden if not (h + "/").startswith(path + "/")} | {path}
        elif action == "unhide":
            self.hidden.discard(path)
        elif action == "pin":
            self._flag(path, "pinned")
        elif action == "keep":
            self.hidden.discard(path)
            self._flag(path, "pinned")
        elif action == "unpin":
            self._flag(path, "unpinned")  # Only the mark: nothing here is removed
        else:
            raise AssertionError(args)
        self.events.append(f"{action} {path}")
        if not self.paused:
            self._sync_pass()
        return ""

    def status(self):
        return {
            "loggedIn": True,
            "state": "paused" if self.paused else "idle",
            "lastSyncAt": 1 if self.synced else None,
            "stats": {"totalFiles": 0},
            "settings": {"ignorePatterns": list(self.ignored)},
        }


_LIBRARY = "consume/play/digital/content"
_DRIVE = {
    "produce": "folder", "produce/x86-64_setup": "folder", "produce/x86-64_setup/a.txt": "file",
    "produce/[Archived]": "folder", "produce/[Archived]/old.txt": "file",
    "consume": "folder", "consume/play": "folder", "consume/play/digital": "folder", _LIBRARY: "folder",
    "consume/play/digital/games.tsv": "file", "consume/watch": "folder", "consume/watch/show.mkv": "file",
    f"{_LIBRARY}/Windows": "folder", f"{_LIBRARY}/Windows/Game A": "folder", f"{_LIBRARY}/Windows/Game A/a.exe": "file",
    f"{_LIBRARY}/Windows/Game B": "folder", f"{_LIBRARY}/Windows/Game B/b.exe": "file",
    f"{_LIBRARY}/PS2": "folder", f"{_LIBRARY}/PS2/Rom.iso": "file",
}
_INCLUDED = ["produce/x86-64_setup", "consume/play"]
_LISTED = [f"{_LIBRARY}/*"]
_GAME_A = f"{_LIBRARY}/Windows/Game A"


class ProtonDriveReadyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "cloud/Proton Drive/produce/x86-64_setup").mkdir(parents=True)
        self.state = self.home / ".local/share/proton-drive-ubuntu"
        self.state.mkdir(parents=True)
        self.kept = self.state / "x86-64-setup-chosen"
        self.old_kept = self.home / "app/Digital Play Interface/proton-drive-kept"
        self.daemon = _FakeDaemon(dict(_DRIVE), self.state / "ubuntu-sync-state.sqlite")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, *args: str, included=_INCLUDED) -> None:
        ready = _load_ready_script()
        include_list, listed_list = self.home / "include", self.home / "listed"
        include_list.write_text("".join(f"{p}\n" for p in included))
        listed_list.write_text("".join(f"{p}\n" for p in _LISTED))
        with (
            patch.object(ready, "FOLDER", self.home / "cloud/Proton Drive"),
            patch.object(ready, "SEEN", self.state / "x86-64-setup-excluded.v2"),
            patch.object(ready, "OLD_MARKER", self.state / "x86-64-setup-excluded"),
            patch.object(ready, "APPLIED", self.state / "x86-64-setup-included"),
            patch.object(ready, "INDEX", self.daemon.index),
            patch.object(ready, "INCLUDE_LIST", include_list),
            patch.object(ready, "LISTED_LIST", listed_list),
            patch.object(ready, "CHOSEN", self.kept),
            patch.object(ready, "OLD_KEPT_GAMES", self.old_kept),
            patch.object(ready, "control", self.daemon.control),
            patch.object(ready, "protondrive", self.daemon.protondrive),
            patch.object(ready, "status", self.daemon.status),
            patch.object(ready, "status_stream", lambda: (self.daemon.status() for _ in itertools.count())),
            patch.object(ready, "log", lambda message: None),
            patch.object(sys, "argv", ["x86-64-setup-proton-drive-ready", *args]),
        ):
            ready.main()

    def test_first_sync_downloads_the_configurations_selection_and_the_kept_games_only(self) -> None:
        self.old_kept.parent.mkdir(parents=True)
        self.old_kept.write_text(f"{_GAME_A}\n")  # Digital Play Interface's list of a day
        self._run()
        d = self.daemon
        self.assertEqual(d.downloaded, {"produce/x86-64_setup/a.txt", "consume/play/digital/games.tsv",
                                        f"{_GAME_A}/a.exe"})
        # The machine's selection, made from the configuration once
        self.assertEqual(self.kept.read_text(), "".join(f"{p}\n" for p in [*_INCLUDED, _GAME_A]))
        self.assertFalse(self.old_kept.exists())
        # The drive stopped being kept while the client was still paused: the rest stays online-only, nothing hidden
        self.assertLess(d.events.index("unpin "), d.events.index("resume"))
        self.assertFalse([e for e in d.events if e.startswith("hide")])
        # The games are listed (Digital Play Interface reads them from the index)
        with sqlite3.connect(d.index) as db:
            indexed = {rel for (rel,) in db.execute("SELECT relPath FROM remote_nodes")}
        self.assertIn(f"{_LIBRARY}/Windows/Game B", indexed)
        # A repository's files sync, its .git doesn't: commits go through its git remote
        self.assertIn(".git", d.ignored)
        self.assertIn(".git/**", d.ignored)

    def test_a_client_that_synced_before_gets_the_ignore_list_before_anything_else(self) -> None:
        # It syncs from its start: a path the list gained (Nextcloud's folder) would sync until then
        self._run()
        d = self.daemon
        d.events.clear()
        d.ignored = [".git", ".git/**"]
        self.kept.write_text(self.kept.read_text() + f"{_GAME_A}\n")  # Something for the selection to do
        self._run()
        self.assertGreater(len(d.events), 1)
        self.assertTrue(d.events and d.events[0].startswith("ignore"), d.events)
        self.assertIn("produce/artificial_sapience_research/**", d.ignored)

    def test_applied_again_the_machine_keeps_to_its_selection_not_its_configuration(self) -> None:
        self._run()
        d = self.daemon
        # Chosen here since: consume/watch added, consume/play removed (Choose files)
        self.kept.write_text("produce/x86-64_setup\nconsume/watch\n")
        d.drive["produce/new"] = "folder"  # from another machine
        d.drive["produce/new/n.txt"] = "file"
        d._sync_pass()
        self.assertNotIn("produce/new/n.txt", d.downloaded)  # The client's own rule: not kept here
        d.events.clear()
        self._run("--apply", included=["produce"])  # The configuration changed: not read any more
        self.assertIn("pin consume/watch", d.events)
        self.assertIn("unpin consume/play", d.events)  # Not kept any more; what is here of it stays
        self.assertFalse([e for e in d.events if e.startswith("hide")])
        self.assertIn("consume/watch/show.mkv", d.downloaded)
        self.assertNotIn("produce/new/n.txt", d.downloaded)
        self.assertEqual(self.kept.read_text(), "produce/x86-64_setup\nconsume/watch\n")
        self.assertNotIn("resume", d.events)

    def test_a_machine_set_up_with_exclusions_keeps_its_games(self) -> None:
        d = self.daemon
        (self.state / "x86-64-setup-excluded.v2").write_text("")
        d.paused = False
        d.hidden = {f"{_LIBRARY}/Windows/Game B", f"{_LIBRARY}/PS2/Rom.iso", "produce/[Archived]"}
        d._sync_pass()
        d.events.clear()
        self._run("--apply")
        self.assertEqual(self.kept.read_text(), "".join(f"{p}\n" for p in [*_INCLUDED, _GAME_A]))
        self.assertNotIn(f"hide {_GAME_A}", d.events)
        self.assertNotIn("resume", d.events)  # no new first sync
        self.assertIn(f"{_GAME_A}/a.exe", d.downloaded)

    def test_a_first_sync_under_the_exclusions_downloads_no_game(self) -> None:
        # The desktop's reinstall: its client resumed and syncing, the games only ignored, not hidden yet
        d = self.daemon
        d.ignored = [f"{_LIBRARY}/*/*", f"{_LIBRARY}/*/*/**"]
        d.paused = False
        d._sync_pass()
        self._run("--apply")
        self.assertFalse([p for p in d.downloaded if p.startswith(_LIBRARY)])
        # The games' patterns go once the drive isn't kept, so they stay online-only; the client was syncing
        # already: no resume
        self.assertGreater(d.events.index("ignore []"), d.events.index("unpin "))
        self.assertNotIn("resume", d.events)


def _in_thread(test: unittest.TestCase, run) -> list:
    """run()'s answer, run in a thread that must end within 10 s (a wait that missed its event hangs)."""
    answer = []
    thread = threading.Thread(target=lambda: answer.append(run()), daemon=True)
    thread.start()
    thread.join(10)
    test.assertFalse(thread.is_alive(), "still waiting")
    return answer


def _serve_socket(path: Path, body: bytes = b'{"ok":true}') -> socket.socket:
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(str(path))
    server.listen(1)

    def answer() -> None:
        connection, _ = server.accept()
        connection.recv(65536)
        connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n%s" % (len(body), body))
        connection.close()
    threading.Thread(target=answer, daemon=True).start()
    return server


class ProtonDriveReadyControlTests(unittest.TestCase):
    """What it waits on: the daemon's control socket made (inotify), its status stream, a folder made (inotify)."""

    def setUp(self) -> None:
        self.ready = _load_ready_script()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.sock_path = self.root / "protondrive/control.sock"
        self.servers = []
        for patcher in (patch.object(self.ready, "SOCKET", self.sock_path), patch.object(self.ready, "SETTLE_S", 0),
                        patch.object(self.ready, "log", lambda message: None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        for server in self.servers:
            server.close()
        self.tmp.cleanup()

    def _later(self, run, after: float = 0.2) -> None:
        timer = threading.Timer(after, run)
        timer.start()
        self.addCleanup(timer.cancel)

    def test_a_control_socket_not_there_yet_is_waited_for(self) -> None:
        # Legion, just booted: the client answered its status (signed in)
        # before its control socket was there, and the script ended on
        # FileNotFoundError until systemd stopped restarting it. Its folder isn't there either.
        def start() -> None:
            self.sock_path.parent.mkdir()
            self.servers.append(_serve_socket(self.sock_path))
        self._later(start)
        self.assertEqual(_in_thread(self, lambda: self.ready.control("GET", "/drive/settings")), [{"ok": True}])

    def test_the_socket_of_a_daemon_before_is_waited_on_until_made_anew(self) -> None:
        self.sock_path.parent.mkdir()
        stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        stale.bind(str(self.sock_path))
        stale.close()  # Left behind: refused

        def restart() -> None:
            self.sock_path.unlink()
            self.servers.append(_serve_socket(self.sock_path))
        self._later(restart)
        self.assertEqual(_in_thread(self, lambda: self.ready.control("GET", "/drive/settings")), [{"ok": True}])

    def _daemon(self, statuses: list[dict], after: float) -> int:
        """A daemon's TCP API whose status stream sends statuses, the first at once, the next ones `after` apart."""
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                assert self.path == "/api/status/stream", self.path
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.end_headers()
                for index, status in enumerate(statuses):
                    if index:
                        threading.Event().wait(after)
                    self.wfile.write(json.dumps(status).encode() + b"\n")
                    self.wfile.flush()
                threading.Event().wait(30)  # Open: nothing more changes

            def log_message(self, *args):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def test_a_sign_in_is_waited_for_on_the_status_stream(self) -> None:
        port = self._daemon([{"loggedIn": False}, {"loggedIn": False, "state": "x"}, {"loggedIn": True}], 0.1)
        with patch.object(self.ready, "DAEMON", ("127.0.0.1", port)):
            got = _in_thread(self, lambda: self.ready.wait_for("sign-in", lambda s: s.get("loggedIn")))
        self.assertEqual(got, [{"loggedIn": True}])

    def test_a_daemon_not_up_yet_is_waited_for_before_its_status(self) -> None:
        with socket.socket() as probe:  # A port nothing listens on yet
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        ports = {}

        def start() -> None:  # Its TCP port, then its control socket
            ports["daemon"] = self._daemon([{"loggedIn": True}], 0)
            self.ready.DAEMON = ("127.0.0.1", ports["daemon"])
            self.sock_path.parent.mkdir()
            self.servers.append(_serve_socket(self.sock_path))
        with patch.object(self.ready, "DAEMON", ("127.0.0.1", free)):
            self._later(start)
            got = _in_thread(self, lambda: self.ready.wait_for("sign-in", lambda s: s.get("loggedIn")))
        self.assertEqual(got, [{"loggedIn": True}])

    def test_a_folder_is_waited_for_as_it_and_those_above_it_are_made(self) -> None:
        folder = self.root / "home/produce/x86-64_setup"

        def make() -> None:
            (self.root / "home").mkdir()
            threading.Event().wait(0.1)
            folder.mkdir(parents=True)  # Two levels at once
        self._later(make)
        self.assertEqual(_in_thread(self, lambda: self.ready.wait_for_folder(folder)), [None])
        self.assertTrue(folder.is_dir())


class ProtonDriveReadyCommandTests(unittest.TestCase):
    def test_a_change_is_waited_for_as_long_as_it_takes(self) -> None:
        # The client answers a keep once all of it is downloaded: a folder of
        # 10 minutes outlasted Choose files' 5, which then sent nothing more.
        # Applying the selection waits for each change too; a read keeps its limit.
        ready = _load_ready_script()
        limits = {}

        def run(args, **kwargs):
            limits[args[1]] = kwargs.get("timeout")
            return ready.subprocess.CompletedProcess(args, 0, "", "")

        with patch.object(ready.subprocess, "run", run):
            for action in ("hide", "unhide", "pin", "keep", "unpin"):
                ready.protondrive(action, "/my-files/a")
            ready.protondrive("ls", "/my-files/a", "--json")
        self.assertEqual({a: limits[a] for a in ("hide", "unhide", "pin", "keep", "unpin")},
                         dict.fromkeys(("hide", "unhide", "pin", "keep", "unpin")))
        self.assertIsNotNone(limits["ls"])

class ProtonDriveReadyOfflineTests(unittest.TestCase):
    def test_a_change_refused_offline_is_tried_again_as_the_status_changes(self) -> None:
        ready = _load_ready_script()
        tries, statuses = [], []
        closed = threading.Event()

        def run(args, **kwargs):
            tries.append(args)
            if len(tries) < 3:
                return ready.subprocess.CompletedProcess(args, 1, "", f"proton_drive: {ready.OFFLINE}")
            return ready.subprocess.CompletedProcess(args, 0, "done", "")

        def stream():
            try:
                while True:
                    statuses.append(len(tries))
                    yield {"state": "idle"}
            finally:
                closed.set()

        with (patch.object(ready.subprocess, "run", run), patch.object(ready, "status_stream", stream),
              patch.object(ready, "log", lambda message: None)):
            self.assertEqual(ready.protondrive("pin", "/my-files/a"), "done")
        # Once more as the stream opened (the status then), then at its change
        self.assertEqual(statuses, [1, 2])
        self.assertTrue(closed.is_set())
