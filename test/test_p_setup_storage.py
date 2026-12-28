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
            storage_step.p_setup_storage(volumes, "max")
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


class MountOnceTests(unittest.TestCase):
    """At boot both a removable drive's udev service and the at-boot one ran mount: two mounts stacked."""

    def test_both_mount_it_only_if_it_is_not_mounted_yet(self) -> None:
        volumes = [VolumeStorageConfig(path="/dev/disk/by-id/usb-Maker_Disk_123-0:0-part1", filesystem="ext4",
                                       mount_name="USB_HDD_2000GB")]
        with fake_build() as build:
            build.path("/etc").mkdir(parents=True)
            storage_step.p_setup_storage(volumes, "max")
            once = "/usr/local/bin/x86-64-setup-mount-once /home/max/mnt/USB_HDD_2000GB"
            udev_started = build.read("/etc/systemd/system/mount-usb-usb-Maker_Disk_123-0:0-part1.service")
            at_boot = build.read("/etc/systemd/system/mount-usb-storage-at-boot.service")
            self.assertIn(f"ExecStart={once}\n", udev_started)
            self.assertIn(once, at_boot)
            self.assertNotIn("mount /home", at_boot.replace("x86-64-setup-mount-once /home", ""))
            script = build.read("/usr/local/bin/x86-64-setup-mount-once")
            self.assertIn('mountpoint -q -- "$mount_point" || mount', script)
            self.assertIn("flock 9", script)


class FormerDriveFolderTests(unittest.TestCase):
    """A drive no longer configured (an SD card given away, the main disk's @storage) left its folders."""

    def test_empty_folders_of_unconfigured_drives_go_and_the_rest_stays(self) -> None:
        volumes = [VolumeStorageConfig(path="/dev/disk/by-id/usb-Maker_Disk_123-0:0-part1", filesystem="ext4",
                                       mount_name="USB_HDD_2000GB")]
        with fake_build() as build:
            build.path("/etc").mkdir(parents=True)
            home = build.home()
            for folder in ("mnt/SD_512GB/play/local", "mnt/USB_HDD_2000GB/play",
                           "app/Steam/mnt/nvme0n1/play/steam", "app/Steam/mnt/USB_HDD_2000GB/play/steam",
                           "app/RetroArch/mnt/SD_512GB", "mnt/Old_Disk/play"):
                (home / folder).mkdir(parents=True)
            (home / "mnt/Old_Disk/play/save.dat").write_text("kept")
            (home / "mnt/Linked/play").mkdir(parents=True)
            (home / "mnt/Linked/elsewhere").symlink_to(home / "mnt/Old_Disk")

            storage_step.p_setup_storage(volumes, "max")

            self.assertEqual(sorted(p.name for p in (home / "mnt").iterdir()), ["Linked", "Old_Disk", "USB_HDD_2000GB"])
            self.assertEqual((home / "mnt/Old_Disk/play/save.dat").read_text(), "kept")
            self.assertEqual([p.name for p in (home / "app/Steam/mnt").iterdir()], ["USB_HDD_2000GB"])
            self.assertEqual(list((home / "app/RetroArch/mnt").iterdir()), [])
            self.assertTrue((home / "mnt/USB_HDD_2000GB/play").is_dir())

    def test_the_main_disk_is_no_longer_mounted(self) -> None:
        with fake_build() as build:
            build.path("/etc").mkdir(parents=True)
            storage_step.p_setup_storage([], "max")
            self.assertFalse(build.path("/etc/fstab").exists())
