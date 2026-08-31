import importlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


home_files = importlib.import_module("step.m_copy_home_files")


class HomeFileTests(unittest.TestCase):
    def test_creates_configured_xdg_directories(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            config = home / ".config/user-dirs.dirs"
            config.parent.mkdir(parents=True)
            config.write_text(
                'XDG_DESKTOP_DIR="$HOME/Desktop"\n'
                'XDG_DOWNLOAD_DIR="$HOME/Downloads"\n'
                'XDG_PICTURES_DIR="$HOME/.local/share/user-dirs/Pictures"\n'
            )

            home_files._create_configured_xdg_directories(home)

            for relative_path in (
                "Desktop",
                "Downloads",
                ".local/share/user-dirs/Pictures",
            ):
                self.assertTrue((home / relative_path).is_dir())

    def test_does_not_create_configured_directory_outside_home(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            config = home / ".config/user-dirs.dirs"
            config.parent.mkdir(parents=True)
            config.write_text('XDG_DESKTOP_DIR="$HOME/../outside"\n')

            home_files._create_configured_xdg_directories(home)

            self.assertFalse((root / "home/outside").exists())

    def test_removes_obsolete_video_game_interface_desktop_entry(self) -> None:
        with TemporaryDirectory() as temporary:
            apps_dir = Path(temporary) / ".local/share/applications"
            apps_dir.mkdir(parents=True)
            obsolete = apps_dir / "VideoGameInterface.desktop"
            obsolete.write_text("[Desktop Entry]\n")

            home_files._remove_obsolete_home_desktop_files(apps_dir)

            self.assertFalse(obsolete.exists())

    def test_removes_the_old_apollo_desktop_entry(self) -> None:
        with TemporaryDirectory() as temporary:
            apps_dir = Path(temporary) / ".local/share/applications"
            apps_dir.mkdir(parents=True)
            obsolete = apps_dir / "Apollo.desktop"
            obsolete.write_text("[Desktop Entry]\n")

            home_files._remove_obsolete_home_desktop_files(apps_dir)

            self.assertFalse(obsolete.exists())


if __name__ == "__main__":
    unittest.main()
