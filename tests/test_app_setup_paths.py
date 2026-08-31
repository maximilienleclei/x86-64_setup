import importlib
import os
from tempfile import TemporaryDirectory
import unittest
from pathlib import Path
from unittest.mock import patch


app_wrappers = importlib.import_module("step.na_setup_app_wrappers")
app_data = importlib.import_module("step.ne_setup_app_data")
dropbox = importlib.import_module("step.nd_setup_dropbox")
cleanup = importlib.import_module("step.nf_cleanup_app_files")


class AppSetupPathTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_sandboxed_wrappers_have_stable_install_commands(self) -> None:
        expected = {
            "arch-setup-proton-pass": "app/ProtonPass.sh",
            "arch-setup-signal": "app/Signal.sh",
            "signal-desktop": "app/Signal.sh",
            "arch-setup-wechat": "app/WeChat.sh",
            "wechat": "app/WeChat.sh",
            "arch-setup-kdeconnect": "app/KDEConnect.sh",
            "kdeconnect-app": "app/KDEConnect.sh",
            "arch-setup-steam": "app/Steam.sh",
            "arch-setup-cemu": "app/emulator/Cemu.sh",
            "arch-setup-rpcs3": "app/emulator/RPCS3.sh",
            "arch-setup-retroarch": "app/emulator/RetroArch.sh",
            "arch-setup-ryujinx": "app/emulator/Ryujinx.sh",
            "arch-setup-shadps4": "app/emulator/ShadPS4.sh",
            "arch-setup-qbittorrent": "app/qBittorrent.sh",
            "arch-setup-jellyfin": "app/Jellyfin.sh",
        }

        self.assertEqual(set(app_wrappers._SANDBOXED_APP_WRAPPERS), set(expected))
        for command, source in expected.items():
            self.assertEqual(app_wrappers._SANDBOXED_APP_WRAPPERS[command], source)
            self.assertTrue((self.project_root / source).is_file())

    def test_desktop_entries_do_not_depend_on_checkout_paths(self) -> None:
        expected = {
            "Cemu.desktop": "/usr/local/bin/arch-setup-cemu",
            "forticlient.desktop": "/usr/local/bin/arch-setup-forticlient %U",
            "KDEConnect.desktop": "/usr/local/bin/arch-setup-kdeconnect %U",
            "ProtonPass.desktop": "/usr/local/bin/arch-setup-proton-pass %U",
            "RPCS3.desktop": "/usr/local/bin/arch-setup-rpcs3",
            "RetroArch.desktop": "/usr/local/bin/arch-setup-retroarch",
            "Ryujinx.desktop": "/usr/local/bin/arch-setup-ryujinx",
            "ShadPS4.desktop": "/usr/local/bin/arch-setup-shadps4",
            "Signal.desktop": "/usr/local/bin/arch-setup-signal %U",
            "Steam.desktop": "/usr/local/bin/arch-setup-steam %U",
            "VSCodium.desktop": "/usr/local/bin/code %F",
            "WeChat.desktop": "/usr/local/bin/arch-setup-wechat %U",
        }

        desktop_root = self.project_root / "home_file/all/.local/share/applications"
        for filename, command in expected.items():
            desktop = (desktop_root / filename).read_text()
            self.assertIn(f"Exec={command}", desktop)
            self.assertNotIn("/home/maximilienleclei/cloud/arch_setup", desktop)

    def test_sandboxed_app_cleanup_removes_current_retroarch_entry(self) -> None:
        with TemporaryDirectory() as temp_dir:
            applications_dir = Path(temp_dir) / "usr/share/applications"
            applications_dir.mkdir(parents=True)
            package_entry = applications_dir / "com.libretro.RetroArch.desktop"
            package_entry.write_text("[Desktop Entry]\nName=RetroArch\n")

            with patch.object(
                cleanup,
                "build_path",
                side_effect=lambda path: Path(temp_dir) / path.lstrip("/"),
            ):
                cleanup._remove_sandboxed_apps_dot_desktop_files()

            self.assertFalse(package_entry.exists())

    def test_emulator_homes_do_not_use_the_dropbox_game_tree(self) -> None:
        files = [
            self.project_root / "app/emulator/Cemu.sh",
            self.project_root / "app/emulator/RPCS3.sh",
            self.project_root / "app/emulator/RetroArch.sh",
            self.project_root / "app/emulator/Ryujinx.sh",
            self.project_root / "app/emulator/ShadPS4.sh",
            self.project_root / "step/n_setup_apps.py",
            self.project_root / "step/o_configure_session.py",
        ]

        for path in files:
            content = path.read_text()
            self.assertNotIn("video_game", content)

    def test_emulator_homes_are_persistent_app_directories(self) -> None:
        source = (self.project_root / "step/ne_setup_app_data.py").read_text()

        for emulator in ("Cemu", "RPCS3", "RetroArch", "Ryujinx", "ShadPS4"):
            self.assertIn(f'"{emulator}"', source)

        for name in (
            "Cemu.sh",
            "RPCS3.sh",
            "RetroArch.sh",
            "Ryujinx.sh",
            "ShadPS4.sh",
        ):
            wrapper = (self.project_root / "app/emulator" / name).read_text()
            self.assertIn("/home/max/app/", wrapper)

    def test_dropbox_state_is_native_and_has_no_home_aliases(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            dropbox_home = home / "app/Dropbox"
            dropbox_home.mkdir(parents=True)
            for state_dir in (".dropbox", ".dropbox-dist"):
                (home / state_dir).mkdir()
                (home / state_dir / "marker").write_text(state_dir)
                (dropbox_home / state_dir).mkdir()

            stale_link = home / ".dropbox-dist-old-j0btujkg"
            stale_link.symlink_to("app/Dropbox/.dropbox-dist")
            update_tmp = home / ".dropbox-dist-tmp-example"
            update_tmp.mkdir()
            (update_tmp / "marker").write_text("tmp")

            with patch.object(dropbox, "user_home", return_value=home):
                dropbox._setup_dropbox_state_paths("max")

            for state_dir in (".dropbox", ".dropbox-dist"):
                state_path = home / state_dir
                app_state_path = dropbox_home / state_dir
                self.assertTrue(app_state_path.is_dir())
                self.assertFalse(state_path.exists())
                self.assertFalse(state_path.is_symlink())
                self.assertEqual((app_state_path / "marker").read_text(), state_dir)

            self.assertFalse(stale_link.exists())
            self.assertFalse(stale_link.is_symlink())
            self.assertFalse(update_tmp.exists())
            self.assertEqual(
                (dropbox_home / update_tmp.name / "marker").read_text(), "tmp"
            )

    def test_dropbox_startup_keeps_home_and_startup_links_out_of_user_home(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            legacy_global_wants_path = (
                root / "etc/systemd/user/default.target.wants/dropbox.service"
            )
            legacy_global_wants_path.parent.mkdir(parents=True)
            legacy_global_wants_path.symlink_to("../dropbox.service")
            autostart_path = home / ".config/autostart/dropbox.desktop"
            autostart_path.parent.mkdir(parents=True)
            autostart_path.write_text("legacy")
            user_wants_path = (
                home / ".config/systemd/user/default.target.wants/dropbox.service"
            )
            user_wants_path.parent.mkdir(parents=True)
            user_wants_path.symlink_to("/usr/lib/systemd/user/dropbox.service")

            with (
                patch.object(dropbox, "user_home", return_value=home),
                patch.object(
                    dropbox,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ),
            ):
                dropbox._install_dropbox_wrapper("max")
                dropbox._install_dropbox_browser_wrapper("max")
                dropbox._setup_dropbox_autostart("max")

            wrapper = (root / "usr/local/bin/dropbox").read_text()
            self.assertIn('dropbox_home="/home/max/app/Dropbox"', wrapper)
            self.assertIn('dropbox_entry="$dropbox_home/.dropbox-dist/dropboxd"', wrapper)
            self.assertIn('dropbox_entry="/usr/bin/dropbox"', wrapper)
            self.assertIn("--dev /dev", wrapper)
            self.assertIn('--dev-bind "/dev/dri" "/dev/dri"', wrapper)
            self.assertIn("--tmpfs \"/home/max\"", wrapper)
            self.assertIn(
                '--symlink "$dropbox_home/.dropbox" "/home/max/.dropbox"',
                wrapper,
            )
            self.assertIn(
                "--setenv XDG_CURRENT_DESKTOP X-Generic",
                wrapper,
            )
            self.assertIn('exec bwrap "${bwrap_args[@]}"', wrapper)

            service = (root / "etc/systemd/user/dropbox.service").read_text()
            self.assertIn("Environment=HOME=/home/max/app/Dropbox", service)
            self.assertIn(
                "Environment=XDG_CONFIG_HOME=/home/max/app/Dropbox/.config", service
            )
            self.assertIn(
                "Environment=XDG_CACHE_HOME=/home/max/app/Dropbox/.cache", service
            )
            self.assertIn("Environment=XDG_CURRENT_DESKTOP=X-Generic", service)
            self.assertIn("After=graphical-session.target", service)
            self.assertIn("PartOf=graphical-session.target", service)
            self.assertIn("ExecStart=/usr/local/bin/dropbox", service)
            self.assertIn("KillMode=control-group", service)

            global_wants_path = (
                root
                / "etc/systemd/user/graphical-session.target.wants/dropbox.service"
            )
            self.assertEqual(os.readlink(global_wants_path), "../dropbox.service")
            self.assertFalse(legacy_global_wants_path.exists())
            self.assertFalse(legacy_global_wants_path.is_symlink())
            self.assertFalse(autostart_path.exists())
            self.assertFalse(user_wants_path.exists())
            self.assertFalse(user_wants_path.is_symlink())

            browser_wrapper = (
                root / "usr/local/bin/arch-setup-dropbox-browser"
            ).read_text()
            self.assertIn('export HOME="/home/max"', browser_wrapper)
            self.assertIn('exec /usr/local/bin/brave "$@"', browser_wrapper)

            browser_desktop = (
                home / "app/Dropbox/.local/share/applications/dropbox-brave.desktop"
            ).read_text()
            self.assertIn(
                "Exec=/usr/local/bin/arch-setup-dropbox-browser %U", browser_desktop
            )
            mimeapps = (home / "app/Dropbox/.config/mimeapps.list").read_text()
            self.assertIn(
                "x-scheme-handler/https=dropbox-brave.desktop", mimeapps
            )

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


if __name__ == "__main__":
    unittest.main()
