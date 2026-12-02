import fnmatch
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
    def test_every_host_has_the_package_and_keeps_its_state(self) -> None:
        for host in HOSTS:
            with fake_build():
                config = load_config(host)
            with self.subTest(host=host):
                self.assertIn(proton_drive.PROTON_DRIVE_PACKAGE, config.packages.extra)
                for parent in (".cache", ".local/share", ".local/state"):
                    self.assertIn(f"~/{parent}/proton-drive-ubuntu", config.persisting_dirs)

    def test_each_host_includes_this_repository_and_what_it_keeps(self) -> None:
        for host in HOSTS:
            with fake_build():
                included, listed = load_config(host).proton_drive_selection
            with self.subTest(host=host):
                # Every machine builds itself from this checkout, with its secrets/
                self.assertIn("produce/x86-64_setup", included)
                self.assertEqual(len(included), len(set(included)))
                # The game library's platform folders list the games: each one kept or not by
                # Digital Play Interface, never the whole library (more than any disk)
                self.assertEqual(listed, ["consume/play/digital/content/*"])
                self.assertFalse([p for p in included if p.startswith("consume/play/digital/content")])
                # The shows are more than a machine needs
                self.assertFalse([p for p in included if p.startswith("consume/watch/content") or p == "consume/watch"])
        every = ["produce/x86-64_setup", "consume/play/digital/app/RetroArch", "consume/play/digital/app/Ludusavi",
                 "consume/play/digital/games.tsv", "consume#play#digital#content"]
        with fake_build():
            selection = {host: load_config(host).proton_drive_selection[0] for host in HOSTS}
        self.assertEqual(selection["deck"], every)
        self.assertEqual(selection["macbook"], [*every, "exist"])
        self.assertEqual(selection["legion"], [*every, "exist"])
        self.assertEqual(selection["desktop"][:6], [*every, "exist"])
        self.assertIn("consume/app/Jellyfin", selection["desktop"])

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

    def test_service_syncs_the_chosen_folder_with_what_it_includes(self) -> None:
        with fake_build() as build:
            app_services.setup_proton_drive(["produce/x86-64_setup", "exist"], ["consume/play/digital/content/*"])

            dropin = build.read(_DROPIN)
            self.assertIn('Environment="PROTON_DRIVE_SYNC_DIR=%h/cloud/Proton Drive"\n', dropin)
            # Every computer tells the others of its changes; each leaves its own address out
            self.assertIn('Environment="PROTONDRIVE_PEERS=100.64.0.1,100.64.0.2,100.64.0.3,100.64.0.4"\n', dropin)
            # Paused before its first start, so the first sync waits for the selection.
            self.assertIn("ExecStartPre=/usr/local/bin/x86-64-setup-proton-drive-first-run\n", dropin)
            self.assertIn("ExecStartPre=-/usr/local/bin/x86-64-setup-proton-drive-wait\n", dropin)
            self.assertEqual(build.read("/etc/x86-64-setup/proton-drive-include"), "produce/x86-64_setup\nexist\n")
            self.assertEqual(build.read("/etc/x86-64-setup/proton-drive-listed"), "consume/play/digital/content/*\n")
            for command in ("wait", "first-run", "ready", "move"):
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
            # The selection applied again hourly, only while Proton Drive is ready
            timer = "x86-64-setup-proton-drive-apply.timer"
            self.assertTrue(build.path(f"/etc/systemd/user/timers.target.wants/{timer}").is_symlink())
            apply = build.read("/etc/systemd/user/x86-64-setup-proton-drive-apply.service")
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-proton-drive-ready --apply\n", apply)
            self.assertIn(f"Requisite={_READY}\n", apply)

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


