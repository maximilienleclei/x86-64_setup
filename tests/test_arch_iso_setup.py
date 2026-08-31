import unittest
from pathlib import Path


class ArchIsoSetupTests(unittest.TestCase):
    def test_live_scripts_are_kept_with_iso_setup(self) -> None:
        project_root = Path(__file__).parents[1]

        self.assertTrue((project_root / "arch_iso_setup/live_install.sh").is_file())
        self.assertTrue((project_root / "arch_iso_setup/live_codex.sh").is_file())
        self.assertFalse((project_root / "live_install.sh").exists())
        self.assertFalse((project_root / "live_codex.sh").exists())

        install_script = (project_root / "install").read_text()
        self.assertIn('"$1/arch_iso_setup/live_install.sh"', install_script)
        self.assertIn(
            '"$payload/arch_iso_setup/live_install.sh" "$payload"',
            install_script,
        )

    def test_profile_includes_deck_realtek_wifi_firmware(self) -> None:
        package_path = Path(__file__).parents[1] / "arch_iso_setup/profile/packages.x86_64"
        packages = {
            line.split("#", 1)[0].strip()
            for line in package_path.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }

        self.assertIn("linux-firmware-realtek", packages)

    def test_flash_workflow_adds_and_populates_writable_data_partition(self) -> None:
        flash_script = (Path(__file__).parents[1] / "arch_iso_setup/flash_iso.sh").read_text()
        readme = (Path(__file__).parents[1] / "arch_iso_setup/README.md").read_text()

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

    def test_new_iso_keeps_repository_payload_out_of_boot_image(self) -> None:
        build_script = (Path(__file__).parents[1] / "arch_iso_setup/build_iso.sh").read_text()
        install_script = (Path(__file__).parents[1] / "install").read_text()

        self.assertNotIn('"$repo_root/" "$payload/"', build_script)
        self.assertNotIn('-map "$payload" /arch_setup', build_script)
        self.assertIn('cp "$base_iso" "$final_iso"', build_script)
        self.assertIn("findfs LABEL=ARCH_SETUP_DATA", install_script)
        self.assertIn('writable_data_mount="/run/arch-setup-data"', install_script)
        self.assertIn(
            'findmnt -rn --mountpoint "$writable_data_mount"',
            install_script,
        )


if __name__ == "__main__":
    unittest.main()
