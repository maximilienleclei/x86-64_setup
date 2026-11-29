import importlib
import os
import unittest

from config.apps import RENAMED_APP_HOMES, app_home_names
from util.testing import fake_build

app_homes = importlib.import_module("step.ma_rename_app_homes")


class RenameAppHomesTests(unittest.TestCase):
    def test_folder_moves_and_its_own_paths_follow(self) -> None:
        with fake_build() as build:
            claude = build.home() / "app/claude"
            (claude / ".local/share/claude/versions").mkdir(parents=True)
            (claude / ".local/share/claude/versions/2.1").write_text("binary")
            (claude / ".local/bin").mkdir(parents=True)
            (claude / ".local/bin/claude").symlink_to("/home/max/app/claude/.local/share/claude/versions/2.1")
            (claude / "settings.json").write_text('{"dir": "/home/max/app/claude/plugins", "x": "/home/max/app/claudex"}')
            (claude / "projects").mkdir()
            (claude / "projects/old.json").write_text("/home/max/app/claude/kept")

            app_homes.rename_app_homes("max")

            new = build.home() / "app/Claude"
            self.assertEqual(
                os.readlink(new / ".local/bin/claude"),
                "/home/max/app/Claude/.local/share/claude/versions/2.1",
            )
            self.assertEqual(
                (new / "settings.json").read_text(),
                '{"dir": "/home/max/app/Claude/plugins", "x": "/home/max/app/claudex"}',
            )
            self.assertEqual((new / "projects/old.json").read_text(), "/home/max/app/claude/kept")
            # The running system's programs still find it until the reboot.
            self.assertEqual(os.readlink(claude), "Claude")

    def test_a_second_build_changes_nothing(self) -> None:
        with fake_build() as build:
            (build.home() / "app/adb/.android").mkdir(parents=True)

            app_homes.rename_app_homes("max")
            app_homes.rename_app_homes("max")

            self.assertTrue((build.home() / "app/Android Debug Bridge/.android").is_dir())
            self.assertTrue((build.home() / "app/adb").is_symlink())

    def test_steamcmd_home_replaces_the_old_install(self) -> None:
        with fake_build() as build:
            (build.home() / "app/steamcmd/.steam").mkdir(parents=True)
            (build.home() / "app/SteamCMD").mkdir()
            (build.home() / "app/SteamCMD/steamcmd.sh").write_text("old install")

            app_homes.rename_app_homes("max")

            new = build.home() / "app/SteamCMD"
            self.assertTrue((new / ".steam").is_dir())
            self.assertFalse((new / "steamcmd.sh").exists())

    def test_tray_settings_join_syncthing(self) -> None:
        with fake_build() as build:
            (build.home() / "app/Syncthing").mkdir(parents=True)
            (build.home() / "app/Syncthing/config.xml").write_text("syncthing")
            (build.home() / "app/SyncthingTray/.config").mkdir(parents=True)
            (build.home() / "app/SyncthingTray/.config/syncthingtray.ini").write_text("tray")

            app_homes.rename_app_homes("max")

            syncthing = build.home() / "app/Syncthing"
            self.assertEqual((syncthing / "config.xml").read_text(), "syncthing")
            self.assertEqual((syncthing / ".config/syncthingtray.ini").read_text(), "tray")
            self.assertEqual(os.readlink(build.home() / "app/SyncthingTray"), "Syncthing")

    def test_two_real_folders_stop_the_build(self) -> None:
        with fake_build() as build:
            (build.home() / "app/codex").mkdir(parents=True)
            (build.home() / "app/Codex").mkdir()

            with self.assertRaises(RuntimeError):
                app_homes.rename_app_homes("max")

    def test_the_boot_removes_the_old_names(self) -> None:
        with fake_build() as build:
            app_homes.rename_app_homes("max")

            self.assertEqual(
                build.read(app_homes.OLD_NAMES_FILE).split(), list(RENAMED_APP_HOMES)
            )
            self.assertIn(
                "systemctl enable x86-64-setup-remove-old-app-links.service",
                build.chroot_commands,
            )
            self.assertTrue(build.path("/usr/local/bin/x86-64-setup-remove-old-app-links").is_file())

    def test_no_new_name_is_an_old_one(self) -> None:
        for old in RENAMED_APP_HOMES:
            self.assertNotIn(old, app_home_names())


if __name__ == "__main__":
    unittest.main()
