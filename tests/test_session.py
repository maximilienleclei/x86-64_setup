import importlib
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


plasma_settings = importlib.import_module("step.oe_configure_plasma_settings")
plasma_basics = importlib.import_module("step.oea_configure_plasma_basics")
sddm = importlib.import_module("step.oa_configure_sddm")


class SessionSystemConfigurationTests(unittest.TestCase):
    def test_dolphin_capacity_warning_uses_accent_blue(self) -> None:
        commands: list[str] = []
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            plasma_basics._setup_plasma_basics(
                "max",
                "desktop",
                chroot_fn=commands.append,
                build_path_fn=lambda path: build_root / path.lstrip("/"),
                write_file_fn=lambda path, content: path.write_text(content),
            )

        self.assertIn(
            "sudo -u max kwriteconfig6 --file kdeglobals "
            "--group Colors:View --key ForegroundNegative 61,174,233",
            commands,
        )

    def test_disables_idle_screen_locking(self) -> None:
        with patch.object(plasma_settings, "chroot") as chroot:
            plasma_settings._disable_idle_screen_lock("max")

        self.assertEqual(
            [call.args[0] for call in chroot.call_args_list],
            [
                "sudo -u max kwriteconfig6 --file kscreenlockerrc "
                "--group Daemon --key Autolock false",
                "sudo -u max kwriteconfig6 --file kscreenlockerrc "
                "--group Daemon --key LockOnResume false",
            ],
        )

    def test_macbook_power_events_shutdown_in_every_power_profile(self) -> None:
        commands: list[str] = []
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            plasma_basics._setup_plasma_basics(
                "max",
                "macbook",
                chroot_fn=commands.append,
                build_path_fn=lambda path: build_root / path.lstrip("/"),
                write_file_fn=lambda path, content: path.write_text(content),
            )

        power_commands = "\n".join(
            command for command in commands if "--file powerdevilrc" in command
        )
        for profile in ("AC", "Battery", "LowBattery"):
            self.assertIn(
                f"--group {profile} --group SuspendAndShutdown --key LidAction 8",
                power_commands,
            )
            self.assertIn(
                f"--group {profile} --group SuspendAndShutdown --key PowerButtonAction 8",
                power_commands,
            )

        self.assertNotIn("--key LidAction 1", power_commands)

    def test_supported_hosts_configure_cancelable_critical_battery_actions(self) -> None:
        expected_actions = {
            "deck": 1,
            "legion": 1,
            "macbook": 8,
        }
        for hostname, action in expected_actions.items():
            commands: list[str] = []
            with TemporaryDirectory() as temporary:
                build_root = Path(temporary)
                plasma_basics._setup_plasma_basics(
                    "max",
                    hostname,
                    chroot_fn=commands.append,
                    build_path_fn=lambda path: build_root / path.lstrip("/"),
                    write_file_fn=lambda path, content: path.write_text(content),
                )

            self.assertTrue(
                any(
                    "--group BatteryManagement --key BatteryCriticalLevel 25" in command
                    for command in commands
                )
            )
            self.assertTrue(
                any(
                    f"--group BatteryManagement --key BatteryCriticalAction {action}"
                    in command
                    for command in commands
                )
            )

            profile_sleep_modes = [
                command
                for command in commands
                if "--key SleepMode 1" in command
            ]
            if hostname in ("deck", "legion"):
                self.assertEqual(len(profile_sleep_modes), 3)
            else:
                self.assertFalse(profile_sleep_modes)

    def test_desktop_does_not_configure_critical_battery_action(self) -> None:
        commands: list[str] = []
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            plasma_basics._setup_plasma_basics(
                "max",
                "desktop",
                chroot_fn=commands.append,
                build_path_fn=lambda path: build_root / path.lstrip("/"),
                write_file_fn=lambda path, content: path.write_text(content),
            )

        self.assertFalse(
            any("--group BatteryManagement" in command for command in commands)
        )

    def test_configures_sddm_autologin_with_session_filename(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            with patch.object(
                sddm,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                sddm._setup_sddm_autologin(
                    "max", "/usr/share/wayland-sessions/plasma.desktop"
                )

            self.assertEqual(
                (build_root / "etc/sddm.conf.d/autologin.conf").read_text(),
                "[Autologin]\nUser=max\nSession=plasma.desktop\n",
            )

    def test_deck_uses_the_shared_plasma_session(self) -> None:
        project_root = Path(__file__).parents[1]
        with (project_root / "config/base.toml").open("rb") as stream:
            base_config = tomllib.load(stream)
        with (project_root / "config/host/deck.toml").open("rb") as stream:
            deck_config = tomllib.load(stream)

        self.assertEqual(
            deck_config.get("default_session", base_config["default_session"]),
            base_config["default_session"],
        )

    def test_deck_uses_the_repository_plasma_keyboard(self) -> None:
        project_root = Path(__file__).parents[1]
        with (project_root / "config/host/deck.toml").open("rb") as stream:
            deck_config = tomllib.load(stream)

        self.assertIn("plasma-keyboard", deck_config["packages"]["extra"])
        self.assertNotIn("maliit-keyboard", deck_config["packages"]["extra"])

    def test_deck_virtual_keyboard_uses_the_plasma_desktop_entry(self) -> None:
        commands: list[str] = []
        with TemporaryDirectory() as temporary:
            with (
                patch.object(
                    sddm,
                    "build_path",
                    side_effect=lambda path: Path(temporary) / path.lstrip("/"),
                ),
                patch.object(sddm, "write_file"),
                patch.object(sddm, "chroot", side_effect=commands.append),
            ):
                sddm._setup_virtual_keyboard("max")

        self.assertTrue(
            any(
                "org.kde.plasma.keyboard.desktop" in command
                for command in commands
            )
        )
        self.assertFalse(any("maliit-keyboard" in command for command in commands))


if __name__ == "__main__":
    unittest.main()
