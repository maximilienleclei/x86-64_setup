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
        self.assertIn(
            "~/consume#play#digital#content#19851120 Windows",
            load_config("desktop").persisting_dirs,
        )
        self.assertNotIn("~/ludusavi-backup", load_config("desktop").persisting_dirs)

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

    def test_migrates_legacy_dropbox_state_into_app_home(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            legacy_home = root / "persist/home/max"
            for state_dir in (".dropbox", ".dropbox-dist"):
                state_path = legacy_home / state_dir
                state_path.mkdir(parents=True)
                (state_path / "marker").write_text(state_dir)

            with patch.object(persistence, "BUILD_ROOT", root):
                persistence._migrate_legacy_dropbox_state(["~/app"], "max")

            for state_dir in (".dropbox", ".dropbox-dist"):
                self.assertFalse((legacy_home / state_dir).exists())
                migrated_path = legacy_home / "app/Dropbox" / state_dir
                self.assertEqual((migrated_path / "marker").read_text(), state_dir)

    def test_refuses_to_merge_existing_dropbox_state(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            legacy_path = root / "persist/home/max/.dropbox"
            target_path = root / "persist/home/max/app/Dropbox/.dropbox"
            legacy_path.mkdir(parents=True)
            target_path.mkdir(parents=True)

            with patch.object(persistence, "BUILD_ROOT", root):
                with self.assertRaisesRegex(RuntimeError, "both"):
                    persistence._migrate_legacy_dropbox_state(["~/app"], "max")

            self.assertTrue(legacy_path.is_dir())
            self.assertTrue(target_path.is_dir())

    def test_migrates_legacy_ludusavi_backups_into_dropbox(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            legacy_path = root / "persist/home/max/ludusavi-backup"
            legacy_path.mkdir(parents=True)
            (legacy_path / "game-backup").write_text("marker")

            with patch.object(persistence, "BUILD_ROOT", root):
                persistence._migrate_legacy_ludusavi_backups("max")

            target_path = root / (
                "persist/home/max/cloud/Dropbox/consume/play/digital/self/Ludusavi"
            )
            self.assertFalse(legacy_path.exists())
            self.assertEqual((target_path / "game-backup").read_text(), "marker")

    def test_removes_empty_legacy_ludusavi_backup_when_target_exists(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            legacy_path = root / "persist/home/max/ludusavi-backup"
            target_path = root / (
                "persist/home/max/cloud/Dropbox/consume/play/digital/self/Ludusavi"
            )
            legacy_path.mkdir(parents=True)
            target_path.mkdir(parents=True)
            (target_path / "existing").write_text("keep")

            with patch.object(persistence, "BUILD_ROOT", root):
                persistence._migrate_legacy_ludusavi_backups("max")

            self.assertFalse(legacy_path.exists())
            self.assertEqual((target_path / "existing").read_text(), "keep")


if __name__ == "__main__":
    unittest.main()
