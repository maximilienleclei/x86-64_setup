import importlib
import importlib.util
import json
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from util.testing import fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SETTINGS = PROJECT_ROOT / "config/app/Waves/settings"
wrapper_step = importlib.import_module("build.na_setup_app_wrappers")

_spec = importlib.util.spec_from_file_location("waves_apply_settings", SETTINGS / "apply_settings.py")
apply_settings = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(apply_settings)


class WavesSettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / ".config/Waves/settings.json"
        self.app_path = Path(temporary.name) / ".config/Waves/waves.json"
        for name, path in (("SETTINGS_JSON", self.path), ("APP_JSON", self.app_path)):
            patch = mock.patch.object(apply_settings, name, path)
            patch.start()
            self.addCleanup(patch.stop)
        self.wanted = tomllib.loads((SETTINGS / "settings.toml").read_text())
        self.app = self.wanted.pop("app")

    def test_the_repository_values_are_set_and_the_app_s_own_kept(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text(json.dumps({"lyrics_file": False, "quality_audio": "HI_RES_LOSSLESS",
                                         "format_album": "{artist_name}/{album_title}"}))
        apply_settings.main()
        data = json.loads(self.path.read_text())
        self.assertEqual({k: data[k] for k in self.wanted}, self.wanted)
        self.assertEqual((data["quality_audio"], data["format_album"]), ("HI_RES_LOSSLESS", "{artist_name}/{album_title}"))
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_before_the_first_start_a_file_with_them_alone_is_made(self):
        apply_settings.main()
        self.assertEqual(json.loads(self.path.read_text()), self.wanted)
        self.assertEqual(json.loads(self.app_path.read_text()), self.app)

    def test_the_window_s_settings_go_to_waves_json_not_settings_json(self):
        self.app_path.parent.mkdir(parents=True)
        self.app_path.write_text(json.dumps({"close_action": "ask", "logo_eq": "water"}))
        apply_settings.main()
        app = json.loads(self.app_path.read_text())
        self.assertEqual((app["close_action"], app["logo_eq"]), ("exit", "water"))
        self.assertNotIn("close_action", json.loads(self.path.read_text()))

    def test_a_file_already_right_is_not_rewritten_and_a_broken_one_is_left_alone(self):
        apply_settings.main()
        mtime = self.path.stat().st_mtime_ns
        apply_settings.main()
        self.assertEqual(self.path.stat().st_mtime_ns, mtime)
        self.path.write_text("{not json")
        apply_settings.main()
        self.assertEqual(self.path.read_text(), "{not json")

    def test_the_settings_are_installed_and_the_launcher_applies_them(self):
        with fake_build() as build:
            wrapper_step.install_app_wrappers()
            for name in ("apply_settings.py", "settings.toml"):
                installed = build.path(f"/usr/local/lib/x86-64-setup/waves/{name}")
                self.assertEqual(installed.read_text(), (SETTINGS / name).read_text())
            self.assertTrue(build.path("/usr/local/lib/x86-64-setup/waves/apply_settings.py").stat().st_mode & 0o111)
        launcher = (PROJECT_ROOT / "config/app/Waves/Waves.sh").read_text()
        self.assertLess(launcher.index("/usr/local/lib/x86-64-setup/waves/apply_settings.py"),
                        launcher.index("\nbwrap \\\n"))


if __name__ == "__main__":
    unittest.main()
