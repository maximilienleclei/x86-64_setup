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
            home_files.os.path, "lexists", side_effect=lambda path: not str(path).endswith("fortivpn.desktop")
        ):
            home_files._own_home_files(
                "max", [PROJECT_ROOT / "config/home/all", PROJECT_ROOT / "config/home/desktop"]
            )
        command = chroot.call_args.args[0]
        words = shlex.split(command)
        self.assertEqual(words[:3], ["chown", "-h", "max:max"])
        self.assertIn("/home/max/app/Claude Code/.claude", words)
        self.assertIn("/home/max/app/Codex CLI/config.toml", words)
        self.assertNotIn("-R", words)  # Only these entries: not what else the persisted directories hold
        # An entry removed since (an app this machine doesn't have) isn't asked for
        self.assertFalse([w for w in words if w.endswith("fortivpn.desktop")])

    def test_an_app_this_host_does_not_install_does_not_start_at_login(self) -> None:
        # The Deck excludes nextcloud-client: its autostart entry failed at every login (2026-12-03 on)
        from types import SimpleNamespace
        from unittest.mock import patch

        from util import dot_desktop
        from util.shell import PROJECT_ROOT

        autostart = PROJECT_ROOT / "config/home/all/.config/autostart"
        self.assertEqual(dot_desktop.DESKTOP_PACKAGE_MAP.get("Nextcloud"), "nextcloud-client")
        self.assertTrue((autostart / "Nextcloud.desktop").is_file())
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            for entry in autostart.glob("*.desktop"):
                (folder / entry.name).write_text(entry.read_text())
            missing = lambda command, check=True: SimpleNamespace(returncode=1 if "nextcloud-client" in command else 0)
            dot_desktop.remove_uninstalled_desktop_files(folder, missing)
            left = sorted(p.name for p in folder.iterdir())
        self.assertNotIn("Nextcloud.desktop", left)
        self.assertIn("protonpass.desktop", left)  # Not an app's that a host can leave out: stays

        with TemporaryDirectory() as directory, \
                patch.object(home_files, "user_home", return_value=Path(directory)), \
                patch.object(home_files, "run_cmd"), patch.object(home_files, "chroot"), \
                patch.object(home_files.app_homes, "rename_app_homes"), \
                patch.object(home_files, "install_hidden_menu"), \
                patch.object(home_files, "_create_configured_xdg_directories"), \
                patch.object(home_files, "_own_home_files"), \
                patch.object(home_files, "remove_uninstalled_desktop_files") as remove:
            home_files.m_copy_home_files("max", "deck")
            folders = [call.args[0] for call in remove.call_args_list]
            self.assertIn(Path(directory) / ".config/autostart", folders)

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
