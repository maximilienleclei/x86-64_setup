import importlib
import unittest

from config.config import VolumeStorageConfig
from util.testing import fake_build

storage_step = importlib.import_module("build.p_setup_storage")


class UsbAutomountTests(unittest.TestCase):
    def _rules(self, *paths: str) -> str:
        volumes = [
            VolumeStorageConfig(path=path, filesystem="ext4", mount_name=f"VOLUME_{index}")
            for index, path in enumerate(paths)
        ]
        with fake_build() as build:
            build.path("/etc").mkdir(parents=True)
            storage_step.p_setup_storage(volumes, "nvme0n1", "max")
            return build.read("/etc/udev/rules.d/99-usb-automount.rules")

    def test_a_usb_partition_matches_its_disk_and_its_number(self) -> None:
        rules = self._rules("/dev/disk/by-id/usb-Maker_Disk_123-0:0-part4")

        self.assertIn(
            'ENV{ID_SERIAL}=="Maker_Disk_123-0:0", ENV{ID_PART_ENTRY_NUMBER}=="4", '
            'ENV{DEVTYPE}=="partition"',
            rules,
        )
        self.assertIn('SYSTEMD_WANTS}="mount-usb-usb-Maker_Disk_123-0:0-part4.service"', rules)

    def test_a_whole_usb_disk_matches_its_serial_alone(self) -> None:
        rules = self._rules("/dev/disk/by-id/usb-Maker_Disk_123-0:0")

        self.assertIn('ENV{ID_SERIAL}=="Maker_Disk_123-0:0", ENV{DEVTYPE}', rules)
        self.assertNotIn("ID_PART_ENTRY_NUMBER", rules)


if __name__ == "__main__":
    unittest.main()
