import importlib
import importlib.util
import tempfile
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
_DROPIN = "/etc/systemd/user/protondrive.service.d/10-x86-64-setup.conf"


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
                # The game library is more than any disk.
                self.assertIn("consume/play/digital/content", config.proton_drive_excluded)

    def test_desktop_also_leaves_out_videos_and_old_projects(self) -> None:
        for host in HOSTS:
            with fake_build():
                excluded = load_config(host).proton_drive_excluded
            with self.subTest(host=host):
                extra = {"consume/watch/content", "produce/[Archived]"}
                self.assertEqual(extra <= set(excluded), host == "desktop")
                # The ROMs Syncthing shares with the phones stay.
                self.assertNotIn("consume#play#digital#content", excluded)

    def test_package_has_no_fuse_helper(self) -> None:
        recipe = (_ROOT / "package" / proton_drive.PROTON_DRIVE_PACKAGE / "PKGBUILD").read_text()
        # Without it the client never mounts a virtual drive: a plain folder.
        self.assertIn('rm "$pkgdir/usr/bin/protondrive-vfs"', recipe)
        self.assertNotIn("fuse3", recipe)
        # The daemon is a Bun executable, broken by strip.
        self.assertIn("'!strip'", recipe)
        self.assertNotIn("SKIP", recipe)

    def test_daemon_is_built_with_parallel_new_downloads(self) -> None:
        folder = _ROOT / "package" / proton_drive.PROTON_DRIVE_PACKAGE
        recipe = (folder / "PKGBUILD").read_text()
        self.assertIn('"parallel-new-downloads.patch"', recipe)
        self.assertIn("makedepends=('bun')", recipe)
        self.assertIn('release/protondrive" "$pkgdir/usr/bin/protondrive"', recipe)
        patch_text = (folder / "parallel-new-downloads.patch").read_text()
        self.assertIn("const NEW_DOWNLOAD_CONCURRENCY = 12;", patch_text)
        self.assertIn("const LISTING_PREFETCH_CONCURRENCY = 8;", patch_text)

    def test_service_syncs_the_chosen_folder_without_the_excluded_ones(self) -> None:
        with fake_build() as build:
            app_services.setup_proton_drive(["consume/play/digital/content"])

            dropin = build.read(_DROPIN)
            self.assertIn('Environment="PROTON_DRIVE_SYNC_DIR=%h/cloud/Proton Drive"\n', dropin)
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
            self.assertIn("BindsTo=protondrive.service", unit)
            self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-proton-drive-ready\n", unit)
            # Started by the client's service itself: wanted by the target, it
            # would be in an ordering cycle and dropped.
            self.assertIn(f"[Unit]\nUpholds={_READY}\n", dropin)
            self.assertNotIn("[Install]", unit)
            wants = build.path("/etc/systemd/user/graphical-session.target.wants")
            self.assertFalse((wants / _READY).is_symlink())
            self.assertEqual(
                str((wants / "protondrive.service").readlink()),
                "/usr/lib/systemd/user/protondrive.service",
            )
            hook = build.path("/usr/local/lib/x86-64-setup/git-hooks/pre-push")
            self.assertEqual(hook.stat().st_mode & 0o777, 0o755)
            # No FUSE mount any more, for root to read.
            self.assertFalse(build.path("/etc/fuse.conf").exists())

    def _install(self, cached: bool) -> str:
        with fake_build() as build:
            archive = (
                "/home/max/.cache/paru/clone/x86-64-setup-kosidhar-protondrive/"
                f"kosidhar-protondrive-{proton_drive._pinned_version()}"
                "-x86_64.pkg.tar.zst"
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
    """The client as the readiness script sees it: settings, pause, sync passes, free."""

    def __init__(self, drive: set[str]):
        self.drive = drive  # What Proton Drive has (paths)
        self.ignored: list[str] = []
        self.paused = True
        self.synced = False
        self.online_only: set[str] = set()
        self.events: list[str] = []
        self.downloaded: set[str] = set()

    def _sync_pass(self) -> None:
        # What a pass downloads: neither ignored nor hidden.
        for path in self.drive:
            if path not in self.ignored and path not in self.online_only:
                self.downloaded.add(path)
        self.synced = True

    def control(self, method, route, body=None):
        if route == "/drive/settings":
            self.ignored = list(body["ignorePatterns"])
            self.events.append(f"ignore {sorted(p for p in self.ignored if '/' in p and '*' not in p)}")
            return {"ok": True}
        raise AssertionError(route)

    def protondrive(self, *args):
        if args == ("resume",):
            self.paused = False
            self.events.append("resume")
            self._sync_pass()
            return ""
        if args[0] == "free":
            path = args[1].removeprefix("/my-files/")
            if path not in self.drive:
                raise RuntimeError(f"Not in Proton Drive: {path}")
            self.online_only.add(path)
            self.events.append(f"free {path}")
            return ""
        raise AssertionError(args)

    def status(self):
        return {
            "loggedIn": True,
            "state": "paused" if self.paused else "idle",
            "lastSyncAt": 1 if self.synced else None,
            "stats": {"totalFiles": 0},
        }


class ProtonDriveReadyTests(unittest.TestCase):
    def _run(self, daemon: _FakeDaemon, excluded: list[str], marker: str | None = None) -> Path:
        ready = _load_ready_script()
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / "cloud/Proton Drive/consume").mkdir(parents=True)
            state = home / ".local/share/proton-drive-ubuntu"
            state.mkdir(parents=True)
            excluded_list = home / "excluded"
            excluded_list.write_text("".join(f"{p}\n" for p in excluded))
            if marker is not None:
                (state / "x86-64-setup-excluded").write_text(marker)
            with (
                patch.object(ready, "FOLDER", home / "cloud/Proton Drive"),
                patch.object(ready, "MARKER", state / "x86-64-setup-excluded"),
                patch.object(ready, "EXCLUDED_LIST", excluded_list),
                patch.object(ready, "control", daemon.control),
                patch.object(ready, "protondrive", daemon.protondrive),
                patch.object(ready, "status", daemon.status),
                patch.object(ready, "POLL_S", 0),
                patch.object(ready, "log", lambda message: None),
            ):
                ready.main()
                self.assertTrue((state / "x86-64-setup-excluded").exists())
        return home

    def test_first_sync_never_downloads_the_excluded_folders(self) -> None:
        daemon = _FakeDaemon({"produce", "consume/play/digital/content"})
        self._run(daemon, ["consume/play/digital/content"])

        self.assertEqual(daemon.downloaded, {"produce"})
        self.assertEqual(
            daemon.events,
            [
                "ignore ['consume/play/digital/content']",  # before the sync resumes
                "resume",
                "free consume/play/digital/content",  # once the pass has indexed it
                "ignore []",  # online-only now: games come back one by one
            ],
        )
        self.assertNotIn(".git", daemon.ignored)  # repositories sync

    def test_an_excluded_folder_not_in_proton_drive_stays_ignored(self) -> None:
        daemon = _FakeDaemon({"produce"})
        self._run(daemon, ["consume/play/digital/content"])

        self.assertEqual(daemon.online_only, set())
        self.assertIn("consume/play/digital/content", daemon.ignored)

    def test_ignore_patterns_match_the_excluded_folder_only(self) -> None:
        ready = _load_ready_script()
        # Ignore patterns are globs: [Archived] would be a character class.
        self.assertEqual(
            ready.path_patterns("produce/[Archived]"),
            ["produce/\\[Archived\\]", "produce/\\[Archived\\]/**"],
        )
        self.assertEqual(ready.path_patterns("consume/watch/content"),
                         ["consume/watch/content", "consume/watch/content/**"])

    def test_later_starts_only_set_the_ignore_list(self) -> None:
        daemon = _FakeDaemon({"produce", "consume/play/digital/content"})
        daemon.paused, daemon.online_only = False, {"consume/play/digital/content"}
        self._run(daemon, ["consume/play/digital/content"], marker="consume/play/digital/content\n")

        self.assertEqual(daemon.events, ["ignore []"])
        self.assertNotIn(".git", daemon.ignored)


if __name__ == "__main__":
    unittest.main()
