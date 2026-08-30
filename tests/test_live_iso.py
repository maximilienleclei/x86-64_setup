import unittest
from pathlib import Path


class LiveIsoTests(unittest.TestCase):
    def test_profile_includes_deck_realtek_wifi_firmware(self) -> None:
        package_path = Path(__file__).parents[1] / "live_iso/profile/packages.x86_64"
        packages = {
            line.split("#", 1)[0].strip()
            for line in package_path.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }

        self.assertIn("linux-firmware-realtek", packages)

    def test_flash_workflow_adds_and_populates_writable_data_partition(self) -> None:
        flash_script = (Path(__file__).parents[1] / "live_iso/flash_iso.sh").read_text()
        readme = (Path(__file__).parents[1] / "live_iso/README.md").read_text()

        for expected in (
            "sfdisk --append",
            "partprobe",
            "mkfs.ext4 -F -L ARCH_SETUP_DATA",
            "rsync -a --delete",
            "chown -R",
        ):
            self.assertIn(expected, flash_script)

        self.assertIn("ARCH_SETUP_DATA", readme)
        self.assertIn("writable copy", readme)


if __name__ == "__main__":
    unittest.main()
