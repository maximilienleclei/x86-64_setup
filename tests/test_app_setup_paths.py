import importlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


app_wrappers = importlib.import_module("step.na_setup_app_wrappers")
app_data = importlib.import_module("step.ne_setup_app_data")
dropbox = importlib.import_module("step.nd_setup_dropbox")
cleanup = importlib.import_module("step.nf_cleanup_app_files")
dot_desktop = importlib.import_module("util.dot_desktop")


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
            "arch-setup-kdeconnectd": "app/KDEConnectDaemon.sh",
            "arch-setup-steam": "app/Steam.sh",
            "arch-setup-cemu": "app/Cemu.sh",
            "arch-setup-rpcs3": "app/RPCS3.sh",
            "arch-setup-retroarch": "app/RetroArch.sh",
            "arch-setup-ryujinx": "app/Ryujinx.sh",
            "arch-setup-shadps4": "app/ShadPS4.sh",
            "arch-setup-qbittorrent": "app/qBittorrent.sh",
            "arch-setup-jellyfin": "app/Jellyfin.sh",
            "arch-setup-apollo": "app/Apollo.sh",
            "arch-setup-moonlight": "app/Moonlight.sh",
            "moonlight": "app/Moonlight.sh",
            "arch-setup-ludusavi": "app/Ludusavi.sh",
        }

        self.assertEqual(set(app_wrappers._SANDBOXED_APP_WRAPPERS), set(expected))
        for command, source in expected.items():
            self.assertEqual(app_wrappers._SANDBOXED_APP_WRAPPERS[command], source)
            self.assertTrue((self.project_root / source).is_file())

    def test_cemu_bin_uses_its_installed_binary_name(self) -> None:
        wrapper = (self.project_root / "app/Cemu.sh").read_text()

        self.assertEqual(dot_desktop.DESKTOP_PACKAGE_MAP["Cemu"], "cemu-bin")
        self.assertIn("-- /usr/bin/cemu", wrapper)
        self.assertNotIn("/usr/bin/Cemu", wrapper)

    def test_nextcloud_installs_the_shared_portal_url_wrapper_for_apollo(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                app_wrappers,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                app_wrappers._install_nextcloud_wrapper()

            expected = (
                self.project_root / "app/NextcloudOpenURL.sh"
            ).read_text()
            for command in ("nextcloud-open-url", "arch-setup-open-url"):
                wrapper = (root / f"usr/local/bin/{command}").read_text()
                self.assertEqual(wrapper, expected)
                self.assertTrue(
                    (root / f"usr/local/bin/{command}").stat().st_mode & 0o111
                )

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
            "Apollo.desktop": "/usr/bin/systemctl --user start --no-block apollo.service",
            "Moonlight.desktop": "/usr/local/bin/arch-setup-moonlight",
            "Ludusavi.desktop": "/usr/local/bin/arch-setup-ludusavi",
        }

        desktop_root = self.project_root / "home_file/all/.local/share/applications"
        for filename, command in expected.items():
            desktop = (desktop_root / filename).read_text()
            self.assertIn(f"Exec={command}", desktop)
            self.assertNotIn("/home/maximilienleclei/cloud/arch_setup", desktop)

    def test_sandboxed_app_cleanup_removes_vendor_entries(self) -> None:
        with TemporaryDirectory() as temp_dir:
            applications_dir = Path(temp_dir) / "usr/share/applications"
            applications_dir.mkdir(parents=True)
            package_entries = {
                "com.libretro.RetroArch.desktop": "RetroArch",
                "com.mtkennerly.ludusavi.desktop": "Ludusavi",
                "info.cemu.Cemu.desktop": "Cemu",
                "com.moonlight_stream.Moonlight.desktop": "Moonlight",
            }
            for filename, name in package_entries.items():
                (applications_dir / filename).write_text(
                    f"[Desktop Entry]\nName={name}\n"
                )

            with patch.object(
                cleanup,
                "build_path",
                side_effect=lambda path: Path(temp_dir) / path.lstrip("/"),
            ):
                cleanup._remove_sandboxed_apps_dot_desktop_files()

            for filename in package_entries:
                self.assertFalse((applications_dir / filename).exists())

    def test_emulator_homes_do_not_use_the_dropbox_game_tree(self) -> None:
        files = [
            self.project_root / "app/Cemu.sh",
            self.project_root / "app/RPCS3.sh",
            self.project_root / "app/RetroArch.sh",
            self.project_root / "app/Ryujinx.sh",
            self.project_root / "app/ShadPS4.sh",
            self.project_root / "step/n_setup_apps.py",
            self.project_root / "step/o_configure_session.py",
        ]

        for path in files:
            content = path.read_text()
            self.assertNotIn("video_game", content)

    def test_emulators_see_the_rom_folders_read_only(self) -> None:
        for name in ("Cemu", "RPCS3", "RetroArch", "Ryujinx", "ShadPS4"):
            content = (self.project_root / f"app/{name}.sh").read_text()
            self.assertIn('"/home/max/mnt/SD_512GB"', content)
            self.assertIn('"/home/max/cloud/Dropbox/consume/play/digital/content"', content)
            self.assertIn('content_binds+=(--ro-bind "$content_path" "$content_path")', content)
            self.assertIn('"${content_binds[@]}"', content)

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
            wrapper = (self.project_root / "app" / name).read_text()
            self.assertIn("/home/max/app/", wrapper)

    def test_retroarch_links_only_saves_and_states_to_dropbox(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"

            with patch.object(app_data, "user_home", return_value=home), \
                    patch.object(app_data, "chroot") as chroot:
                app_data._setup_retroarch("max")

            local = home / "app/RetroArch/.config/retroarch"
            target = Path("/home/max/cloud/Dropbox/consume/play/digital/self/RetroArch")
            self.assertTrue(local.is_dir())
            self.assertFalse(local.is_symlink())
            for name in ("saves", "states"):
                self.assertEqual((local / name).readlink(), target / name)
                self.assertTrue((home / app_data._RETROARCH_DATA_RELATIVE_PATH / name).is_dir())
            self.assertEqual(sorted(p.name for p in local.iterdir()), ["saves", "states"])
            chroot.assert_called_once_with(
                "chown -R max:max /home/max/app/RetroArch/.config/retroarch"
            )

    def test_retroarch_migrates_whole_dir_symlink_to_local_config(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            local = home / "app/RetroArch/.config/retroarch"
            shared = home / app_data._RETROARCH_DATA_RELATIVE_PATH
            (shared / "saves").mkdir(parents=True)
            (shared / "playlists").mkdir()
            (shared / "retroarch.cfg").write_text("shared settings")
            (shared / "playlists/a.lpl").write_text("playlist")
            (shared / "saves/game.srm").write_text("save")
            local.parent.mkdir(parents=True)
            local.symlink_to(
                Path("/home/max") / app_data._RETROARCH_DATA_RELATIVE_PATH,
                target_is_directory=True,
            )

            with patch.object(app_data, "user_home", return_value=home), \
                    patch.object(app_data, "chroot"):
                app_data._setup_retroarch("max")
                app_data._setup_retroarch("max")

            self.assertFalse(local.is_symlink())
            self.assertEqual((local / "retroarch.cfg").read_text(), "shared settings")
            self.assertEqual((local / "playlists/a.lpl").read_text(), "playlist")
            self.assertTrue((local / "saves").is_symlink())
            self.assertTrue((local / "states").is_symlink())
            self.assertEqual((shared / "saves/game.srm").read_text(), "save")

    def test_retroarch_rejects_unexpected_config_symlink(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            local = home / "app/RetroArch/.config/retroarch"
            local.parent.mkdir(parents=True)
            local.symlink_to("/elsewhere", target_is_directory=True)
            with patch.object(app_data, "user_home", return_value=home), \
                    patch.object(app_data, "chroot"):
                with self.assertRaises(RuntimeError):
                    app_data._setup_retroarch("max")

    def test_retroarch_merges_local_saves_and_keeps_backup(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            local = home / "app/RetroArch/.config/retroarch"
            shared = home / app_data._RETROARCH_DATA_RELATIVE_PATH
            (local / "saves").mkdir(parents=True)
            (shared / "saves").mkdir(parents=True)
            (local / "retroarch.cfg").write_text("local settings")
            (local / "saves/game.srm").write_text("local save")
            (local / "saves/conflict.srm").write_text("old save")
            (shared / "saves/conflict.srm").write_text("shared save")

            with patch.object(app_data, "user_home", return_value=home), \
                    patch.object(app_data, "chroot"):
                app_data._setup_retroarch("max")
                app_data._setup_retroarch("max")

            self.assertFalse(local.is_symlink())
            self.assertEqual((local / "retroarch.cfg").read_text(), "local settings")
            self.assertFalse((shared / "retroarch.cfg").exists())
            self.assertTrue((local / "saves").is_symlink())
            self.assertEqual((shared / "saves/game.srm").read_text(), "local save")
            self.assertEqual((shared / "saves/conflict.srm").read_text(), "shared save")
            backup = local / "saves.local-backup"
            self.assertEqual((backup / "conflict.srm").read_text(), "old save")

    def test_apollo_state_is_migrated_into_its_persistent_app_home(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            legacy_config = home / ".config/sunshine"
            legacy_config.mkdir(parents=True)
            (legacy_config / "sunshine.conf").write_text("marker")
            app_home = home / "app/Apollo"

            with (
                patch.object(app_data, "user_home", return_value=home),
                patch.object(app_data, "chroot") as chroot,
            ):
                app_data._setup_apollo("max")

            app_config = app_home / ".config/sunshine"
            self.assertEqual((app_config / "sunshine.conf").read_text(), "marker")
            self.assertFalse(legacy_config.exists())
            chroot.assert_any_call("usermod --append --groups input max")
            chroot.assert_any_call("chown -R max:max /home/max/app/Apollo")

    def test_ludusavi_config_is_moved_into_its_persistent_app_home(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            legacy_config = home / ".config/ludusavi"
            legacy_config.mkdir(parents=True)
            (legacy_config / "config.yaml").write_text(
                "backup:\n"
                "  path: /home/max/ludusavi-backup\n"
                "restore:\n"
                "  path: /home/max/ludusavi-backup\n"
                "marker: legacy\n"
            )

            with patch.object(app_data, "user_home", return_value=home):
                app_data._setup_ludusavi("max")

            app_config = home / "app/Ludusavi/.config/ludusavi"
            self.assertFalse(legacy_config.exists())
            config = (app_config / "config.yaml").read_text()
            self.assertIn("marker: legacy\n", config)
            self.assertEqual(
                config.count(
                    "path: /home/max/cloud/Dropbox/consume/play/digital/self/Ludusavi"
                ),
                2,
            )

    def test_qbittorrent_state_is_linked_to_its_machine_dropbox_state(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            legacy_config = home / ".config/qBittorrent"
            legacy_data = home / ".local/share/qBittorrent"
            legacy_config.mkdir(parents=True)
            (legacy_data / "BT_backup").mkdir(parents=True)
            (legacy_config / "legacy.conf").write_text("config")
            (legacy_data / "BT_backup/legacy.fastresume").write_text("data")

            with (
                patch.object(app_data, "user_home", return_value=home),
                patch.object(app_data, "chroot"),
            ):
                app_data._setup_qbittorrent("max", "desktop")

            app_home = home / "app/qBittorrent"
            dropbox_state = home / "cloud/Dropbox/consume/qBittorrent"
            self.assertFalse(legacy_config.exists())
            self.assertFalse(legacy_data.exists())
            self.assertFalse((app_home / ".config/qBittorrent").is_symlink())
            self.assertEqual(
                (app_home / ".config/qBittorrent/legacy.conf").read_text(),
                "config",
            )
            self.assertEqual(
                (
                    app_home
                    / ".local/share/qBittorrent/BT_backup/legacy.fastresume"
                ).read_text(),
                "data",
            )
            self.assertTrue(
                (app_home / ".local/share/qBittorrent/BT_backup").is_symlink()
            )
            self.assertTrue((dropbox_state / "desktop/legacy.fastresume").exists())
            self.assertFalse((dropbox_state / "config").exists())
            self.assertFalse((dropbox_state / "BT_backup").exists())
            config = (app_home / ".config/qBittorrent/qBittorrent.conf").read_text()
            self.assertIn(
                "FileLogger\\Path=/home/max/app/qBittorrent/.local/share/"
                "qBittorrent/logs",
                config,
            )

    def test_sandboxed_qt_apps_get_breeze_dark_kdeglobals(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            color_scheme = root / "usr/share/color-schemes/BreezeDark.colors"
            color_scheme.parent.mkdir(parents=True)
            color_scheme.write_text("[Colors:Window]\nBackgroundNormal=30,30,30\n")

            with (
                patch.object(app_data, "user_home", return_value=home),
                patch.object(
                    app_data,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ),
                patch.object(app_data, "chroot") as chroot,
            ):
                app_data._setup_sandboxed_qt_dark_theme("max")

            for app in (
                "KDEConnect",
                "Nextcloud",
                "qBittorrent",
                "Signal",
                "Steam",
                "WeChat",
            ):
                config = (home / f"app/{app}/.config/kdeglobals").read_text()
                self.assertIn("ColorScheme=BreezeDark", config)
                self.assertIn("LookAndFeelPackage=org.kde.breezedark.desktop", config)

            chroot.assert_called_once_with(
                "chown max:max "
                "/home/max/app/KDEConnect/.config/kdeglobals "
                "/home/max/app/Nextcloud/.config/kdeglobals "
                "/home/max/app/qBittorrent/.config/kdeglobals "
                "/home/max/app/Signal/.config/kdeglobals "
                "/home/max/app/Steam/.config/kdeglobals "
                "/home/max/app/WeChat/.config/kdeglobals"
            )

    def test_kdeconnect_state_is_moved_into_its_persistent_app_home(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            legacy_config = home / ".config/kdeconnect"
            legacy_config.mkdir(parents=True)
            (legacy_config / "certificate.pem").write_text("certificate")

            with patch.object(app_data, "user_home", return_value=home):
                app_data._setup_kdeconnect("max")

            target = home / "app/KDEConnect/.config/kdeconnect"
            self.assertFalse(legacy_config.exists())
            self.assertEqual(
                (target / "certificate.pem").read_text(),
                "certificate",
            )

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


if __name__ == "__main__":
    unittest.main()
