import tomllib
import unittest
from pathlib import Path

from config.loader import load_config


class EmulatorConfigTests(unittest.TestCase):
    def test_retroarch_assets_and_slang_shaders_install_on_every_host(self) -> None:
        expected = {"retroarch-assets-ozone", "libretro-shaders-slang"}

        for hostname in ("desktop", "macbook", "deck", "legion"):
            with self.subTest(hostname=hostname):
                packages = set(load_config(hostname).packages.extra)
                self.assertTrue(expected <= packages)

    def test_broken_lrps2_package_is_excluded(self) -> None:
        config_path = Path(__file__).parents[1] / "config/emulator.toml"
        with config_path.open("rb") as stream:
            emulator_config = tomllib.load(stream)

        self.assertNotIn("libretro-lrps2-git", emulator_config["retroarch"])

    def test_full_azahar_hosts_install_rust_before_azahar(self) -> None:
        for hostname in ("desktop", "legion"):
            with self.subTest(hostname=hostname):
                packages = load_config(hostname).packages.extra
                self.assertLess(
                    packages.index("rust"),
                    packages.index("libretro-azahar-git"),
                )

        for hostname in ("macbook", "deck"):
            with self.subTest(hostname=hostname):
                self.assertNotIn("rust", load_config(hostname).packages.extra)


if __name__ == "__main__":
    unittest.main()
