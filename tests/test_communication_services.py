import importlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


enable_services = importlib.import_module("step.i_enable_services")
app_data = importlib.import_module("step.ne_setup_app_data")


class CommunicationServiceTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_sshd_is_enabled_on_every_host(self) -> None:
        for hostname in ("desktop", "macbook", "legion", "deck"):
            with TemporaryDirectory() as temporary:
                home = Path(temporary) / "home/max"
                with (
                    patch.object(enable_services, "chroot") as chroot,
                    patch.object(enable_services, "user_home", return_value=home),
                ):
                    enable_services.i_enable_services("max", hostname)

                enabled = any(
                    call.args == ("systemctl enable sshd.service",)
                    for call in chroot.call_args_list
                )
                self.assertTrue(enabled, hostname)

    def test_kwallet_setup_avoids_chroot_session_dependencies(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            with (
                patch.object(enable_services, "chroot") as chroot,
                patch.object(enable_services, "user_home", return_value=home),
            ):
                enable_services.i_enable_services("max", "deck")

        commands = [call.args[0] for call in chroot.call_args_list]
        self.assertIn(
            "kwriteconfig6 --file /home/max/.config/kwalletrc "
            "--group KSecretD --key Enabled true",
            commands,
        )
        self.assertIn(
            "kwriteconfig6 --file /home/max/.config/kwalletrc "
            "--group Migration --key MigrateTo3rdParty false",
            commands,
        )
        self.assertIn(
            "chown max:max /home/max/.config/kwalletrc",
            commands,
        )

    def test_sddm_does_not_start_a_competing_gnome_keyring(self) -> None:
        with TemporaryDirectory() as temporary:
            build_root = Path(temporary)
            pam_dir = build_root / "etc/pam.d"
            pam_dir.mkdir(parents=True)
            for service in ("sddm", "sddm-autologin"):
                (pam_dir / service).write_text(
                    "auth include system-login\n"
                    "-auth optional pam_gnome_keyring.so\n"
                    "-auth optional pam_kwallet5.so\n"
                    "session include system-login\n"
                    "-session optional pam_gnome_keyring.so auto_start\n"
                    "-session optional pam_kwallet5.so auto_start\n"
                )

            with patch.object(
                enable_services,
                "build_path",
                side_effect=lambda path: build_root / path.lstrip("/"),
            ):
                enable_services._disable_gnome_keyring_pam_hooks()

            for service in ("sddm", "sddm-autologin"):
                pam_config = (pam_dir / service).read_text()
                self.assertNotIn("pam_gnome_keyring.so", pam_config)
                self.assertIn("pam_kwallet5.so", pam_config)

    def test_ksecretd_starts_before_autologin_apps(self) -> None:
        autostart = self.project_root / "home_file/all/.config/autostart/ksecretd.desktop"
        content = autostart.read_text()

        self.assertIn("Exec=/usr/bin/ksecretd", content)
        self.assertIn("OnlyShowIn=KDE;", content)
        self.assertIn("X-KDE-autostart-phase=0", content)

    def test_managed_desktop_entries_use_the_isolated_launchers(self) -> None:
        desktop_root = self.project_root / "home_file/all/.local/share/applications"
        expected = {
            "Signal.desktop": ("arch-setup-signal", "signal-desktop"),
            "WeChat.desktop": ("arch-setup-wechat", "wechat"),
            "KDEConnect.desktop": ("arch-setup-kdeconnect", "kdeconnect"),
        }

        for filename, (launcher, icon) in expected.items():
            desktop = (desktop_root / filename).read_text()
            self.assertIn(f"Exec=/usr/local/bin/{launcher} %U", desktop)
            self.assertIn(f"Icon={icon}", desktop)

    def test_vendor_desktop_cleanup_leaves_kde_connect_daemon_autostart(self) -> None:
        source = (self.project_root / "step/nf_cleanup_app_files.py").read_text()

        for filename in ("signal.desktop", "wechat.desktop", "org.kde.kdeconnect.app.desktop"):
            self.assertIn(f'"{filename}"', source)
        self.assertNotIn('"org.kde.kdeconnect.daemon.desktop"', source)

    def test_persistent_homes_are_created_for_all_gui_clients(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            with patch.object(app_data, "user_home", return_value=home):
                app_data._create_app_directories("max")

            for app in ("Apollo", "KDEConnect", "Signal", "WeChat"):
                self.assertTrue((home / f"app/{app}").is_dir(), app)

            for emulator in ("Cemu", "RPCS3", "RetroArch", "Ryujinx", "ShadPS4"):
                self.assertTrue((home / f"app/{emulator}").is_dir(), emulator)

            self.assertFalse((home / "cloud/Dropbox/video_game").exists())


if __name__ == "__main__":
    unittest.main()
