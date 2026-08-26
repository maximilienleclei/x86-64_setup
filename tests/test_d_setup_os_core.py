import importlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


os_core = importlib.import_module("step.d_setup_os_core")


class OsCoreTests(unittest.TestCase):
    def test_bootstraps_cachyos_packages_from_official_repository(self) -> None:
        with (
            patch.object(os_core, "run_cmd") as run_cmd,
            patch.object(os_core, "configure_gpg_keyserver"),
        ):
            os_core._bootstrap_cachyos_packages()

        commands = [call.args[0] for call in run_cmd.call_args_list]
        self.assertIn("pacman-key --init", commands)
        self.assertIn(
            "pacman-key --recv-keys F3B607488DB35A47 --keyserver hkps://keyserver.ubuntu.com",
            commands,
        )
        self.assertIn("pacman-key --lsign-key F3B607488DB35A47", commands)
        bootstrap_install = next(
            command for command in commands if "cachyos-keyring" in command
        )
        self.assertIn("https://mirror.cachyos.org", os_core._CACHYOS_BOOTSTRAP_CONFIG)
        self.assertIn(
            "--overwrite '/usr/share/pacman/keyrings/*'",
            bootstrap_install,
        )
        self.assertIn("cachyos-mirrorlist", bootstrap_install)
        self.assertIn("cachyos-v3-mirrorlist", bootstrap_install)
        self.assertIn("cachyos-v4-mirrorlist", bootstrap_install)
        self.assertIn("cachyos-v4-mirrorlist pacman", bootstrap_install)
        self.assertIn("pacman-key --populate archlinux cachyos", commands)

    def test_copies_public_keyring_readable_by_unprivileged_build_user(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            with (
                patch.object(os_core, "BUILD_ROOT", Path(temporary) / "build"),
                patch.object(os_core, "run_cmd") as run_cmd,
                patch.object(os_core, "_bootstrap_cachyos_packages"),
                patch.object(os_core, "_generate_pacman_conf", return_value=""),
                patch.object(os_core, "write_file"),
            ):
                os_core._copy_package_configs("legion")

        commands = [call.args[0] for call in run_cmd.call_args_list]
        keyring_dir = str(Path(temporary) / "build/etc/pacman.d/gnupg")
        self.assertIn(f"chmod 755 {keyring_dir}", commands)
        self.assertTrue(
            any(
                command.startswith(f"find {keyring_dir}")
                and "pubring.gpg" in command
                and "trustdb.gpg" in command
                and "chmod a+r" in command
                for command in commands
            )
        )

    def test_selects_cachyos_znver4_for_zen5(self) -> None:
        self.assertEqual(
            os_core._select_cachyos_repo_tier("znver5", ""),
            "znver4",
        )

    def test_selects_v4_before_v3_when_no_zen_target_is_reported(self) -> None:
        loader_output = "x86-64-v3 (supported, searched)\nx86-64-v4 (supported, searched)"
        self.assertEqual(
            os_core._select_cachyos_repo_tier("generic", loader_output),
            "v4",
        )

    def test_generated_znver4_config_accepts_generic_and_optimized_packages(self) -> None:
        pacman_config = os_core._generate_pacman_conf("legion", repo_tier="znver4")

        self.assertIn("Architecture = x86_64 x86_64_v4 x86_64_v3", pacman_config)
        self.assertIn(
            "Server = https://mirror.cachyos.org/repo/$arch_v4/$repo",
            pacman_config,
        )
        self.assertLess(
            pacman_config.index("[cachyos-znver4]"),
            pacman_config.index("[cachyos-v4]"),
        )
        self.assertLess(
            pacman_config.index("[cachyos-v4]"),
            pacman_config.index("[cachyos-v3]"),
        )
        self.assertLess(
            pacman_config.index("[cachyos-v3]"),
            pacman_config.index("[cachyos]"),
        )

    def test_macbook_refuses_a_different_same_release_usb_kernel(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            live_root = root / "live/usr/lib/modules"
            build_root = root / "build"
            live_dir = live_root / "6.1-cachyos-lts"
            build_dir = build_root / "usr/lib/modules/6.1-cachyos-lts"
            live_dir.mkdir(parents=True)
            build_dir.mkdir(parents=True)
            (build_root / "boot").mkdir(parents=True)
            (live_dir / "vmlinuz").write_bytes(b"live kernel")
            (build_dir / "vmlinuz").write_bytes(b"repository kernel")
            (build_root / "boot/vmlinuz-linux-cachyos-lts").write_bytes(
                b"repository kernel"
            )

            with patch.object(os_core, "run_cmd") as run_cmd:
                os_core._use_live_usb_kernel(
                    "cachyos-lts",
                    allow_version_mismatch=False,
                    live_modules_root=live_root,
                    build_root=build_root,
                )

            run_cmd.assert_not_called()
            self.assertEqual(
                (build_root / "boot/vmlinuz-linux-cachyos-lts").read_bytes(),
                b"repository kernel",
            )


if __name__ == "__main__":
    unittest.main()
