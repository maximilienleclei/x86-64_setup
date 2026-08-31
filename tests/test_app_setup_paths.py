import importlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


app_wrappers = importlib.import_module("step.na_setup_app_wrappers")
app_data = importlib.import_module("step.ne_setup_app_data")
dropbox = importlib.import_module("step.nd_setup_dropbox")
cleanup = importlib.import_module("step.nf_cleanup_app_files")
dot_desktop = importlib.import_module("util.dot_desktop")


class AppSetupPathTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_sandboxed_wrappers_have_stable_install_commands(self) -> None:
        expected = {
            "arch-setup-proton-pass": "app/ProtonPass.sh",
            "arch-setup-signal": "app/Signal.sh",
            "signal-desktop": "app/Signal.sh",
            "arch-setup-wechat": "app/WeChat.sh",
            "wechat": "app/WeChat.sh",
            "arch-setup-kdeconnect": "app/KDEConnect.sh",
            "kdeconnect-app": "app/KDEConnect.sh",
            "arch-setup-steam": "app/Steam.sh",
            "arch-setup-cemu": "app/Cemu.sh",
            "arch-setup-rpcs3": "app/RPCS3.sh",
            "arch-setup-retroarch": "app/RetroArch.sh",
            "arch-setup-ryujinx": "app/Ryujinx.sh",
            "arch-setup-shadps4": "app/ShadPS4.sh",
            "arch-setup-qbittorrent": "app/qBittorrent.sh",
            "arch-setup-jellyfin": "app/Jellyfin.sh",
            "arch-setup-sunshine": "app/Sunshine.sh",
            "arch-setup-ludusavi": "app/Ludusavi.sh",
        }

        self.assertEqual(set(app_wrappers._SANDBOXED_APP_WRAPPERS), set(expected))
        for command, source in expected.items():
            self.assertEqual(app_wrappers._SANDBOXED_APP_WRAPPERS[command], source)
            self.assertTrue((self.project_root / source).is_file())

    def test_cemu_bin_uses_its_installed_binary_name(self) -> None:
        wrapper = (self.project_root / "app/Cemu.sh").read_text()

        self.assertEqual(dot_desktop.DESKTOP_PACKAGE_MAP["Cemu"], "cemu-bin")
        self.assertIn("-- /usr/bin/cemu", wrapper)
        self.assertNotIn("/usr/bin/Cemu", wrapper)

    def test_desktop_entries_do_not_depend_on_checkout_paths(self) -> None:
        expected = {
            "Cemu.desktop": "/usr/local/bin/arch-setup-cemu",
            "forticlient.desktop": "/usr/local/bin/arch-setup-forticlient %U",
            "KDEConnect.desktop": "/usr/local/bin/arch-setup-kdeconnect %U",
            "ProtonPass.desktop": "/usr/local/bin/arch-setup-proton-pass %U",
            "RPCS3.desktop": "/usr/local/bin/arch-setup-rpcs3",
            "RetroArch.desktop": "/usr/local/bin/arch-setup-retroarch",
            "Ryujinx.desktop": "/usr/local/bin/arch-setup-ryujinx",
            "ShadPS4.desktop": "/usr/local/bin/arch-setup-shadps4",
            "Signal.desktop": "/usr/local/bin/arch-setup-signal %U",
            "Steam.desktop": "/usr/local/bin/arch-setup-steam %U",
            "VSCodium.desktop": "/usr/local/bin/code %F",
            "WeChat.desktop": "/usr/local/bin/arch-setup-wechat %U",
            "Sunshine.desktop": "/usr/bin/systemctl --user start --no-block sunshine.service",
            "Ludusavi.desktop": "/usr/local/bin/arch-setup-ludusavi",
        }

        desktop_root = self.project_root / "home_file/all/.local/share/applications"
        for filename, command in expected.items():
            desktop = (desktop_root / filename).read_text()
            self.assertIn(f"Exec={command}", desktop)
            self.assertNotIn("/home/maximilienleclei/cloud/arch_setup", desktop)

    def test_sandboxed_app_cleanup_removes_vendor_entries(self) -> None:
        with TemporaryDirectory() as temp_dir:
            applications_dir = Path(temp_dir) / "usr/share/applications"
            applications_dir.mkdir(parents=True)
            package_entries = {
                "com.libretro.RetroArch.desktop": "RetroArch",
                "com.mtkennerly.ludusavi.desktop": "Ludusavi",
                "dev.lizardbyte.app.Sunshine.desktop": "Sunshine",
                "sunshine.desktop": "Sunshine",
                "info.cemu.Cemu.desktop": "Cemu",
            }
            for filename, name in package_entries.items():
                (applications_dir / filename).write_text(
                    f"[Desktop Entry]\nName={name}\n"
                )

            with patch.object(
                cleanup,
                "build_path",
                side_effect=lambda path: Path(temp_dir) / path.lstrip("/"),
            ):
                cleanup._remove_sandboxed_apps_dot_desktop_files()

            for filename in package_entries:
                self.assertFalse((applications_dir / filename).exists())

    def test_emulator_homes_do_not_use_the_dropbox_game_tree(self) -> None:
        files = [
            self.project_root / "app/Cemu.sh",
            self.project_root / "app/RPCS3.sh",
            self.project_root / "app/RetroArch.sh",
            self.project_root / "app/Ryujinx.sh",
            self.project_root / "app/ShadPS4.sh",
            self.project_root / "step/n_setup_apps.py",
            self.project_root / "step/o_configure_session.py",
        ]

        for path in files:
            content = path.read_text()
            self.assertNotIn("video_game", content)

    def test_emulator_homes_are_persistent_app_directories(self) -> None:
        source = (self.project_root / "step/ne_setup_app_data.py").read_text()

        for emulator in ("Cemu", "RPCS3", "RetroArch", "Ryujinx", "ShadPS4"):
            self.assertIn(f'"{emulator}"', source)

        for name in (
            "Cemu.sh",
            "RPCS3.sh",
            "RetroArch.sh",
            "Ryujinx.sh",
            "ShadPS4.sh",
        ):
            wrapper = (self.project_root / "app" / name).read_text()
            self.assertIn("/home/max/app/", wrapper)

    def test_sunshine_state_is_migrated_into_its_persistent_app_home(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            legacy_config = home / ".config/sunshine"
            legacy_config.mkdir(parents=True)
            (legacy_config / "sunshine.conf").write_text("marker")
            app_home = home / "app/Sunshine"

            with (
                patch.object(app_data, "user_home", return_value=home),
                patch.object(app_data, "chroot") as chroot,
            ):
                app_data._setup_sunshine("max")

            app_config = app_home / ".config/sunshine"
            self.assertEqual((app_config / "sunshine.conf").read_text(), "marker")
            self.assertFalse(legacy_config.exists())
            chroot.assert_any_call("usermod --append --groups input max")
            chroot.assert_any_call("chown -R max:max /home/max/app/Sunshine")

    def test_sunshine_migrates_the_previous_apollo_app_home(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            legacy_home = home / "app/Apollo"
            legacy_config = legacy_home / ".config/sunshine"
            legacy_config.mkdir(parents=True)
            (legacy_config / "sunshine.conf").write_text("marker")
            (legacy_home / "apps.json").write_text("legacy")

            with (
                patch.object(app_data, "user_home", return_value=home),
                patch.object(app_data, "chroot"),
            ):
                app_data._setup_sunshine("max")

            app_home = home / "app/Sunshine"
            self.assertEqual(
                (app_home / ".config/sunshine/sunshine.conf").read_text(),
                "marker",
            )
            self.assertEqual((app_home / "apps.json").read_text(), "legacy")
            self.assertFalse(legacy_home.exists())

    def test_ludusavi_config_is_moved_into_its_persistent_app_home(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            legacy_config = home / ".config/ludusavi"
            legacy_config.mkdir(parents=True)
            (legacy_config / "config.yaml").write_text("marker: legacy\n")

            with patch.object(app_data, "user_home", return_value=home):
                app_data._setup_ludusavi("max")

            app_config = home / "app/Ludusavi/.config/ludusavi"
            self.assertFalse(legacy_config.exists())
            self.assertEqual(
                (app_config / "config.yaml").read_text(), "marker: legacy\n"
            )

    def test_dropbox_state_is_native_and_has_no_home_aliases(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            dropbox_home = home / "app/Dropbox"
            dropbox_home.mkdir(parents=True)
            for state_dir in (".dropbox", ".dropbox-dist"):
                (home / state_dir).mkdir()
                (home / state_dir / "marker").write_text(state_dir)
                (dropbox_home / state_dir).mkdir()

            stale_link = home / ".dropbox-dist-old-j0btujkg"
            stale_link.symlink_to("app/Dropbox/.dropbox-dist")
            update_tmp = home / ".dropbox-dist-tmp-example"
            update_tmp.mkdir()
            (update_tmp / "marker").write_text("tmp")

            with patch.object(dropbox, "user_home", return_value=home):
                dropbox._setup_dropbox_state_paths("max")

            for state_dir in (".dropbox", ".dropbox-dist"):
                state_path = home / state_dir
                app_state_path = dropbox_home / state_dir
                self.assertTrue(app_state_path.is_dir())
                self.assertFalse(state_path.exists())
                self.assertFalse(state_path.is_symlink())
                self.assertEqual((app_state_path / "marker").read_text(), state_dir)

            self.assertFalse(stale_link.exists())
            self.assertFalse(stale_link.is_symlink())
            self.assertFalse(update_tmp.exists())
            self.assertEqual(
                (dropbox_home / update_tmp.name / "marker").read_text(), "tmp"
            )


if __name__ == "__main__":
    unittest.main()
