import unittest
from pathlib import Path


class ArchIsoSetupTests(unittest.TestCase):
    def test_live_scripts_are_kept_with_iso_setup(self) -> None:
        project_root = Path(__file__).parents[1]

        self.assertTrue((project_root / "build/install/live_install.sh").is_file())
        self.assertTrue((project_root / "build/install/live_codex.sh").is_file())
        self.assertFalse((project_root / "live_install.sh").exists())
        self.assertFalse((project_root / "live_codex.sh").exists())

        install_script = (project_root / "build/install/install").read_text()
        self.assertIn('"$1/build/install/live_install.sh"', install_script)
        self.assertIn(
            '"$payload/build/install/live_install.sh" "$payload"',
            install_script,
        )

    def test_profile_includes_deck_realtek_wifi_firmware(self) -> None:
        package_path = Path(__file__).parents[1] / "build/install/profile/packages.x86_64"
        packages = {
            line.split("#", 1)[0].strip()
            for line in package_path.read_text().splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }

        self.assertIn("linux-firmware-realtek", packages)

    def test_flash_workflow_adds_and_populates_writable_data_partition(self) -> None:
        flash_script = (Path(__file__).parents[1] / "build/install/flash_iso.sh").read_text()
        readme = (Path(__file__).parents[1] / "build/install/README.md").read_text()

        for expected in (
            "sfdisk --append",
            "partprobe",
            "mkfs.ext4 -F -L X86_64_SETUP",
            "git -c safe.directory='*' clone",
            'checkout --quiet -B main "$commit"',
            "chown -R",
        ):
            self.assertIn(expected, flash_script)

        self.assertIn("X86_64_SETUP", readme)
        self.assertIn("writable copy", readme)

    def test_the_previous_usb_can_be_flashed_again(self) -> None:
        iso_setup = Path(__file__).parents[1] / "build/install"
        flash_script = (iso_setup / "flash_iso.sh").read_text()
        build_script = (iso_setup / "build_iso.sh").read_text()
        # No slow image of the old USB: the previous ISO and its commit give it back
        self.assertNotIn('dd if="$usb_device"', flash_script)
        self.assertIn("--commit)", flash_script)
        self.assertIn('>> "$iso_path.flashed"', flash_script)
        self.assertIn("tail -n +3", build_script)  # The two newest ISOs stay
        self.assertIn("%y%m%d-%H%M", build_script)

    def test_isos_never_go_beside_the_synced_checkout(self) -> None:
        iso_setup = Path(__file__).parents[1] / "build/install"
        for name in ("build_iso.sh", "build_iso_container.sh", "flash_iso.sh"):
            script = (iso_setup / name).read_text()
            self.assertIn('output_dir="$(iso_output_dir)"', script, name)
            self.assertNotIn("$repo_root/../", script, name)
        self.assertIn("/home/max/Downloads/x86-64_setup_iso_output", (iso_setup / "output_dir.sh").read_text())

    def test_secrets_stay_off_the_usb(self) -> None:
        flash_script = (Path(__file__).parents[1] / "build/install/flash_iso.sh").read_text()
        code = "\n".join(
            line for line in flash_script.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertNotIn("secrets", code)
        self.assertNotIn("rsync", code)

    def test_kernel_messages_stay_off_the_installer_console(self) -> None:
        sysctl = Path(__file__).parents[1] / "build/install/profile/airootfs/etc/sysctl.d"
        settings = "".join(path.read_text() for path in sysctl.glob("*.conf"))
        self.assertIn("kernel.printk = 1 ", settings)

    def test_launcher_has_no_pre_rename_fallbacks(self) -> None:
        install_script = (Path(__file__).parents[1] / "build/install/install").read_text()
        self.assertNotIn("arch_setup", install_script)
        self.assertNotIn("ARCH_SETUP_DATA", install_script)

    def test_new_iso_keeps_repository_payload_out_of_boot_image(self) -> None:
        build_script = (Path(__file__).parents[1] / "build/install/build_iso.sh").read_text()
        install_script = (Path(__file__).parents[1] / "build/install/install").read_text()

        self.assertNotIn('"$repo_root/" "$payload/"', build_script)
        self.assertNotIn('-map "$payload" /arch_setup', build_script)
        self.assertIn('cp "$base_iso" "$final_iso"', build_script)
        self.assertIn("findfs LABEL=X86_64_SETUP", install_script)
        self.assertIn('writable_data_mount="/run/x86-64-setup-data"', install_script)
        self.assertIn(
            'findmnt -rn --mountpoint "$writable_data_mount"',
            install_script,
        )


if __name__ == "__main__":
    unittest.main()
