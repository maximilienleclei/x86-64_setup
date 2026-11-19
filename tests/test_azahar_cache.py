import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from util.shell import CommandError

from step import ha_azahar_cache as cache_module


class AzaharCacheTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.cache = Path(temporary.name)
        self.names = {
            package: f"{package}-1.0-1-x86_64.pkg.tar.zst"
            for package in cache_module.AZAHAR_PACKAGES
        }
        for name in self.names.values():
            (self.cache / name).write_bytes(b"test archive")
        self.now = 100 * 86400
        self.paru = Mock()
        self.chroot = self.enterContext(patch.object(
            cache_module, "chroot", return_value=SimpleNamespace(
                output="azahar-git 1.0-1\nlibretro-azahar-git 1.0-1\n"
            )
        ))
        self.enterContext(patch.object(cache_module, "build_path", return_value=self.cache))
        self.enterContext(patch.object(cache_module.time, "time", return_value=self.now))

    def state(self, age):
        self.manifest = self.cache / "x86-64-setup-monthly.json"
        self.manifest.write_text(json.dumps({
            "checked_at": self.now - age, "packages": self.names,
        }))

    def test_fresh_cache_installs_both_without_fetching_or_resetting_timer(self):
        self.state(29 * 86400)
        original = self.manifest.read_text()
        cache_module.install_azahar("max", self.paru)
        self.paru.assert_called_once_with(["cubeb"], "max")
        command = self.chroot.call_args.args[0]
        self.assertTrue(command.startswith("pacman -U --noconfirm "))
        for name in self.names.values():
            self.assertIn(name, command)
        self.assertEqual(self.manifest.read_text(), original)

    def test_expired_cache_refreshes_and_records_success(self):
        self.state(30 * 86400)
        cache_module.install_azahar("max", self.paru)
        self.paru.assert_called_once_with(list(cache_module.AZAHAR_PACKAGES), "max")
        self.assertEqual(json.loads(self.manifest.read_text())["checked_at"], self.now)

    def test_failed_refresh_does_not_advance_timer(self):
        self.state(31 * 86400)
        original = self.manifest.read_text()
        self.paru.side_effect = CommandError("paru", 1)
        with self.assertRaises(CommandError):
            cache_module.install_azahar("max", self.paru)
        self.assertEqual(self.manifest.read_text(), original)

    def test_missing_archive_forces_refresh(self):
        self.state(86400)
        (self.cache / self.names["azahar-git"]).unlink()
        cache_module.install_azahar("max", self.paru)
        self.paru.assert_called_once()

    def test_no_state_bootstraps_from_successful_refresh(self):
        cache_module.install_azahar("max", self.paru)
        state = json.loads((self.cache / "x86-64-setup-monthly.json").read_text())
        self.assertEqual(state["packages"], self.names)

    def test_corrupt_state_and_future_timestamp_require_refresh(self):
        self.state(-86400)
        self.assertIsNone(cache_module._cached_paths(self.cache, self.now))
        self.manifest.write_text("invalid json")
        self.assertIsNone(cache_module._cached_paths(self.cache, self.now))

    def test_cache_install_failure_is_not_hidden(self):
        self.state(86400)
        self.chroot.side_effect = CommandError("paru", 1)
        with self.assertRaises(CommandError):
            cache_module.install_azahar("max", self.paru)
        self.paru.assert_called_once_with(["cubeb"], "max")


if __name__ == "__main__":
    unittest.main()
