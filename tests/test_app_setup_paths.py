import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


setup_apps = importlib.import_module("step.n_setup_apps")


class AppSetupPathTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_sandboxed_wrappers_have_stable_install_commands(self) -> None:
        expected = {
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
            "RPCS3.desktop": "/usr/local/bin/arch-setup-rpcs3",
            "RetroArch.desktop": "/usr/local/bin/arch-setup-retroarch",
            "Ryujinx.desktop": "/usr/local/bin/arch-setup-ryujinx",
            "ShadPS4.desktop": "/usr/local/bin/arch-setup-shadps4",
            "Steam.desktop": "/usr/local/bin/arch-setup-steam %U",
            "VSCodium.desktop": "/usr/local/bin/code %F",
        }

        desktop_root = self.project_root / "home_file/all/.local/share/applications"
        for filename, command in expected.items():
            desktop = (desktop_root / filename).read_text()
            self.assertIn(f"Exec={command}", desktop)
            self.assertNotIn("/home/maximilienleclei/cloud/arch_setup", desktop)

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

    def test_cloud_client_placeholder_directories_are_not_created(self) -> None:
        with tempfile.TemporaryDirectory() as home_dir:
            with patch.object(setup_apps, "user_home", return_value=Path(home_dir)):
                setup_apps._create_app_directories("max")

            for name in ("dropbox", "nextcloud", "proton_drive"):
                self.assertFalse((Path(home_dir) / "cloud" / name).exists())

            self.assertTrue(
                (Path(home_dir) / "cloud/Dropbox/video_game/interface").is_dir()
            )

    def test_brave_does_not_bind_proc_mounts_symlink(self) -> None:
        wrapper = (self.project_root / "app/Brave.sh").read_text()
        self.assertNotIn('proc_dir/mounts" /proc/mounts', wrapper)

    def test_generated_services_use_installed_wrappers(self) -> None:
        source = (self.project_root / "step/n_setup_apps.py").read_text()
        self.assertIn("ExecStart=/usr/local/bin/arch-setup-jellyfin", source)
        self.assertIn("ExecStart=/usr/local/bin/arch-setup-qbittorrent", source)
        self.assertNotIn("/home/{username}/cloud/arch_setup/app/", source)


if __name__ == "__main__":
    unittest.main()
