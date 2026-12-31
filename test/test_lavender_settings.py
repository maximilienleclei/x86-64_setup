import importlib
import importlib.util
import sqlite3
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from util.testing import fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SETTINGS = PROJECT_ROOT / "config/app/Lavender/settings"
wrapper_step = importlib.import_module("build.na_setup_app_wrappers")

_spec = importlib.util.spec_from_file_location("lavender_apply_settings", SETTINGS / "apply_settings.py")
apply_settings = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(apply_settings)


class LavenderSettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / "db.sqlite3"
        patch = mock.patch.object(apply_settings, "DATABASE", self.path)
        patch.start()
        self.addCleanup(patch.stop)
        self.wanted = tomllib.loads((SETTINGS / "settings.toml").read_text())

    def make(self, columns):
        db = sqlite3.connect(self.path)
        db.execute(f"CREATE TABLE config_data (id INTEGER PRIMARY KEY, {', '.join(c + ' BOOLEAN' for c in columns)})")
        db.execute(f"INSERT INTO config_data VALUES (1, {', '.join('0' for _ in columns)})")
        db.commit()
        db.close()

    def row(self):
        db = sqlite3.connect(self.path)
        cursor = db.execute("SELECT * FROM config_data")
        row = dict(zip([c[0] for c in cursor.description], cursor.fetchone()))
        db.close()
        return row

    def test_the_repository_values_are_set_and_the_app_s_own_kept(self):
        self.make([*self.wanted, "show_line_count"])
        apply_settings.main()
        row = self.row()
        self.assertEqual({k: row[k] for k in self.wanted}, {k: int(v) for k, v in self.wanted.items()})
        self.assertEqual(row["show_line_count"], 0)
        self.assertEqual(apply_settings.apply(self.path, self.wanted), [])  # Already right: nothing changed

    def test_a_column_the_app_lacks_is_skipped_and_no_database_is_left_alone(self):
        apply_settings.main()
        self.assertFalse(self.path.exists())
        self.make(["export_lrc"])
        apply_settings.main()
        self.assertEqual(self.row(), {"id": 1, "export_lrc": int(self.wanted["export_lrc"])})

    def test_the_settings_are_installed_and_the_launcher_applies_them(self):
        with fake_build() as build:
            wrapper_step.install_app_wrappers()
            for name in ("apply_settings.py", "settings.toml"):
                installed = build.path(f"/usr/local/lib/x86-64-setup/lavender/{name}")
                self.assertEqual(installed.read_text(), (SETTINGS / name).read_text())
            self.assertTrue(build.path("/usr/local/lib/x86-64-setup/lavender/apply_settings.py").stat().st_mode & 0o111)
        launcher = (PROJECT_ROOT / "config/app/Lavender/Lavender.sh").read_text()
        self.assertLess(launcher.index("/usr/local/lib/x86-64-setup/lavender/apply_settings.py"),
                        launcher.index("exec bwrap"))


if __name__ == "__main__":
    unittest.main()
