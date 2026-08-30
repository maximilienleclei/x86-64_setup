import importlib
from tempfile import TemporaryDirectory
import unittest
from pathlib import Path
from unittest.mock import patch


setup_apps = importlib.import_module("step.n_setup_apps")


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
            "arch-setup-cemu": "app/emulator/Cemu.sh",
            "arch-setup-rpcs3": "app/emulator/RPCS3.sh",
            "arch-setup-retroarch": "app/emulator/RetroArch.sh",
            "arch-setup-ryujinx": "app/emulator/Ryujinx.sh",
            "arch-setup-shadps4": "app/emulator/ShadPS4.sh",
            "arch-setup-qbittorrent": "app/qBittorrent.sh",
            "arch-setup-jellyfin": "app/Jellyfin.sh",
        }

        self.assertEqual(set(setup_apps._SANDBOXED_APP_WRAPPERS), set(expected))
        for command, source in expected.items():
            self.assertEqual(setup_apps._SANDBOXED_APP_WRAPPERS[command], source)
            self.assertTrue((self.project_root / source).is_file())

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
        }

        desktop_root = self.project_root / "home_file/all/.local/share/applications"
        for filename, command in expected.items():
            desktop = (desktop_root / filename).read_text()
            self.assertIn(f"Exec={command}", desktop)
            self.assertNotIn("/home/maximilienleclei/cloud/arch_setup", desktop)

    def test_sandboxed_app_cleanup_removes_current_retroarch_entry(self) -> None:
        with TemporaryDirectory() as temp_dir:
            applications_dir = Path(temp_dir) / "usr/share/applications"
            applications_dir.mkdir(parents=True)
            package_entry = applications_dir / "com.libretro.RetroArch.desktop"
            package_entry.write_text("[Desktop Entry]\nName=RetroArch\n")

            with patch.object(
                setup_apps,
                "build_path",
                side_effect=lambda path: Path(temp_dir) / path.lstrip("/"),
            ):
                setup_apps._remove_sandboxed_apps_dot_desktop_files()

            self.assertFalse(package_entry.exists())

    def test_dropbox_paths_match_the_synced_directory_case(self) -> None:
        files = [
            self.project_root / "app/emulator/Cemu.sh",
            self.project_root / "app/emulator/RPCS3.sh",
            self.project_root / "app/emulator/RetroArch.sh",
            self.project_root / "app/emulator/Ryujinx.sh",
            self.project_root / "app/emulator/ShadPS4.sh",
            self.project_root / "home_file/all/.local/share/applications/VideoGameInterface.desktop",
            self.project_root / "step/n_setup_apps.py",
            self.project_root / "step/o_configure_session.py",
        ]

        for path in files:
            content = path.read_text()
            self.assertNotIn("/home/max/cloud/dropbox", content)
            self.assertNotIn("/home/{username}/cloud/dropbox", content)

    def test_dropbox_state_is_kept_in_the_persistent_app_home(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            with patch.object(setup_apps, "user_home", return_value=home):
                setup_apps._create_app_directories("max")
                setup_apps._setup_dropbox_state_paths("max")

            for state_dir in (".dropbox", ".dropbox-dist"):
                state_path = home / state_dir
                app_state_path = home / "app/Dropbox" / state_dir
                self.assertTrue(app_state_path.is_dir())
                self.assertTrue(state_path.is_symlink())
                self.assertEqual(state_path.resolve(), app_state_path.resolve())

    def test_brave_does_not_bind_proc_mounts_symlink(self) -> None:
        wrapper = (self.project_root / "app/Brave.sh").read_text()
        self.assertNotIn('proc_dir/mounts" /proc/mounts', wrapper)

    def test_brave_keeps_chromium_sandbox_enabled(self) -> None:
        wrapper = (self.project_root / "app/Brave.sh").read_text()
        self.assertNotIn("--no-sandbox", wrapper)
        self.assertIn("--cap-drop ALL", wrapper)

    def test_brave_only_binds_optional_downloads_directory_when_present(self) -> None:
        wrapper = (self.project_root / "app/Brave.sh").read_text()
        self.assertIn("downloads_binds=()", wrapper)
        self.assertIn("if [ -d /home/max/Downloads ]; then", wrapper)
        self.assertIn('"${downloads_binds[@]}"', wrapper)
        self.assertNotIn(
            "--bind /home/max/Downloads /home/max/Downloads \\",
            wrapper,
        )

    def test_qbittorrent_does_not_map_storage_directories(self) -> None:
        wrapper = (self.project_root / "app/qBittorrent.sh").read_text()
        self.assertNotIn("play/local", wrapper)
        self.assertNotIn("storage_root", wrapper)
        self.assertNotIn("storage_binds", wrapper)

    def test_qbittorrent_setup_has_no_per_storage_categories(self) -> None:
        source = (self.project_root / "step/n_setup_apps.py").read_text()
        self.assertNotIn("_generate_categories", source)
        self.assertNotIn("categories.json", source)
        self.assertIn("Session\\\\DefaultSavePath=/config/downloads", source)

    def test_generated_services_use_installed_wrappers(self) -> None:
        source = (self.project_root / "step/n_setup_apps.py").read_text()
        self.assertIn("ExecStart=/usr/local/bin/arch-setup-jellyfin", source)
        self.assertIn("ExecStart=/usr/local/bin/arch-setup-qbittorrent", source)
        self.assertNotIn("/home/{username}/cloud/arch_setup/app/", source)


if __name__ == "__main__":
    unittest.main()
