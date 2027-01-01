import importlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from util.testing import fake_build

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SETTINGS = PROJECT_ROOT / "config/app/Jellyfin Desktop/settings"
wrapper_step = importlib.import_module("build.na_setup_app_wrappers")

_spec = importlib.util.spec_from_file_location("apply_settings", SETTINGS / "apply_settings.py")
apply_settings = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(apply_settings)


class JellyfinDesktopSettingsTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.profiles = Path(temporary.name) / "profiles"
        self.conf = self.profiles / "abc/jellyfin-desktop.conf"
        self.conf.parent.mkdir(parents=True)
        patch = mock.patch.object(apply_settings, "PROFILES", self.profiles)
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_repository_values_are_set_and_the_app_s_own_kept(self):
        self.conf.write_text(json.dumps({"sections": {"main": {"layout": "desktop", "fullscreen": True},
                                                      "cec": {"enable": True}}, "version": 7}))
        apply_settings.main([])
        data = json.loads(self.conf.read_text())
        self.assertEqual(data["sections"]["main"], {"layout": "desktop-legacy", "fullscreen": True,
                                                   "userWebClient": "http://127.0.0.1:8097"})
        self.assertTrue(data["sections"]["audio"]["passthrough.eac3"])
        self.assertEqual(data["sections"]["cec"], {"enable": True})
        self.assertEqual(data["version"], 7)

    def test_a_conf_already_right_is_not_rewritten(self):
        self.conf.write_text("{}")
        apply_settings.main([])
        written = self.conf.read_text()
        self.conf.touch()
        mtime = self.conf.stat().st_mtime_ns
        apply_settings.main([])
        self.assertEqual(self.conf.read_text(), written)
        self.assertEqual(self.conf.stat().st_mtime_ns, mtime)

    def test_a_broken_conf_is_left_alone_and_no_profile_yet_is_fine(self):
        self.conf.write_text("{not json")
        apply_settings.main([])
        self.assertEqual(self.conf.read_text(), "{not json")
        self.conf.unlink()
        apply_settings.main([])

    def test_the_settings_are_installed_and_the_launcher_applies_them(self):
        with fake_build() as build:
            wrapper_step.install_app_wrappers()
            for name in ("apply_settings.py", "settings.toml"):
                installed = build.path(f"/usr/local/lib/x86-64-setup/jellyfin-desktop/{name}")
                self.assertEqual(installed.read_text(), (SETTINGS / name).read_text())
            self.assertTrue(build.path("/usr/local/lib/x86-64-setup/jellyfin-desktop/apply_settings.py").stat().st_mode & 0o111)
        launcher = (PROJECT_ROOT / "config/app/Jellyfin Desktop/Jellyfin Desktop.sh").read_text()
        self.assertLess(launcher.index("/usr/local/lib/x86-64-setup/jellyfin-desktop/apply_settings.py"),
                        launcher.index("\nbwrap \\\n"))
        self.assertNotIn("exec bwrap", launcher)

    def test_the_web_client_s_address_can_be_given_instead(self):
        self.conf.write_text("{}")
        apply_settings.main(["--web-client", "http://jellyfin.example:8096"])
        self.assertEqual(json.loads(self.conf.read_text())["sections"]["main"]["userWebClient"],
                         "http://jellyfin.example:8096")
        apply_settings.main([])
        self.assertEqual(json.loads(self.conf.read_text())["sections"]["main"]["userWebClient"],
                         "http://127.0.0.1:8097")


if __name__ == "__main__":
    unittest.main()
