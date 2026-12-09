import datetime
import importlib
import importlib.util
import unittest
from pathlib import Path

from config.loader import load_config
from util.testing import fake_build

services = importlib.import_module("build.nb_setup_app_services")
ROOT = Path(__file__).parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


upload = _load("backup_upload", ROOT / "config/setup/backup/backup_upload.py")
ready = _load("proton_drive_ready", ROOT / "config/app/Proton Drive/system/proton_drive_ready.py")


class BackupSetupTests(unittest.TestCase):
    def test_one_nightly_timer_packs_as_root_and_the_session_sends(self) -> None:
        with fake_build() as build:
            services.setup_backup("max")
            self.assertIn("systemctl enable x86-64-setup-backup-pack.timer", build.chroot_commands)
            # The upload has no timer: the pack starts it in the session, else it runs once Proton Drive is ready
            self.assertFalse(build.path("/etc/systemd/user/x86-64-setup-backup-upload.timer").exists())
            self.assertTrue(build.path(
                "/etc/systemd/user/x86-64-setup-proton-drive-ready.service.wants/x86-64-setup-backup-upload.service"
            ).is_symlink())
            pack = build.read("/usr/local/bin/x86-64-setup-backup-pack")
            self.assertIn('systemctl --user --machine="$user@" start --no-block x86-64-setup-backup-upload.service',
                          pack)
            self.assertEqual(build.read("/etc/x86-64-setup/backup-user"), "max\n")
            for command in ("x86-64-setup-backup-pack", "x86-64-setup-backup-upload"):
                self.assertTrue(build.path(f"/usr/local/bin/{command}").stat().st_mode & 0o111)

    def test_the_backup_folder_is_never_synced(self) -> None:
        self.assertEqual(upload.FOLDER, ready.BACKUP_FOLDER)
        self.assertIn(ready.BACKUP_FOLDER, ready.IGNORED)
        self.assertIn(f"{ready.BACKUP_FOLDER}/**", ready.IGNORED)

    def test_what_proton_drive_and_nextcloud_keep_is_never_backed_up(self) -> None:
        # Where /persist keeps them (persisting_moved), not where the home shows them: each is its service's
        with fake_build():
            config = load_config("desktop")
        patterns = [line for line in (ROOT / "config/setup/backup/exclude").read_text().splitlines()
                    if line.startswith("./")]
        for shown, kept in config.persisting_moved.items():
            path = "./home/max/" + kept.removeprefix("~/")
            self.assertTrue(any(path == p or path.startswith(p + "/") for p in patterns), (shown, path))

    def test_exclude_patterns_are_anchored_at_persist(self) -> None:
        for line in (ROOT / "config/setup/backup/exclude").read_text().splitlines():
            if line.strip() and not line.startswith("#"):
                self.assertTrue(line.startswith(("./", "*")), line)


class RetentionTests(unittest.TestCase):
    NOW = datetime.datetime(2026, 12, 20, 3, 0)

    def names(self, *specs: str) -> list[str]:
        return [f"desktop-{spec}.tar.zst" for spec in specs]

    def test_a_week_and_the_full_archive_it_builds_on_are_kept(self) -> None:
        names = self.names(
            "2026-12-06_0230-full", "2026-12-07_0230-incr",
            "2026-12-13_0230-full", "2026-12-14_0230-incr", "2026-12-15_0230-incr",
            "2026-12-19_0230-incr",
        )
        # 12-13's full is older than the week but 12-14 onwards build on it.
        self.assertEqual(upload.to_delete(names, self.NOW), names[:2])

    def test_nothing_goes_while_no_full_archive_is_older_than_a_week(self) -> None:
        names = self.names("2026-12-15_0230-full", "2026-12-16_0230-incr")
        self.assertEqual(upload.to_delete(names, self.NOW), [])

    def test_other_files_are_left_alone(self) -> None:
        names = ["notes.txt", *self.names("2026-12-01_0230-full", "2026-12-14_0230-full")]
        self.assertEqual(upload.to_delete(names, self.NOW), [])


if __name__ == "__main__":
    unittest.main()
