import importlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from util.testing import fake_build

from config.apps import vendor_desktop_files
from config.hosts import HOSTS
from config.loader import load_config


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
                    patch.object(enable_services, "write_file"),
                ):
                    enable_services.i_enable_services("max", hostname)

                enabled = any(
                    call.args == ("systemctl enable sshd.service",)
                    for call in chroot.call_args_list
                )
                self.assertTrue(enabled, hostname)

    def test_ssh_host_keys_are_made_once_and_persist(self) -> None:
        keys = enable_services._SSH_HOST_KEYS
        for hostname in HOSTS:
            with fake_build() as build:
                for key in keys.values():
                    self.assertIn(str(Path(key).parent), load_config(hostname).persisting_dirs)
                enable_services.i_enable_services("max", hostname)
                config = build.read("/etc/ssh/sshd_config.d/10-x86-64-setup-host-key.conf")
                keepalive = build.read(
                    "/etc/ssh/sshd_config.d/11-x86-64-setup-keepalive.conf"
                )
                unit = build.read(
                    "/etc/systemd/system/sshdgenkeys.service.d/10-x86-64-setup.conf"
                )
                client = build.read("/etc/ssh/ssh_config.d/10-x86-64-setup-post-quantum.conf")
            mldsa, ed25519 = keys["mldsa44-ed25519"], keys["ed25519"]
            # The ML-DSA key is offered first; the Ed25519 one stays.
            self.assertEqual(config, f"HostKey {mldsa}\nHostKey {ed25519}\n")
            self.assertEqual(keepalive, "ClientAliveInterval 30\nClientAliveCountMax 3\n")
            # A machine that has only its old Ed25519 key gets the ML-DSA one too.
            self.assertIn(f"ConditionPathExists=|!{mldsa}\n", unit)
            self.assertIn(f"ConditionPathExists=|!{ed25519}\n", unit)
            self.assertIn(f"ExecStart=-/usr/bin/ssh-keygen -q -t mldsa44-ed25519 -N '' -C '' -f {mldsa}\n", unit)
            self.assertIn(f"ExecStart=-/usr/bin/ssh-keygen -q -t ed25519 -N '' -C '' -f {ed25519}\n", unit)
            # Only for this setup's own machines; other servers keep the default.
            self.assertEqual(
                client,
                "Host desktop macbook deck legion 100.64.* 10.42.0.1 10.42.0.2\n"
                "  HostKeyAlgorithms ^ssh-mldsa44-ed25519-cert,ssh-mldsa44-ed25519\n",
            )

    def test_kwallet_setup_is_deterministic_and_noninteractive(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            with (
                patch.object(enable_services, "chroot") as chroot,
                patch.object(enable_services, "user_home", return_value=home),
                patch.object(enable_services, "write_file") as write_file,
            ):
                enable_services.i_enable_services("max", "deck")

        commands = [call.args[0] for call in chroot.call_args_list]
        self.assertIn(
            "chown max:max /home/max/.config/kwalletrc",
            commands,
        )
        self.assertIn(
            "runuser -u max -- env HOME=/home/max "
            "XDG_CONFIG_HOME=/home/max/.config "
            "XDG_DATA_HOME=/home/max/.local/share "
            "QT_QPA_PLATFORM=offscreen "
            "dbus-run-session -- /usr/local/libexec/x86-64-setup-kwallet --initialize",
            commands,
        )

        config_write = next(
            call
            for call in write_file.call_args_list
            if call.args
            and str(call.args[0]).endswith("/home/max/.config/kwalletrc")
        )
        config = config_write.args[1]
        self.assertIn("Default Wallet=kdewallet", config)
        self.assertIn("Use One Wallet=true", config)
        self.assertIn("First Use=false", config)
        self.assertIn("[KSecretD]\nEnabled=true", config)
        self.assertIn("[Migration]\nMigrateTo3rdParty=false", config)

        initializer_write = next(
            call
            for call in write_file.call_args_list
            if call.args
            and str(call.args[0]).endswith("/usr/local/libexec/x86-64-setup-kwallet")
        )
        self.assertEqual(initializer_write.kwargs["mode"], 0o755)

    def test_kwallet_initializer_is_installed_as_a_python_script(self) -> None:
        initializer = self.project_root / "config/kwallet/initialize.py"
        content = initializer.read_text()

        self.assertIn("--pam-login", content)
        self.assertIn("hashlib.pbkdf2_hmac", content)
        self.assertIn('WALLET_NAME = "kdewallet"', content)
        self.assertIn("QT_QPA_PLATFORM", content)

    def test_sddm_does_not_start_a_competing_gnome_keyring(self) -> None:
        with fake_build() as build:
            build_root = build.root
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
            "Signal.desktop": ("x86-64-setup-signal", "signal-desktop"),
            "WeChat.desktop": ("x86-64-setup-wechat", "wechat"),
        }

        for filename, (launcher, icon) in expected.items():
            desktop = (desktop_root / filename).read_text()
            self.assertIn(f"Exec=/usr/local/bin/{launcher} %U", desktop)
            self.assertIn(f"Icon={icon}", desktop)

    def test_vendor_desktop_cleanup_removes_the_clients_entries(self) -> None:
        removed = vendor_desktop_files()

        for filename in ("signal.desktop", "wechat.desktop"):
            self.assertIn(filename, removed)

    def test_persistent_homes_are_created_for_all_gui_clients(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            with patch.object(app_data, "user_home", return_value=home):
                with patch.object(app_data, "chroot"):
                    app_data.create_app_directories("max")

            for app in (
                "Signal",
                "WeChat",
            ):
                self.assertTrue((home / f"app/{app}").is_dir(), app)

            for emulator in ("Cemu", "Lichii", "RPCS3", "RetroArch", "Ryujinx", "ShadPS4", "SharpEmu"):
                self.assertTrue((home / f"app/{emulator}").is_dir(), emulator)

            self.assertFalse((home / "cloud/Proton Drive/video_game").exists())


if __name__ == "__main__":
    unittest.main()
