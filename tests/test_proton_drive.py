import fnmatch
import importlib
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

from config.hosts import HOSTS
from config.loader import load_config
from util.testing import fake_build

app_services = importlib.import_module("step.nb_setup_app_services")
install_packages = importlib.import_module("step.h_install_packages")
proton_drive = importlib.import_module("step.hc_proton_drive")

_ROOT = Path(__file__).parents[1]
_READY = "x86-64-setup-proton-drive-ready.service"
_DROPIN = "/etc/systemd/user/proton_drive.service.d/10-x86-64-setup.conf"


def _load_ready_script():
    spec = importlib.util.spec_from_file_location(
        "proton_drive_ready", _ROOT / "config/proton_drive/proton_drive_ready.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ProtonDriveTests(unittest.TestCase):
    def test_every_host_has_the_package_keeps_its_state_and_excludes_the_games(self) -> None:
        for host in HOSTS:
            with fake_build():
                config = load_config(host)
            with self.subTest(host=host):
                self.assertIn(proton_drive.PROTON_DRIVE_PACKAGE, config.packages.extra)
                for parent in (".cache", ".local/share", ".local/state"):
                    self.assertIn(f"~/{parent}/proton-drive-ubuntu", config.persisting_dirs)
                # The game library is more than any disk, and the shows (27 GB) more than a
                # fresh machine needs. Nothing else: each machine chooses for itself, and the
                # choices stay off this public repository.
                self.assertEqual(
                    config.proton_drive_excluded,
                    ["consume/play/digital/content/*/*", "consume/watch/content/*"],
                )

    def test_no_host_adds_to_the_base_list(self) -> None:
        for host in HOSTS:
            with fake_build():
                excluded = load_config(host).proton_drive_excluded
            with self.subTest(host=host):
                self.assertEqual(len(excluded), 2)
                # The ROMs Syncthing shares with the phones stay.
                self.assertNotIn("consume#play#digital#content", excluded)
                self.assertFalse(any(e.startswith("consume#play#digital#content") for e in excluded))

    def test_package_is_built_from_this_repositorys_code(self) -> None:
        recipe = (_ROOT / "package" / proton_drive.PROTON_DRIVE_PACKAGE / "PKGBUILD").read_text()
        # The code next to the recipe (step/hc_proton_drive.py puts it there), nothing downloaded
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
        chooser = (_ROOT / "app/Proton Drive/linux/chooser/choose_files.py").read_text()
        self.assertIn('DESKTOP_FILE_NAME = "proton_drive-choose-files"', chooser)
        self.assertIn(
            "install -Dm644 linux/chooser/proton_drive-choose-files.desktop"
            ' "$pkgdir/usr/share/applications/proton_drive-choose-files.desktop"',
            recipe,
        )
        self.assertTrue((_ROOT / "app/Proton Drive/linux/chooser/proton_drive-choose-files.desktop").is_file())
        # The daemon is a Bun executable, broken by strip.
        self.assertIn("'!strip'", recipe)
        # It takes the place of the client it came from
        self.assertIn("replaces=('kosidhar-protondrive')", recipe)
        code = _ROOT / "app/Proton Drive"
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

    def test_service_syncs_the_chosen_folder_without_the_excluded_ones(self) -> None:
        with fake_build() as build:
            app_services.setup_proton_drive(["consume/play/digital/content"])

            dropin = build.read(_DROPIN)
            self.assertIn('Environment="PROTON_DRIVE_SYNC_DIR=%h/cloud/Proton Drive"\n', dropin)
            # Every computer tells the others of its changes; each leaves its own address out
            self.assertIn('Environment="PROTONDRIVE_PEERS=100.64.0.1,100.64.0.2,100.64.0.3,100.64.0.4"\n', dropin)
            # Paused before its first start, so the first sync waits for the exclusions.
            self.assertIn("ExecStartPre=/usr/local/bin/x86-64-setup-proton-drive-first-run\n", dropin)
            self.assertIn("ExecStartPre=-/usr/local/bin/x86-64-setup-proton-drive-wait\n", dropin)
            self.assertEqual(
                build.read("/etc/x86-64-setup/proton-drive-excluded"),
                "consume/play/digital/content\n",
            )
            for command in ("wait", "first-run", "ready"):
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
            # New game folders are left out as they appear, hourly, only while Proton Drive is ready
            timer = "x86-64-setup-proton-drive-hide-new.timer"
            self.assertTrue(build.path(f"/etc/systemd/user/timers.target.wants/{timer}").is_symlink())
            hide_new = build.read("/etc/systemd/user/x86-64-setup-proton-drive-hide-new.service")
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-proton-drive-ready --hide-new\n", hide_new)
            self.assertIn(f"Requisite={_READY}\n", hide_new)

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

    def test_never_installed_from_the_aur(self) -> None:
        with (
            fake_build(),
            patch.object(install_packages, "_paru_install") as paru,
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
        paru.assert_called_once_with(["foo"], "max")
        install.assert_called_once_with("max")

    def test_secret_service_requests_start_kwallet(self) -> None:
        home = _ROOT / "home_file/all"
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
    """The client as the readiness script sees it: settings, pause, sync passes, pin / free / hide, and its index
    (the daemon's own tables, in a real database, as the script reads them)."""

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

    def _sync_pass(self) -> None:
        # What a pass lists (records in the index) and downloads: neither ignored nor hidden, nor below one
        with sqlite3.connect(self.index) as db:
            for path, kind in sorted(self.drive.items()):
                parents = [path.rsplit("/", n)[0] for n in range(1, path.count("/") + 1)]
                if any(self._ignored(q) or q in self.hidden for q in parents):
                    continue
                parent = path.rpartition("/")[0]
                db.execute("INSERT OR IGNORE INTO remote_nodes VALUES (?, ?, ?, ?, ?, 0, 0, NULL)",
                           (path, parent or "root", path, path.rpartition("/")[2], kind))
                if not self._ignored(path) and path not in self.hidden and kind == "file":
                    self.downloaded.add(path)
        self.synced = True

    def _flag(self, path: str, pin: str) -> None:
        with sqlite3.connect(self.index) as db:
            db.execute("INSERT INTO availability VALUES (?, ?, NULL) ON CONFLICT(nodeUid) DO UPDATE SET pin = ?",
                       (path, pin, pin))

    def control(self, method, route, body=None):
        if route == "/drive/settings":
            self.ignored = list(body["ignorePatterns"])
            self.events.append(f"ignore {sorted(p for p in self.ignored if '/' in p and not p.endswith('**'))}")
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
        action, path = args[0], args[1].removeprefix("/my-files/")
        if path not in self.drive:
            raise RuntimeError(f"Not in Proton Drive: {path}")
        if action == "free":
            self._flag(path, "unpinned")
        elif action == "hide":
            self.hidden.add(path)
        else:
            raise AssertionError(args)
        self.events.append(f"{action} {path}")
        return ""

    def status(self):
        return {
            "loggedIn": True,
            "state": "paused" if self.paused else "idle",
            "lastSyncAt": 1 if self.synced else None,
            "stats": {"totalFiles": 0},
        }


_LIBRARY = "consume/play/digital/content"
_DRIVE = {
    "produce": "folder", "produce/repo": "folder", "produce/repo/a.txt": "file",
    "produce/[Archived]": "folder", "produce/[Archived]/old.txt": "file",
    "consume": "folder", "consume/play": "folder", "consume/play/digital": "folder", _LIBRARY: "folder",
    f"{_LIBRARY}/Windows": "folder", f"{_LIBRARY}/Windows/Game A": "folder", f"{_LIBRARY}/Windows/Game A/a.exe": "file",
    f"{_LIBRARY}/Windows/Game B": "folder", f"{_LIBRARY}/Windows/Game B/b.exe": "file",
    f"{_LIBRARY}/PS2": "folder", f"{_LIBRARY}/PS2/Rom.iso": "file",
}
_EXCLUDED = [f"{_LIBRARY}/*/*", "produce/[Archived]"]


class ProtonDriveReadyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        (self.home / "cloud/Proton Drive/consume").mkdir(parents=True)
        self.state = self.home / ".local/share/proton-drive-ubuntu"
        self.state.mkdir(parents=True)
        self.daemon = _FakeDaemon(dict(_DRIVE), self.state / "ubuntu-sync-state.sqlite")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, excluded: list[str], *args: str) -> None:
        ready = _load_ready_script()
        excluded_list = self.home / "excluded"
        excluded_list.write_text("".join(f"{p}\n" for p in excluded))
        with (
            patch.object(ready, "FOLDER", self.home / "cloud/Proton Drive"),
            patch.object(ready, "SEEN", self.state / "x86-64-setup-excluded.v2"),
            patch.object(ready, "OLD_MARKER", self.state / "x86-64-setup-excluded"),
            patch.object(ready, "INDEX", self.daemon.index),
            patch.object(ready, "EXCLUDED_LIST", excluded_list),
            patch.object(ready, "control", self.daemon.control),
            patch.object(ready, "protondrive", self.daemon.protondrive),
            patch.object(ready, "status", self.daemon.status),
            patch.object(ready, "POLL_S", 0),
            patch.object(ready, "log", lambda message: None),
            patch.object(sys, "argv", ["x86-64-setup-proton-drive-ready", *args]),
        ):
            ready.main()

    def test_first_sync_downloads_none_of_it_and_lists_no_game(self) -> None:
        self._run(_EXCLUDED)
        d = self.daemon
        self.assertEqual(d.downloaded, {"produce/repo/a.txt"})
        # The games are known (listed above them), never what is in them
        with sqlite3.connect(d.index) as db:
            indexed = {rel for (rel,) in db.execute("SELECT relPath FROM remote_nodes")}
        self.assertIn(f"{_LIBRARY}/Windows/Game A", indexed)
        self.assertNotIn(f"{_LIBRARY}/Windows/Game A/a.exe", indexed)
        self.assertEqual(
            d.events,
            [
                f"ignore ['{_LIBRARY}/*/*', 'produce/\\\\[Archived\\\\]']",  # before the sync resumes
                "resume",
                # Once the pass has indexed them: each match hidden, a game's folder or a ROM file alike
                f"hide {_LIBRARY}/PS2/Rom.iso",
                f"hide {_LIBRARY}/Windows/Game A",
                f"hide {_LIBRARY}/Windows/Game B",
                "hide produce/[Archived]",
                "ignore []",
            ],
        )
        # A repository's files sync, its .git doesn't: commits go through its git remote
        self.assertIn(".git", d.ignored)
        self.assertIn(".git/**", d.ignored)

    def test_a_match_kept_or_unhidden_here_stays_and_a_new_one_is_hidden(self) -> None:
        self._run(_EXCLUDED)
        d = self.daemon
        d.hidden.discard(f"{_LIBRARY}/Windows/Game A")  # Digital Play Interface keeps it: unhide, then pin
        d._flag(f"{_LIBRARY}/Windows/Game A", "pinned")
        d.hidden.discard("produce/[Archived]")  # unhidden by hand
        d.drive[f"{_LIBRARY}/Windows/Game C"] = "folder"  # from another machine
        d._sync_pass()
        d.events.clear()
        self._run(_EXCLUDED, "--hide-new")
        self.assertEqual(d.events, [f"hide {_LIBRARY}/Windows/Game C", "ignore []"])

    def test_a_match_that_cant_be_hidden_stays_ignored_alone(self) -> None:
        d = self.daemon
        refuse = d.protondrive

        def protondrive(*args):
            if args[0] == "hide" and args[1].endswith("Game B"):
                raise RuntimeError("Proton Drive didn't answer")
            return refuse(*args)
        d.protondrive = protondrive
        self._run(_EXCLUDED)
        self.assertEqual(d.ignored[-2:], [f"{_LIBRARY}/Windows/Game B", f"{_LIBRARY}/Windows/Game B/**"])
        self.assertNotIn(f"{_LIBRARY}/*/*", d.ignored)  # a game kept later still downloads

    def test_a_machine_set_up_before_hiding_gets_its_matches_hidden_once(self) -> None:
        d = self.daemon
        (self.state / "x86-64-setup-excluded").write_text(f"{_LIBRARY}\nproduce/[Archived]\n")  # only freed then
        d.paused = False
        d._sync_pass()
        self._run(_EXCLUDED)
        self.assertIn("hide produce/[Archived]", d.events)
        self.assertIn(f"hide {_LIBRARY}/Windows/Game B", d.events)
        self.assertNotIn("resume", d.events)  # no new first sync
        d.events.clear()
        self._run(_EXCLUDED)
        self.assertEqual(d.events, ["ignore []"])  # once

    def test_ignore_patterns_match_the_line_only(self) -> None:
        ready = _load_ready_script()
        # Ignore patterns are globs: [Archived] would be a character class; * stays "any name at that level".
        self.assertEqual(
            ready.entry_patterns("produce/[Archived]"),
            ["produce/\\[Archived\\]", "produce/\\[Archived\\]/**"],
        )
        self.assertEqual(ready.entry_patterns(f"{_LIBRARY}/*/*"), [f"{_LIBRARY}/*/*", f"{_LIBRARY}/*/*/**"])


if __name__ == "__main__":
    unittest.main()


class ProtonDriveReadyControlTests(unittest.TestCase):
    def test_a_control_socket_not_there_yet_is_waited_for(self) -> None:
        # Legion, just booted: the client answered its status (signed in)
        # before its control socket was there, and the script ended on
        # FileNotFoundError until systemd stopped restarting it.
        ready = _load_ready_script()
        with tempfile.TemporaryDirectory() as directory:
            sock_path = Path(directory) / "control.sock"
            server = None
            attempts = []

            def sleep(_seconds: float) -> None:
                nonlocal server
                attempts.append(_seconds)
                if len(attempts) == 2:  # The daemon gets there
                    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                    server.bind(str(sock_path))
                    server.listen(1)
                    threading.Thread(target=answer, daemon=True).start()

            def answer() -> None:
                connection, _ = server.accept()
                connection.recv(65536)
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n{\"ok\":true}")
                connection.close()

            with patch.object(ready, "SOCKET", sock_path), patch.object(ready.time, "sleep", sleep):
                self.assertEqual(ready.control("GET", "/drive/settings"), {"ok": True})
            server.close()
            self.assertEqual(len(attempts), 2)
