"""config/setup/backup/backup_restore.py: which archives put /persist back."""

import importlib.util
import unittest
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "backup_restore", Path(__file__).parents[1] / "config/setup/backup/backup_restore.py")
restore = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(restore)

NAMES = [
    "desktop-2026-12-02_0230-full.tar.zst",
    "desktop-2026-12-03_0230-incr.tar.zst",
    "desktop-2026-12-09_0230-full.tar.zst",
    "desktop-2026-12-08_0230-incr.tar.zst",
    "desktop-2026-12-10_0230-incr.tar.zst",
    "desktop-2026-12-11_0230-incr.tar.zst",
    "notes.txt",
]


class ChosenArchivesTests(unittest.TestCase):
    def test_the_last_full_archive_then_each_daily_one_in_order(self) -> None:
        self.assertEqual(restore.chosen(NAMES), [
            "desktop-2026-12-09_0230-full.tar.zst",
            "desktop-2026-12-10_0230-incr.tar.zst",
            "desktop-2026-12-11_0230-incr.tar.zst",
        ])

    def test_the_state_of_a_day(self) -> None:
        self.assertEqual(restore.chosen(NAMES, "2026-12-08"), [
            "desktop-2026-12-02_0230-full.tar.zst",
            "desktop-2026-12-03_0230-incr.tar.zst",
            "desktop-2026-12-08_0230-incr.tar.zst",
        ])
        self.assertEqual(restore.chosen(NAMES, "2026-12-10"), [
            "desktop-2026-12-09_0230-full.tar.zst",
            "desktop-2026-12-10_0230-incr.tar.zst",
        ])

    def test_nothing_without_a_full_archive(self) -> None:
        self.assertEqual(restore.chosen(NAMES, "2026-12-01"), [])
        self.assertEqual(restore.chosen(["desktop-2026-12-03_0230-incr.tar.zst"]), [])


if __name__ == "__main__":
    unittest.main()
