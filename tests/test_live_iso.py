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


if __name__ == "__main__":
    unittest.main()
