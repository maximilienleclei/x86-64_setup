import importlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


app_data = importlib.import_module("step.ne_setup_app_data")
app_services = importlib.import_module("step.nb_setup_app_services")
app_wrappers = importlib.import_module("step.na_setup_app_wrappers")


class AppSetupWrapperTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_brave_does_not_bind_proc_mounts_symlink(self) -> None:
        wrapper = (self.project_root / "app/Brave.sh").read_text()
        self.assertNotIn('proc_dir/mounts" /proc/mounts', wrapper)

    def test_brave_binds_downloads_only_when_it_exists(self) -> None:
        wrapper = (self.project_root / "app/Brave.sh").read_text()
        self.assertIn("downloads_binds=()", wrapper)
        self.assertIn("if [ -d /home/max/Downloads ]; then", wrapper)
        self.assertIn('"${downloads_binds[@]}"', wrapper)

    def test_brave_keeps_chromium_sandbox_enabled(self) -> None:
        wrapper = (self.project_root / "app/Brave.sh").read_text()
        self.assertNotIn("--no-sandbox", wrapper)
        self.assertIn("--cap-drop ALL", wrapper)

    def test_offline_emulator_wrappers_make_the_system_readonly(self) -> None:
        wrappers = {
            "Cemu": 'app_home="/home/max/app/Cemu"',
            "RPCS3": 'app_home="/home/max/app/RPCS3"',
            "RetroArch": 'app_home="/home/max/app/RetroArch"',
            "Ryujinx": 'app_home="/home/max/app/Ryujinx"',
            "ShadPS4": 'app_home="/home/max/app/ShadPS4"',
        }

        for name, home_declaration in wrappers.items():
            with self.subTest(name=name):
                wrapper = (self.project_root / f"app/{name}.sh").read_text()
                self.assertIn(home_declaration, wrapper)
                self.assertIn("--ro-bind / /", wrapper)
                self.assertIn("--tmpfs /home", wrapper)
                self.assertIn('--bind "$app_home" /home/max', wrapper)
                self.assertIn("--dev /dev", wrapper)
                self.assertIn("--tmpfs /tmp", wrapper)
                self.assertIn("--unshare-net", wrapper)
                self.assertIn("--cap-drop ALL", wrapper)
                self.assertNotIn("--bind / /", wrapper)

    def test_vscodium_can_write_real_home_but_not_system_paths(self) -> None:
        wrapper = (self.project_root / "app/VSCodium.sh").read_text()

        self.assertIn("--ro-bind / /", wrapper)
        self.assertIn('--bind "$real_home" "$real_home"', wrapper)
        self.assertIn("--dev /dev", wrapper)
        self.assertIn("--tmpfs /tmp", wrapper)
        self.assertIn("--unshare-net", wrapper)
        self.assertIn("--cap-drop ALL", wrapper)
        self.assertNotIn("--dev-bind / /", wrapper)

    def test_ludusavi_keeps_real_home_for_save_scanning_and_restoring(self) -> None:
        wrapper = (self.project_root / "app/Ludusavi.sh").read_text()

        self.assertIn("--ro-bind / /", wrapper)
        self.assertIn('--bind "$real_home" "$real_home"', wrapper)
        self.assertIn("--setenv HOME \"$real_home\"", wrapper)
        self.assertIn(
            '--setenv XDG_CONFIG_HOME "$ludusavi_home/.config"',
            wrapper,
        )
        self.assertIn("/usr/bin/ludusavi", wrapper)
        self.assertIn("--cap-drop ALL", wrapper)
        self.assertNotIn("--unshare-net", wrapper)

    def test_qbittorrent_uses_native_gui_and_tray_settings(self) -> None:
        source = "\n".join(
            (
                (self.project_root / "step/ne_setup_app_data.py").read_text(),
                (self.project_root / "step/na_setup_app_wrappers.py").read_text(),
            )
        )
        base_config = (self.project_root / "config/base.toml").read_text()
        self.assertIn('"qbittorrent",', base_config)
        self.assertIn(
            "Session\\\\DefaultSavePath=/home/{username}/app/qBittorrent/downloads",
            source,
        )
        self.assertIn("General\\\\SystrayEnabled=true", source)
        self.assertIn("General\\\\StartMinimized=true", source)
        self.assertIn("WebUI\\\\Enabled=false", source)
        self.assertNotIn("_setup_qbittorrent_service", source)
        self.assertIn("app/qBittorrent.sh", source)

        wrapper = (self.project_root / "app/qBittorrent.sh").read_text()
        self.assertIn("exec bwrap", wrapper)
        self.assertIn('--bind "$qbit_config" "$qbit_config"', wrapper)
        self.assertIn('--bind "$qbit_data" "$qbit_data"', wrapper)
        self.assertIn('--bind "$qbit_downloads" "$qbit_downloads"', wrapper)
        self.assertIn("--cap-drop ALL", wrapper)
        self.assertIn("--unshare-pid", wrapper)
        self.assertNotIn("--unshare-net", wrapper)

    def test_generated_services_use_installed_wrappers(self) -> None:
        source = (self.project_root / "step/nb_setup_app_services.py").read_text()
        self.assertIn("ExecStart=/usr/local/bin/arch-setup-jellyfin", source)
        self.assertNotIn("/home/{username}/cloud/arch_setup/app/", source)

    def test_sunshine_isolation_preserves_streaming_devices_and_capability(self) -> None:
        wrapper = (self.project_root / "app/Sunshine.sh").read_text()

        self.assertIn("exec /usr/bin/bwrap", wrapper)
        self.assertIn("--cap-drop ALL", wrapper)
        self.assertIn("--cap-add CAP_SYS_ADMIN", wrapper)
        self.assertIn("--dev-bind \"$path\" \"$path\"", wrapper)
        self.assertIn("/dev/uinput", wrapper)
        self.assertIn("/dev/uhid", wrapper)
        self.assertIn("--ro-bind /usr/local/bin/arch-setup-steam /usr/bin/steam", wrapper)
        self.assertIn('--bind "$sunshine_config" "$sandbox_home/.config/sunshine"', wrapper)
        self.assertIn('--bind "$steam_home" "$sandbox_home/app/Steam"', wrapper)
        self.assertIn('sunshine_binary="$(readlink -f /usr/bin/sunshine', wrapper)
        self.assertIn("--ro-bind /usr/bin /usr/bin", wrapper)
        self.assertNotIn('--ro-bind "$sunshine_binary" /usr/bin/sunshine', wrapper)
        self.assertNotIn("--symlink /usr/bin/bash /usr/bin/sh", wrapper)
        self.assertIn("--setenv LC_ALL en_CA.UTF-8", wrapper)
        self.assertNotIn("--setenv LC_ALL en_US.UTF-8", wrapper)
        self.assertNotIn("/usr/bin/sunshine-", wrapper)
        self.assertIn("capture_args+=(capture=x11)", wrapper)
        self.assertNotIn("--unshare-net", wrapper)

    def test_sunshine_service_dropin_uses_the_installed_wrapper(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            legacy_dropin = (
                root / "etc/systemd/user/apollo.service.d/10-bwrap.conf"
            )
            legacy_dropin.parent.mkdir(parents=True)
            legacy_dropin.write_text("legacy")
            legacy_wants = home / (
                ".config/systemd/user/xdg-desktop-autostart.target.wants/"
                "apollo.service"
            )
            legacy_wants.parent.mkdir(parents=True)
            legacy_wants.symlink_to("/usr/lib/systemd/user/apollo.service")
            with patch.object(
                app_services,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ), patch.object(app_services, "user_home", return_value=home):
                app_services._install_sunshine_service("max")

            dropin = (
                root
                / "etc/systemd/user/app-dev.lizardbyte.app.Sunshine.service.d/10-bwrap.conf"
            ).read_text()
            self.assertIn("ExecStart=\n", dropin)
            self.assertIn(
                "ExecStart=/usr/bin/newgrp input -c /usr/local/bin/arch-setup-sunshine",
                dropin,
            )
            self.assertNotIn("SupplementaryGroups=", dropin)
            wants_path = home / (
                ".config/systemd/user/xdg-desktop-autostart.target.wants/"
                "sunshine.service"
            )
            self.assertTrue(wants_path.is_symlink())
            self.assertEqual(
                wants_path.readlink(),
                Path("/usr/lib/systemd/user/app-dev.lizardbyte.app.Sunshine.service"),
            )
            self.assertFalse(legacy_dropin.exists())
            self.assertFalse(legacy_wants.exists())


if __name__ == "__main__":
    unittest.main()
