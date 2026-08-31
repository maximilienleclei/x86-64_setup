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

    def test_apollo_isolation_preserves_streaming_devices_and_capability(self) -> None:
        wrapper = (self.project_root / "app/Apollo.sh").read_text()

        self.assertIn("exec /usr/bin/bwrap", wrapper)
        self.assertIn("--cap-drop ALL", wrapper)
        self.assertIn("--cap-add CAP_SYS_ADMIN", wrapper)
        self.assertIn("--dev-bind \"$path\" \"$path\"", wrapper)
        self.assertIn("/dev/uinput", wrapper)
        self.assertIn("/dev/uhid", wrapper)
        self.assertIn("--ro-bind /usr/local/bin/arch-setup-steam /usr/bin/steam", wrapper)
        self.assertIn('--bind "$apollo_config" "$sandbox_home/.config/sunshine"', wrapper)
        self.assertIn('--bind "$steam_home" "$sandbox_home/app/Steam"', wrapper)
        self.assertIn("capture_args+=(capture=x11)", wrapper)
        self.assertNotIn("--unshare-net", wrapper)

    def test_apollo_service_dropin_uses_the_installed_wrapper(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            with patch.object(
                app_services,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ), patch.object(app_services, "user_home", return_value=home):
                app_services._install_apollo_service("max")

            dropin = (
                root / "etc/systemd/user/apollo.service.d/10-bwrap.conf"
            ).read_text()
            self.assertIn("ExecStart=\n", dropin)
            self.assertIn(
                "ExecStart=/usr/bin/newgrp input -c /usr/local/bin/arch-setup-apollo",
                dropin,
            )
            self.assertNotIn("SupplementaryGroups=", dropin)
            wants_path = home / (
                ".config/systemd/user/xdg-desktop-autostart.target.wants/"
                "apollo.service"
            )
            self.assertTrue(wants_path.is_symlink())
            self.assertEqual(
                wants_path.readlink(),
                Path("/usr/lib/systemd/user/apollo.service"),
            )


if __name__ == "__main__":
    unittest.main()
