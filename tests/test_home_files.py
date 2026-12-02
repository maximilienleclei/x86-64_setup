import importlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


home_files = importlib.import_module("step.m_copy_home_files")


class HomeFileTests(unittest.TestCase):
    def test_home_files_in_persisted_directories_belong_to_the_user(self) -> None:
        # ~/app is persisted (a bind mount, left out by find -xdev): on a fresh
        # install its home_file entries stayed root's (2026-12-02).
        import shlex
        from unittest.mock import patch

        from util.shell import PROJECT_ROOT

        with patch.object(home_files, "chroot") as chroot, patch.object(
            home_files.os.path, "lexists", side_effect=lambda path: not str(path).endswith("forticlient.desktop")
        ):
            home_files._own_home_files(
                "max", [PROJECT_ROOT / "home_file/all", PROJECT_ROOT / "home_file/desktop"]
            )
        command = chroot.call_args.args[0]
        words = shlex.split(command)
        self.assertEqual(words[:3], ["chown", "-h", "max:max"])
        self.assertIn("/home/max/app/Claude Code/.claude", words)
        self.assertIn("/home/max/app/Codex CLI/config.toml", words)
        self.assertNotIn("-R", words)  # Only these entries: not what else the persisted directories hold
        # An entry removed since (an app this machine doesn't have) isn't asked for
        self.assertFalse([w for w in words if w.endswith("forticlient.desktop")])

    def test_a_fresh_install_gives_the_user_its_persisted_files_too(self) -> None:
        from unittest.mock import patch

        with patch.object(home_files, "chroot") as chroot:
            home_files.fix_home_ownership("max", "install")
        install = chroot.call_args.args[0]
        self.assertNotIn("-xdev", install)
        self.assertIn("-path /home/max/mnt -prune", install)
        self.assertIn("chown -h --from=root:root max:max", install)

        with patch.object(home_files, "chroot") as chroot:
            home_files.fix_home_ownership("max", "update")
        self.assertIn("-xdev", chroot.call_args.args[0])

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

    def test_hidden_menu_repeats_every_entry_in_every_submenu(self) -> None:
        import xml.etree.ElementTree as ET

        from config.apps import HIDDEN_MENU_ENTRIES
        from util.dot_desktop import HIDDEN_MENU_PATH, install_hidden_menu
        from util.testing import fake_build

        with fake_build() as build:
            home = build.home("max")
            home.mkdir(parents=True)
            install_hidden_menu(home)
            text = (home / HIDDEN_MENU_PATH).read_text()

        self.assertTrue(text.startswith("<!DOCTYPE Menu"))
        submenus = ET.fromstring(text[text.index("<Menu>"):]).findall("Menu")
        self.assertGreaterEqual(len(submenus), 11)
        for submenu in submenus:
            hidden = [item.text for item in submenu.findall("Exclude/Filename")]
            self.assertEqual(hidden, list(HIDDEN_MENU_ENTRIES))


if __name__ == "__main__":
    unittest.main()
