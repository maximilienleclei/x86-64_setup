import tomllib
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import config.util as config_util
from config.config import VolumeStorageConfig


class LegionTests(unittest.TestCase):
    def test_detects_legion_by_dmi_product_version(self) -> None:
        def fake_run_cmd(command: str, **_: object) -> SimpleNamespace:
            return SimpleNamespace(returncode=int(
                "16AFR10H" not in command or "product_version" not in command
            ))

        with patch.object(config_util, "run_cmd", side_effect=fake_run_cmd):
            self.assertEqual(config_util.detect_hostname(), "legion")

    def test_detects_macbook_by_dmi_product_name(self) -> None:
        def fake_run_cmd(command: str, **_: object) -> SimpleNamespace:
            return SimpleNamespace(returncode=int("MacBookPro14,1" not in command))

        with patch.object(config_util, "run_cmd", side_effect=fake_run_cmd):
            self.assertEqual(config_util.detect_hostname(), "macbook")

    def test_refuses_unknown_hardware(self) -> None:
        with patch.object(config_util, "run_cmd", return_value=SimpleNamespace(returncode=1)):
            with self.assertRaisesRegex(RuntimeError, "Unknown machine"):
                config_util.detect_hostname()

    def test_profile_has_kernel_and_graphics_stack(self) -> None:
        config_path = Path(__file__).parents[1] / "config/host/legion/legion.toml"
        with config_path.open("rb") as stream:
            profile = tomllib.load(stream)

        self.assertEqual(profile["main_disk"], "/dev/nvme0n1")
        self.assertNotIn("storage_letter", profile)
        self.assertIn("linux-cachyos-nvidia-open", profile["packages"]["core"])
        self.assertIn("linux-cachyos-headers", profile["packages"]["core"])
        self.assertIn("linux-firmware", profile["packages"]["core"])
        self.assertIn("mediatek-mt7927-dkms", profile["packages"]["extra"])
        self.assertIn("lib32-nvidia-utils", profile["packages"]["extra"])
        self.assertIn("nvidia-prime", profile["packages"]["extra"])
        self.assertIn("vulkan-radeon", profile["packages"]["extra"])

    def test_storage_mount_name_falls_back_to_raw_device_id(self) -> None:
        storage = VolumeStorageConfig(
            path="/dev/disk/by-id/nvme-KINGSTON_SNV3S1000G_ABC-part1",
            filesystem="btrfs",
        )

        self.assertEqual(storage.raw_name, "nvme-KINGSTON_SNV3S1000G_ABC-part1")
        self.assertEqual(
            storage.mount_point,
            "~/mnt/nvme-KINGSTON_SNV3S1000G_ABC-part1",
        )

    def test_storage_mount_name_can_be_configured(self) -> None:
        storage = VolumeStorageConfig(
            path="/dev/disk/by-id/ata-KINGSTON_SA400S37480G_SERIAL-part1",
            filesystem="btrfs",
            mount_name="SATA_SSD_480GB",
        )

        self.assertEqual(storage.directory_name, "SATA_SSD_480GB")
        self.assertEqual(storage.mount_point, "~/mnt/SATA_SSD_480GB")

    def test_removable_storage_can_use_a_filesystem_uuid(self) -> None:
        storage = VolumeStorageConfig(
            path="UUID=00000000-0000-4000-8000-000000000000",
            filesystem="ext4",
            mount_name="USB_SSD_512GB",
            removable=True,
        )

        self.assertEqual(storage.directory_name, "USB_SSD_512GB")
        self.assertEqual(storage.mount_point, "~/mnt/USB_SSD_512GB")


if __name__ == "__main__":
    unittest.main()
