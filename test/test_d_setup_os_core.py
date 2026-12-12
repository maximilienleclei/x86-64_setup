import importlib
import unittest
from unittest.mock import patch

from util.testing import fake_build

bootstrap = importlib.import_module("build.da_bootstrap_cachyos")
detection = importlib.import_module("build.db_detect_cachyos")
pacman = importlib.import_module("build.dc_generate_pacman_conf")
package_configs = importlib.import_module("build.dd_copy_package_configs")


class OsCoreTests(unittest.TestCase):
    def test_bootstraps_cachyos_packages_from_official_repository(self) -> None:
        with (
            fake_build() as build,
            patch.object(bootstrap, "configure_gpg_keyserver"),
            patch.object(
                bootstrap, "_live_pacman_is_cachyos_build", return_value=False
            ),
        ):
            bootstrap.bootstrap_cachyos_packages()

        commands = build.commands
        self.assertIn("pacman-key --init", commands)
        self.assertIn(
            "pacman-key --recv-keys F3B607488DB35A47 --keyserver hkps://keyserver.ubuntu.com",
            commands,
        )
        self.assertIn("pacman-key --lsign-key F3B607488DB35A47", commands)
        bootstrap_install = next(
            command for command in commands if "cachyos-keyring" in command
        )
        self.assertIn("https://mirror.cachyos.org", bootstrap._CACHYOS_BOOTSTRAP_CONFIG)
        self.assertIn(
            "--overwrite '/usr/share/pacman/keyrings/*'",
            bootstrap_install,
        )
        self.assertIn("cachyos-mirrorlist", bootstrap_install)
        self.assertIn("cachyos-v3-mirrorlist", bootstrap_install)
        self.assertIn("cachyos-v4-mirrorlist", bootstrap_install)
        self.assertIn("cachyos-v4-mirrorlist pacman", bootstrap_install)
        self.assertIn("pacman-key --populate archlinux cachyos", commands)

    def test_update_does_not_upgrade_the_running_systems_pacman(self) -> None:
        # Upgrading only pacman on a running system fails as soon as the new
        # build needs a library version that the running system lacks.
        with (
            fake_build() as build,
            patch.object(bootstrap, "configure_gpg_keyserver"),
            patch.object(
                bootstrap, "_live_pacman_is_cachyos_build", return_value=True
            ),
        ):
            bootstrap.bootstrap_cachyos_packages()

        bootstrap_install = next(
            command for command in build.commands if "cachyos-keyring" in command
        )
        self.assertTrue(bootstrap_install.endswith("cachyos-v4-mirrorlist"))
        self.assertNotIn(" pacman", bootstrap_install.split("cachyos-keyring")[1])

    def test_copies_public_keyring_readable_by_unprivileged_build_user(self) -> None:
        with (
            fake_build() as build,
            patch.object(package_configs, "bootstrap_cachyos_packages"),
            patch.object(package_configs, "generate_pacman_conf", return_value=""),
        ):
            package_configs.copy_package_configs("legion")

        commands = build.commands
        keyring_dir = str(build.path("/etc/pacman.d/gnupg"))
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
            detection._select_cachyos_repo_tier("znver5", ""),
            "znver4",
        )

    def test_selects_v4_before_v3_when_no_zen_target_is_reported(self) -> None:
        loader_output = "x86-64-v3 (supported, searched)\nx86-64-v4 (supported, searched)"
        self.assertEqual(
            detection._select_cachyos_repo_tier("generic", loader_output),
            "v4",
        )

    def test_generated_znver4_config_accepts_generic_and_optimized_packages(self) -> None:
        pacman_config = pacman.generate_pacman_conf("legion", repo_tier="znver4")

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

    def test_macbook_forces_generic_cachyos_architecture(self) -> None:
        pacman_config = pacman.generate_pacman_conf("macbook", repo_tier="v3")

        self.assertIn("Architecture = x86_64\n", pacman_config)
        self.assertNotIn("x86_64_v3", pacman_config)
        self.assertNotIn("x86_64_v4", pacman_config)
        self.assertNotIn("[cachyos-v3]", pacman_config)
        self.assertNotIn("[cachyos-v4]", pacman_config)
        self.assertIn(
            "Server = https://mirror.cachyos.org/repo/$arch/$repo",
            pacman_config,
        )
    def test_deck_leaves_out_the_game_controller_settings_module(self) -> None:
        kcm = (
            "NoExtract = usr/lib/qt6/plugins/plasma/kcms/systemsettings/"
            "kcm_gamecontroller.so\n"
        )
        deck_config = pacman.generate_pacman_conf("deck", repo_tier="v3")
        legion_config = pacman.generate_pacman_conf("legion", repo_tier="v3")

        self.assertIn(kcm, deck_config)
        self.assertLess(deck_config.index(kcm), deck_config.index("[cachyos-v3]"))
        self.assertNotIn("NoExtract", legion_config)


if __name__ == "__main__":
    unittest.main()
