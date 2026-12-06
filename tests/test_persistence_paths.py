import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config.loader import load_config


persistence = importlib.import_module("step.c_mount_persisting_dirs")


class PersistencePathTests(unittest.TestCase):
    def test_persists_downloads(self) -> None:
        self.assertIn("~/Downloads", load_config("desktop").persisting_dirs)
        self.assertIn("~/cloud", load_config("desktop").persisting_dirs)
        self.assertNotIn(
            "~/consume#play#digital#content#19851120 Windows",
            load_config("desktop").persisting_dirs,
        )
        self.assertIn("~/consume#play#digital#content", load_config("desktop").persisting_dirs)
        self.assertNotIn("~/ludusavi-backup", load_config("desktop").persisting_dirs)

    def test_home_windows_folder_moves_into_the_content_folder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "persist/home/max"
            old = home / "consume#play#digital#content#19851120 Windows"
            (old / "Some Game").mkdir(parents=True)
            with patch.object(persistence, "BUILD_ROOT", root):
                persistence._migrate_home_windows_folder("max")
                persistence._migrate_home_windows_folder("max")  # a second build: nothing left to move
            self.assertFalse(old.exists())
            self.assertTrue((home / "consume#play#digital#content/19851120 Windows/Some Game").is_dir())

    def test_home_windows_folder_is_never_merged_over_games(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "persist/home/max"
            (home / "consume#play#digital#content#19851120 Windows/A").mkdir(parents=True)
            (home / "consume#play#digital#content/19851120 Windows/B").mkdir(parents=True)
            with patch.object(persistence, "BUILD_ROOT", root), self.assertRaises(RuntimeError):
                persistence._migrate_home_windows_folder("max")
            self.assertTrue((home / "consume#play#digital#content#19851120 Windows/A").is_dir())

    def test_bind_setup_quotes_persistent_paths_with_spaces(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            path = "~/consume#play#digital#content#19851120 Windows"

            with (
                patch.object(persistence, "BUILD_ROOT", root),
                patch.object(persistence, "run_cmd") as run_cmd,
            ):
                persistence._mkdir_bind_persistence_dirs([path], "max")

            expanded = "/home/max/consume#play#digital#content#19851120 Windows"
            self.assertEqual(
                run_cmd.call_args.args[0],
                "mount --bind "
                f"'{root}/persist{expanded}' "
                f"'{root}{expanded}'",
            )


if __name__ == "__main__":
    unittest.main()
