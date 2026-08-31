import importlib
import unittest
from pathlib import Path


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


if __name__ == "__main__":
    unittest.main()
