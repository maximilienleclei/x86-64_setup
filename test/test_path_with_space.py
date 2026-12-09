"""The checkout is in "Proton Drive": no command may split its path."""

import importlib
import shlex
import unittest
from pathlib import Path
from unittest.mock import patch

from util.testing import fake_build

bootloader = importlib.import_module("build.f_setup_bootloader")
home_files = importlib.import_module("build.m_copy_home_files")


class PathWithSpaceTests(unittest.TestCase):
    def test_boot_hooks_and_home_files_are_copied_from_it(self) -> None:
        root = Path("/a folder/checkout")
        commands: list[str] = []
        with (
            fake_build(),
            patch.object(bootloader, "INITCPIO_DIR", root / "config/system/mkinitcpio"),
            patch.object(bootloader, "run_cmd", side_effect=commands.append),
        ):
            bootloader._install_impermanence_hooks()
        with (
            fake_build(),
            patch.object(home_files, "PROJECT_ROOT", root),
            patch.object(home_files, "run_cmd", side_effect=commands.append),
            patch.object(Path, "exists", return_value=True),
            patch.object(home_files, "_create_configured_xdg_directories"),
            patch.object(home_files, "install_hidden_menu"),
            patch.object(home_files, "_remove_obsolete_home_desktop_files"),
            patch.object(home_files, "remove_uninstalled_desktop_files"),
            patch.object(home_files, "chroot"),
        ):
            home_files.m_copy_home_files("max", "desktop")
        self.assertEqual(len(commands), 6)
        for command in commands:
            words = [word for word in shlex.split(command) if not word.startswith("-")]
            self.assertEqual(len(words), 3, command)
            self.assertTrue(words[1].startswith(str(root)), command)