class MoveToAppHomeTests(unittest.TestCase):
    """config/proton_drive/move_to_app_home.sh: the client's files of before into ~/app/Proton Drive, once."""

    def run_move(self, home: Path) -> None:
        import subprocess
        subprocess.run(["bash", str(_ROOT / "config/proton_drive/move_to_app_home.sh")], env={"HOME": str(home),
                       "PATH": "/usr/bin:/bin"}, check=True, capture_output=True)

    def test_the_files_move_and_the_database_takes_its_new_name(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            for old, name in ((".local/share", "ubuntu-sync-state.sqlite"), (".local/share", "ubuntu-sync-state.sqlite-wal"),
                              (".local/share", "x86-64-setup-excluded.v2"), (".cache", "thumbs.db"), (".local/state", "proton-drive.log")):
                (home / old / "proton-drive-ubuntu").mkdir(parents=True, exist_ok=True)
                (home / old / "proton-drive-ubuntu" / name).write_text(name)
            self.run_move(home)
            app = home / "app/Proton Drive"
            self.assertEqual((app / "data/sync-state.sqlite").read_text(), "ubuntu-sync-state.sqlite")
            self.assertTrue((app / "data/sync-state.sqlite-wal").exists())
            self.assertTrue((app / "data/x86-64-setup-excluded.v2").exists())  # the selection's markers go along
            self.assertTrue((app / "cache/thumbs.db").exists())
            self.assertTrue((app / "logs/proton-drive.log").exists())
            self.assertFalse((app / ".moving").exists())
            # The old ones stay, until their lines leave config/base.toml
            self.assertTrue((home / ".local/share/proton-drive-ubuntu/ubuntu-sync-state.sqlite").exists())
            # Once only: what the client changed since stays
            (app / "data/sync-state.sqlite").write_text("newer")
            self.run_move(home)
            self.assertEqual((app / "data/sync-state.sqlite").read_text(), "newer")

    def test_nothing_to_move_on_a_new_machine(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.run_move(Path(folder))
            self.assertFalse((Path(folder) / "app").exists())


class _FakeDaemon:
    """The client as the readiness script sees it: settings, pause, sync passes, pin / hide / unhide, listing
    Proton Drive, and its index (the daemon's own tables, in a real database, as the script reads them)."""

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
        # What a pass lists (records in the index) and downloads: below nothing ignored or hidden; a hidden or
        # ignored item itself is listed, never what it holds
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
            patch.object(ready, "POLL_S", 0),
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
        # Everything else hidden while the client was still paused
        self.assertLess(d.events.index(f"hide {_LIBRARY}/Windows/Game B"), d.events.index("resume"))
        self.assertLess(d.events.index("hide consume/watch"), d.events.index("resume"))
        # The games are listed (Digital Play Interface reads them from the index), never what is in them
        with sqlite3.connect(d.index) as db:
            indexed = {rel for (rel,) in db.execute("SELECT relPath FROM remote_nodes")}
        self.assertIn(f"{_LIBRARY}/Windows/Game B", indexed)
        self.assertNotIn(f"{_LIBRARY}/Windows/Game B/b.exe", indexed)
        # A repository's files sync, its .git doesn't: commits go through its git remote
        self.assertIn(".git", d.ignored)
        self.assertIn(".git/**", d.ignored)

    def test_each_hour_the_machine_keeps_to_its_selection_not_its_configuration(self) -> None:
        self._run()
        d = self.daemon
        # Chosen here since: consume/watch added, consume/play removed (Choose files)
        self.kept.write_text("produce/x86-64_setup\nconsume/watch\n")
        d.drive["produce/new"] = "folder"  # from another machine
        d._sync_pass()
        d.events.clear()
        self._run("--apply", included=["produce"])  # The configuration changed: not read any more
        self.assertIn("unhide consume/watch", d.events)
        self.assertIn("hide consume/play/digital/games.tsv", d.events)
        self.assertIn("hide produce/new", d.events)
        self.assertIn("consume/watch/show.mkv", d.downloaded)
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
        self.assertIn(f"{_LIBRARY}/Windows/Game A", d.hidden)
        # The games' patterns go once they are hidden; the client was syncing already: no resume
        last_hide = max(i for i, e in enumerate(d.events) if e.startswith("hide"))
        self.assertGreater(d.events.index("ignore []"), last_hide)
        self.assertNotIn("resume", d.events)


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
