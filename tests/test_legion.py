import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import config.util as config_util


class LegionTests(unittest.TestCase):
    def test_detects_legion_by_dmi_product_name(self) -> None:
        def fake_run_cmd(command: str, **_: object) -> SimpleNamespace:
            return SimpleNamespace(returncode=int("16AFR10H" not in command))

        with patch.object(config_util, "run_cmd", side_effect=fake_run_cmd):
            self.assertEqual(config_util.detect_hostname(), "legion")

    def test_profile_has_kernel_and_graphics_stack(self) -> None:
        config_path = Path(__file__).parents[1] / "config/host/legion.toml"
        with config_path.open("rb") as stream:
            profile = tomllib.load(stream)

        self.assertEqual(profile["main_disk"], "/dev/nvme0n1")
        self.assertEqual(profile["storage_letter"], "l")
        self.assertIn("linux-cachyos-nvidia-open", profile["packages"]["core"])
        self.assertIn("linux-firmware", profile["packages"]["core"])
        self.assertIn("lib32-nvidia-utils", profile["packages"]["extra"])
        self.assertIn("nvidia-prime", profile["packages"]["extra"])
        self.assertIn("vulkan-radeon", profile["packages"]["extra"])


if __name__ == "__main__":
    unittest.main()
