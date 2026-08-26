import tomllib
import unittest
from pathlib import Path


class EmulatorConfigTests(unittest.TestCase):
    def test_broken_lrps2_package_is_excluded(self) -> None:
        config_path = Path(__file__).parents[1] / "config/emulator.toml"
        with config_path.open("rb") as stream:
            emulator_config = tomllib.load(stream)

        self.assertNotIn("libretro-lrps2-git", emulator_config["retroarch"])


if __name__ == "__main__":
    unittest.main()
