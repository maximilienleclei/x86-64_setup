"""config/loader.py: clear errors for bad TOML and ``packages.exclude``."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import config.loader as loader
from config.hosts import HOSTS

BASE = """
username = "max"
default_session = "plasma"
persisting_dirs = ["/a"]
[packages]
core = ["base", "linux-cachyos"]
extra = ["git", "kate"]
"""

HOST = """
main_disk = "/dev/disk/by-id/nvme-TEST"
gpu_env_vars = ""
"""


class LoaderTests(unittest.TestCase):
    def load(self, host_extra: str = "", base: str = BASE):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "host/test").mkdir(parents=True)
            (root / "base.toml").write_text(base)
            (root / "host/test/test.toml").write_text(HOST + host_extra)
            (root / "emulator.toml").write_text(
                'retroarch = ["retroarch"]\npackages = ["cemu-bin"]\n'
            )
            with patch.object(loader, "CONFIG_DIR", root):
                return loader.load_config("test")

    def test_every_real_host_loads(self) -> None:
        for host in HOSTS:
            with self.subTest(host=host):
                loader.load_config(host)

    def test_host_lists_are_appended_to_base_lists(self) -> None:
        config = self.load('[packages]\nextra = ["emacs"]\n')
        self.assertEqual(config.packages.extra, ["git", "kate", "emacs", "retroarch"])

    def test_retroarch_level_picks_the_first_cores(self) -> None:
        emulators = 'retroarch = ["retroarch"]\ncores = ["a", "b", "c"]\npackages = []\n'
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "host/test").mkdir(parents=True)
            (root / "base.toml").write_text(BASE)
            (root / "host/test/test.toml").write_text("retroarch_level = 2\n" + HOST)
            (root / "emulator.toml").write_text(emulators)
            with patch.object(loader, "CONFIG_DIR", root):
                config = loader.load_config("test")
        self.assertEqual(config.retroarch_cores, ["a", "b"])
        self.assertNotIn("a", config.packages.extra)

    def test_misspelled_key_is_reported_with_a_suggestion(self) -> None:
        with self.assertRaises(loader.ConfigError) as raised:
            self.load('default_sesion = "x"\n')
        message = str(raised.exception)
        self.assertIn('unknown key "default_sesion"', message)
        self.assertIn('Did you mean "default_session"?', message)
        self.assertIn("config/host/test/test.toml", message)

    def test_missing_required_key_is_named(self) -> None:
        with self.assertRaisesRegex(loader.ConfigError, "missing.*username"):
            self.load(base=BASE.replace('username = "max"\n', ""))

    def test_unknown_packages_key_is_rejected(self) -> None:
        with self.assertRaisesRegex(loader.ConfigError, r'\[packages\]: unknown key "extras"'):
            self.load('[packages]\nextras = ["emacs"]\n')

    def test_unknown_volume_storage_key_is_rejected(self) -> None:
        with self.assertRaisesRegex(loader.ConfigError, 'entry 1: unknown key "filesytem"'):
            self.load('[[volume_storage]]\npath = "/dev/x"\nfilesytem = "btrfs"\n')

    def test_volume_storage_notes_are_allowed(self) -> None:
        config = self.load(
            '[[volume_storage]]\npath = "/dev/x"\nfilesystem = "btrfs"\npurpose = "games"\n'
        )
        self.assertEqual(config.volume_storage[0].filesystem, "btrfs")

    def test_exclude_removes_base_and_emulator_packages(self) -> None:
        config = self.load('[packages]\nexclude = ["kate", "retroarch"]\n')
        self.assertEqual(config.packages.extra, ["git"])
        self.assertEqual(config.packages.core, ["base", "linux-cachyos"])

    def test_exclude_of_a_package_that_is_not_listed_is_an_error(self) -> None:
        with self.assertRaisesRegex(loader.ConfigError, "exclude.*: kat"):
            self.load('[packages]\nexclude = ["kat"]\n')


if __name__ == "__main__":
    unittest.main()


class HostPackageTests(unittest.TestCase):
    def test_nextcloud_is_on_every_host_but_the_deck(self) -> None:
        for host in HOSTS:
            with self.subTest(host=host):
                extra = loader.load_config(host).packages.extra
                self.assertEqual("nextcloud-client" in extra, host != "deck")
