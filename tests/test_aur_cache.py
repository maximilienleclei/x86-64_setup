import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from util.shell import CommandError

from step import hb_aur_cache as module


class AurCacheTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.cache = Path(temporary.name)
        self.archive = self.cache / "apollo-0.4.8-3-x86_64.pkg.tar.zst"
        self.archive.write_bytes(b"archive")
        self.info = {"Name": "apollo", "PackageBase": "apollo", "Version": "0.4.8-3", "LastModified": 1}
        self.remote = self.enterContext(patch.object(module, "_json", return_value={"results": [self.info]}))
        self.enterContext(patch.object(module, "build_path", return_value=self.cache))
        self.commands = []
        self.fail_install = False
        self.repository = ""

        def command(text, **kwargs):
            self.commands.append(text)
            if text == "pacman -Slq":
                output = self.repository
            elif text.startswith("pacman -Q"):
                output = "apollo 0.4.8-3\n"
            else:
                output = ""
            return SimpleNamespace(output=output, returncode=int(self.fail_install and text.startswith("pacman -U")))

        self.enterContext(patch.object(module, "chroot", side_effect=command))
        self.install = Mock()

    def seed(self):
        module.install_with_cache(["apollo"], "max", self.install)
        self.install.reset_mock()
        self.commands.clear()

    def test_first_run_records_then_hit_skips_paru(self):
        self.seed()
        module.install_with_cache(["apollo"], "max", self.install)
        self.install.assert_not_called()
        self.assertTrue(any(c.startswith("pacman -U") for c in self.commands))

    def test_recipe_change_and_corruption_miss(self):
        self.seed()
        self.info["LastModified"] = 2
        module.install_with_cache(["apollo"], "max", self.install)
        self.install.assert_called_once_with(["apollo"], "max")
        self.install.reset_mock()
        self.archive.write_bytes(b"corrupt")
        module.install_with_cache(["apollo"], "max", self.install)
        self.install.assert_called_once()

    def test_repository_package_does_not_use_aur_cache(self):
        self.repository = "apollo\n"
        module.install_with_cache(["apollo"], "max", self.install)
        self.remote.assert_not_called()
        self.install.assert_called_once_with(["apollo"], "max")

    def test_api_failure_uses_normal_install(self):
        self.remote.side_effect = OSError("offline")
        module.install_with_cache(["apollo"], "max", self.install)
        self.install.assert_called_once()

    def test_missing_runtime_dependency_falls_back_to_paru(self):
        self.seed()
        self.fail_install = True
        module.install_with_cache(["apollo"], "max", self.install)
        self.install.assert_called_once_with(["apollo"], "max")

    def test_failed_build_does_not_create_manifest(self):
        self.install.side_effect = CommandError("paru", 1)
        with self.assertRaises(CommandError):
            module.install_with_cache(["apollo"], "max", self.install)
        self.assertFalse((self.cache / "arch-setup-apollo.json").exists())

    def test_manifest_write_failure_does_not_fail_install(self):
        with patch.object(Path, "write_text", side_effect=OSError("disk full")):
            module.install_with_cache(["apollo"], "max", self.install)
        self.install.assert_called_once_with(["apollo"], "max")

    def test_other_packages_installed_before_cached_packages(self):
        self.seed()
        module.install_with_cache(["retroarch", "apollo"], "max", self.install)
        self.install.assert_called_once_with(["retroarch"], "max")

    def test_dynamic_release_fingerprint_ignores_download_count(self):
        release = {"id": 1, "tag_name": "v1", "published_at": "today", "assets": [{"id": 2, "updated_at": "today", "download_count": 1}]}
        self.remote.return_value = release
        info = dict(self.info, Name="rpcs3-bin")
        first = module._fingerprint(info)
        release["assets"][0]["download_count"] = 9
        self.assertEqual(first, module._fingerprint(info))
        release["assets"][0]["updated_at"] = "tomorrow"
        self.assertNotEqual(first, module._fingerprint(info))

    def test_cubeb_and_binary_packages_are_candidates(self):
        for name in ("cubeb", "cemu-bin", "proton-ge-custom-bin"):
            with self.subTest(name=name):
                self.remote.reset_mock()
                module.install_with_cache([name], "max", self.install)
                self.remote.assert_called_once()


if __name__ == "__main__":
    unittest.main()
