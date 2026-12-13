import importlib
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from config.apps import app_home_names, app_wrappers
from util.testing import fake_build

wrapper_step = importlib.import_module("build.na_setup_app_wrappers")
app_data = importlib.import_module("build.ne_setup_app_data")
cleanup = importlib.import_module("build.nf_cleanup_app_files")
dot_desktop = importlib.import_module("util.dot_desktop")


class AppSetupPathTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_sandboxed_wrappers_have_stable_install_commands(self) -> None:
        expected = {
            "x86-64-setup-proton-pass": "config/app/Proton Pass/Proton Pass.sh",
            "x86-64-setup-discord": "config/app/Discord/Discord.sh",
            "discord": "config/app/Discord/Discord.sh",
            "x86-64-setup-signal": "config/app/Signal/Signal.sh",
            "signal-desktop": "config/app/Signal/Signal.sh",
            "x86-64-setup-wechat": "config/app/WeChat/WeChat.sh",
            "wechat": "config/app/WeChat/WeChat.sh",
            "x86-64-setup-steam": "config/app/Steam/Steam.sh",
            "x86-64-setup-retroarch": "config/app/RetroArch/RetroArch.sh",
            "x86-64-setup-eden": "config/app/lib/standalone_emulator.sh",
            "x86-64-setup-shadps4": "config/app/lib/standalone_emulator.sh",
            "x86-64-setup-qbittorrent": "config/app/qBittorrent/qBittorrent.sh",
            "x86-64-setup-jellyfin": "config/app/Jellyfin/Jellyfin.sh",
            "x86-64-setup-ludusavi": "config/app/Ludusavi/Ludusavi.sh",
        }

        # Desktop entries, autostart files and other scripts call these
        # command names, so they must not be renamed by accident. New apps
        # do not need to be added here; test/test_registry.py checks them.
        registered = app_wrappers()
        for command, source in expected.items():
            self.assertEqual(registered[command], source)
            self.assertTrue((self.project_root / source).is_file())

    def test_nextcloud_installs_the_shared_portal_url_wrapper(self) -> None:
        with fake_build() as build:
            root = build.root
            wrapper_step.install_app_wrappers()

            expected = (
                self.project_root / "config/app/lib/open_url.sh"
            ).read_text()
            for command in ("nextcloud-open-url", "x86-64-setup-open-url"):
                wrapper = (root / f"usr/local/bin/{command}").read_text()
                self.assertEqual(wrapper, expected)
                self.assertTrue(
                    (root / f"usr/local/bin/{command}").stat().st_mode & 0o111
                )

    def test_desktop_entries_do_not_depend_on_checkout_paths(self) -> None:
        expected = {
            "discord.desktop": "/usr/local/bin/x86-64-setup-discord --url -- %u",
            "Eden.desktop": "/usr/local/bin/x86-64-setup-eden",
            "fortivpn.desktop": "/usr/local/bin/x86-64-setup-fortivpn --connect",
            "ProtonPass.desktop": "/usr/local/bin/x86-64-setup-proton-pass %U",
            "RetroArch.desktop": "/usr/local/bin/x86-64-setup-retroarch",
            "ShadPS4.desktop": "/usr/local/bin/x86-64-setup-shadps4",
            "Signal.desktop": "/usr/local/bin/x86-64-setup-signal %U",
            "Steam.desktop": "/usr/local/bin/x86-64-setup-steam %U",
            "VSCodium.desktop": "/usr/local/bin/code %F",
            "WeChat.desktop": "/usr/local/bin/x86-64-setup-wechat %U",
            "Ludusavi.desktop": "/usr/local/bin/x86-64-setup-ludusavi",
        }

        desktop_root = self.project_root / "config/home/.local/share/applications"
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
                cleanup.remove_sandboxed_apps_dot_desktop_files()

            for filename in package_entries:
                self.assertFalse((applications_dir / filename).exists())

    def test_emulator_homes_do_not_use_the_old_game_tree(self) -> None:
        files = [
            self.project_root / "config/app/lib/standalone_emulator.sh",
            self.project_root / "config/app/RetroArch/RetroArch.sh",
            self.project_root / "build/n_setup_apps.py",
            self.project_root / "build/o_configure_session.py",
        ]

        for path in files:
            content = path.read_text()
            self.assertNotIn("video_game", content)

    def test_emulators_see_the_rom_folders_read_only(self) -> None:
        for launcher in ("config/app/lib/standalone_emulator.sh", "config/app/RetroArch/RetroArch.sh"):
            content = (self.project_root / launcher).read_text()
            self.assertIn('"/home/max/consume/play/digital/content"', content)
            self.assertIn('content_binds+=(--ro-bind "$content_path" "$content_path")', content)
            self.assertIn('"${content_binds[@]}"', content)

    def test_emulator_homes_are_persistent_app_directories(self) -> None:
        for emulator in ("Eden", "Lichii", "RetroArch", "ShadPS4", "SharpEmu"):
            self.assertIn(emulator, app_home_names())

        for launcher in ("config/app/lib/standalone_emulator.sh", "config/app/RetroArch/RetroArch.sh"):
            wrapper = (self.project_root / launcher).read_text()
            self.assertIn("/home/max/app/", wrapper)

    def test_retroarch_rejects_unexpected_config_symlink(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            local = home / "app/RetroArch/.config/retroarch"
            local.parent.mkdir(parents=True)
            local.symlink_to("/elsewhere", target_is_directory=True)
            with patch.object(app_data, "user_home", return_value=home), \
                    patch.object(app_data, "chroot"):
                with self.assertRaises(RuntimeError):
                    app_data.setup_retroarch("max")

    def test_retroarch_links_saves_without_touching_the_mount(self) -> None:
        for old in (
            None,
            "/home/max/consume/play/digital/app/RetroArch",
            # Its places while Proton Drive's folder was ~/cloud/Proton Drive: the links move along.
            "/home/max/cloud/Proton Drive/consume/play/digital/app/RetroArch",
            "/home/max/cloud/Proton Drive/consume/play/digital/self/RetroArch",
        ):
            with self.subTest(old=old), fake_build() as build, patch.object(app_data, "_layout_here", lambda t: True):
                local = build.home() / "app/RetroArch/.config/retroarch"
                local.mkdir(parents=True)
                if old:
                    for name in ("saves", "system/pcsx2/memcards", "system/pcsx2/bios", "system/Cemu"):
                        (local / name).parent.mkdir(parents=True, exist_ok=True)
                        (local / name).symlink_to(f"{old}/{name}")

                app_data.setup_retroarch("max")
                app_data.setup_retroarch("max")

                target = Path("/home/max/consume/play/digital/app/RetroArch")
                for name in ("saves", "config", "shaders", "system/pcsx2/memcards", "system/pcsx2/bios",
                             "system/Cemu", "system/rpcs3", "system/xemu", "system/Xenia-Edge"):
                    self.assertEqual((local / name).readlink(), target / name)
                # A file below the mount point would keep it from mounting.
                self.assertFalse((build.home() / "consume").exists())

    def test_retroarch_draws_with_vulkan_unless_another_driver_was_chosen(self) -> None:
        with fake_build() as build:
            config = build.home() / "app/RetroArch/.config/retroarch/retroarch.cfg"
            app_data.setup_retroarch("max")
            self.assertEqual(config.read_text(), 'video_driver = "vulkan"\n')
            config.write_text('video_driver = "glcore"\nmenu_driver = "ozone"\n')
            app_data.setup_retroarch("max")
            self.assertEqual(config.read_text(), 'video_driver = "glcore"\nmenu_driver = "ozone"\n')

    def test_a_pc_gets_its_own_retroarch_presets_and_only_its_own(self) -> None:
        with fake_build() as build:
            app_data.setup_retroarch_host_presets("macbook")
            installed = build.path(app_data.HOST_PRESETS)
            self.assertIn("crt-guest-advanced-fastest", (installed / "global.slangp").read_text())
            self.assertTrue((installed / "SameBoy/19981021 Game Boy Color.slangp").is_file())
        with fake_build() as build:
            app_data.setup_retroarch_host_presets("deck")
            installed = build.path(app_data.HOST_PRESETS)
            self.assertIn('"hybrid-top"', (installed / "melonDS DS/20041121 Nintendo DS.opt").read_text())
            self.assertIn('"large_screen"', (installed / "Azahar/20110226 Nintendo 3DS.opt").read_text())
        with fake_build() as build:
            app_data.setup_retroarch_host_presets("legion")
            self.assertFalse(build.path(app_data.HOST_PRESETS).exists())

    def test_every_pc_file_replaces_a_shared_one(self) -> None:
        # The launcher binds a PC's file only over a shared one of the same name
        root = Path(__file__).resolve().parents[1]
        shared = root / "config/app/RetroArch/shared"
        for host in sorted((root / "config/host").glob("*/retroarch")):
            for own in sorted(f for f in host.rglob("*") if f.is_file()):
                with self.subTest(file=str(own.relative_to(root))):
                    self.assertTrue((shared / own.relative_to(host)).is_file())

    def test_retroarch_on_the_pcs_loads_the_presets_and_the_shared_system_folder(self) -> None:
        with fake_build() as build:
            app_data.setup_retroarch("max")
            settings = build.read(app_data.PC_SETTINGS).splitlines()
            self.assertIn('video_shader_enable = "true"', settings)
            self.assertIn('system_directory = "/home/max/consume/play/digital/app/RetroArch/system"', settings)
            # Normal speed and the shared saves at every launch, whatever retroarch.cfg was left with
            for line in ('video_vsync = "true"', 'audio_sync = "true"',
                         'savefile_directory = "/home/max/consume/play/digital/app/RetroArch/saves"'):
                self.assertIn(line, settings)

    def test_a_measuring_run_leaves_retroarch_cfg_as_it_was(self) -> None:
        script = (Path(__file__).resolve().parents[1] / "config/app/RetroArch/measure_speed.sh").read_text()
        # RetroArch writes retroarch.cfg on exit: a run's own settings (uncapped, saves to /tmp) must not stay
        self.assertIn('config_save_on_exit = "false"', script)

    def test_retroarch_gets_the_settings_that_keep_save_states_off(self) -> None:
        with fake_build() as build:
            app_data.setup_retroarch("max")
            settings = build.read(app_data.NO_SAVE_STATES)
            # None made or loaded on their own, no rewind, no buttons or menu entries for them
            for line in ('savestate_auto_save = "false"', 'savestate_auto_load = "false"', 'rewind_enable = "false"',
                         'quick_menu_show_save_load_state = "false"', 'input_save_state = "nul"',
                         'input_load_state_btn = "nul"', 'input_rewind_axis = "nul"'):
                self.assertIn(line, settings.splitlines())

    def test_retroarch_gives_ppsspp_its_files_unless_it_has_some(self) -> None:
        with fake_build() as build:
            local = build.home() / "app/RetroArch/.config/retroarch"
            app_data.setup_retroarch("max")
            self.assertEqual((local / "system/PPSSPP").readlink(), Path("/usr/share/ppsspp/assets"))
        with fake_build() as build:
            own = build.home() / "app/RetroArch/.config/retroarch/system/PPSSPP"
            own.mkdir(parents=True)
            app_data.setup_retroarch("max")
            self.assertFalse(own.is_symlink())

    def test_retroarch_keeps_local_saves_aside(self) -> None:
        with fake_build() as build:
            local = build.home() / "app/RetroArch/.config/retroarch"
            (local / "saves").mkdir(parents=True)
            (local / "saves/game.srm").write_text("local save")

            app_data.setup_retroarch("max")

            self.assertTrue((local / "saves").is_symlink())
            kept = local / "saves.local-backup/game.srm"
            self.assertEqual(kept.read_text(), "local save")

    def test_retroarch_rejects_an_unexpected_saves_link(self) -> None:
        with fake_build() as build:
            local = build.home() / "app/RetroArch/.config/retroarch"
            local.mkdir(parents=True)
            (local / "saves").symlink_to("/elsewhere")
            with self.assertRaises(RuntimeError):
                app_data.setup_retroarch("max")

    def test_qbittorrent_state_link_of_before_moves_along(self) -> None:
        for old in ("/home/max/cloud/Proton Drive/consume/app/qBittorrent/legion",
                    "/home/max/cloud/Proton Drive/consume/qBittorrent/legion"):
            with self.subTest(old=old), fake_build() as build, patch.object(app_data, "_layout_here", lambda t: True):
                link = build.home() / "app/qBittorrent/.local/share/qBittorrent/BT_backup"
                link.parent.mkdir(parents=True)
                link.symlink_to(old, target_is_directory=True)
                app_data.setup_qbittorrent("max", "legion")
                self.assertEqual(str(link.readlink()), "/home/max/consume/app/qBittorrent/legion")

    def test_a_link_of_before_stays_while_the_machine_is_on_the_layout_before(self) -> None:
        # ~/app is the running system's too: until its boot moves the layout, the app keeps its files
        old = "/home/max/cloud/Proton Drive/consume/play/digital/app/RetroArch"
        with fake_build() as build, patch.object(app_data, "_layout_here", lambda t: False):
            local = build.home() / "app/RetroArch/.config/retroarch"
            local.mkdir(parents=True)
            for name in ("saves", "states"):
                (local / name).symlink_to(f"{old}/{name}")
            app_data.setup_retroarch("max")
            for name in ("saves", "states"):
                self.assertEqual(str((local / name).readlink()), f"{old}/{name}")

    def test_qbittorrent_state_links_into_proton_drive(self) -> None:
        with fake_build() as build:
            link = build.home() / "app/qBittorrent/.local/share/qBittorrent/BT_backup"

            app_data.setup_qbittorrent("max", "desktop")

            self.assertEqual(
                str(link.readlink()),
                "/home/max/consume/app/qBittorrent/desktop",
            )
            self.assertFalse((build.home() / "consume").exists())
            config = build.home() / "app/qBittorrent/.config/qBittorrent/qBittorrent.conf"
            self.assertIn("/home/max/app/qBittorrent", config.read_text())

    def test_qbittorrent_gets_the_repositorys_column_layout(self) -> None:
        with fake_build() as build:
            app_data.setup_qbittorrent("max", "desktop")

            config = build.home() / "app/qBittorrent/.config/qBittorrent/qBittorrent.conf"
            text = config.read_text()
            self.assertIn("Qt6\\TransferList\\HeaderState=@ByteArray(", text)
            self.assertNotIn(";", text.split("[", 1)[0])  # The layout file's comments stay out

    def test_qbittorrent_keeps_what_it_saved_but_the_build_settings_and_columns_win(self) -> None:
        with fake_build() as build:
            config = build.home() / "app/qBittorrent/.config/qBittorrent/qBittorrent.conf"
            config.parent.mkdir(parents=True)
            config.write_text(
                "[GUI]\nQt6\\TransferList\\HeaderState=@ByteArray(mine)\nStartUpWindowState=Normal\n\n"
                "[MainWindow]\ngeometry=@ByteArray(window)\n\n"
                "[BitTorrent]\nSession\\Port=51413\nSession\\Interface=eth0\n"
            )

            app_data.setup_qbittorrent("max", "desktop")

            text = config.read_text()
            self.assertNotIn("@ByteArray(mine)", text)  # The repository's columns win
            self.assertIn("Qt6\\TransferList\\HeaderState=@ByteArray(\\0", text)
            self.assertIn("geometry=@ByteArray(window)\n", text)
            self.assertIn("Session\\Port=51413\n", text)  # The forwarded port, set at launch
            self.assertIn("StartUpWindowState=Hidden\n", text)
            self.assertIn("Session\\Interface=proton0\n", text)
            self.assertNotIn("eth0", text)

    def test_qbittorrent_only_uses_the_vpn(self) -> None:
        with fake_build() as build:
            app_data.setup_qbittorrent("max", "desktop")

            config = build.home() / "app/qBittorrent/.config/qBittorrent/qBittorrent.conf"
            text = config.read_text()
            bittorrent = text.split("[BitTorrent]\n", 1)[1].split("\n[", 1)[0]
            self.assertIn("Session\\Interface=proton0\n", bittorrent)
            self.assertIn("Session\\InterfaceName=proton0\n", bittorrent)

    def test_qbittorrent_seeds_gently_from_hard_disks(self) -> None:
        with fake_build() as build:
            app_data.setup_qbittorrent("max", "desktop")

            config = build.home() / "app/qBittorrent/.config/qBittorrent/qBittorrent.conf"
            bittorrent = config.read_text().split("[BitTorrent]\n", 1)[1].split("\n[", 1)[0]
            for line in (
                "Session\\QueueingSystemEnabled=true",
                "Session\\MaxActiveUploads=5",
                "Session\\MaxUploads=10",
                "Session\\GlobalUPSpeedLimit=1024",
                "Session\\TempPathEnabled=false",
            ):
                self.assertIn(line + "\n", bittorrent)

    def test_ludusavi_backup_paths_on_the_layout_before_stay_where_its_files_are(self) -> None:
        with fake_build() as build, patch.object(app_data, "_layout_here", lambda t: False):
            app_data.setup_ludusavi("max")
            config = (build.home("max") / "app/Ludusavi/.config/ludusavi/config.yaml").read_text()
            self.assertEqual(config.count("path: /home/max/cloud/Proton Drive/consume/play/digital/app/Ludusavi"), 2)

    def test_ludusavi_backup_paths_are_set_without_losing_settings(self) -> None:
        with fake_build() as build, patch.object(app_data, "_layout_here", lambda t: True):
            app_config = build.home("max") / "app/Ludusavi/.config/ludusavi"
            app_config.mkdir(parents=True)
            (app_config / "config.yaml").write_text(
                "backup:\n"
                "  path: /home/max/ludusavi-backup\n"
                "restore:\n"
                "  path: /home/max/ludusavi-backup\n"
                "marker: existing\n"
            )

            app_data.setup_ludusavi("max")

            config = (app_config / "config.yaml").read_text()
            self.assertIn("marker: existing\n", config)
            self.assertEqual(
                config.count(
                    "path: /home/max/consume/play/digital/app/Ludusavi"
                ),
                2,
            )

    def test_claude_code_settings_are_set_without_losing_its_own(self) -> None:
        with fake_build() as build:
            settings_dir = build.home("max") / "app/Claude Code/.claude"
            settings_dir.mkdir(parents=True)
            (settings_dir / "settings.json").write_text(
                '{"theme": "dark", "modelSettings": {"claude-opus-5-5": {"autoCompactWindow": 400000, "other": 1}}}'
            )

            app_data.setup_claude_code_settings("max")

            settings = json.loads((settings_dir / "settings.json").read_text())
            self.assertEqual(settings["theme"], "dark")
            self.assertEqual(
                settings["modelSettings"]["claude-opus-5-5"], {"autoCompactWindow": 1000000, "other": 1}
            )

    def test_claude_code_settings_are_made_when_missing(self) -> None:
        with fake_build() as build:
            app_data.setup_claude_code_settings("max")

            settings = build.home("max") / "app/Claude Code/.claude/settings.json"
            self.assertIn('"autoCompactWindow": 1000000', settings.read_text())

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
                app_data.setup_sandboxed_qt_dark_theme("max")

            for app in (
                "FortiGate VPN",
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
                "'/home/max/app/FortiGate VPN/.config/kdeglobals' "
                "/home/max/app/Nextcloud/.config/kdeglobals "
                "/home/max/app/qBittorrent/.config/kdeglobals "
                "/home/max/app/Signal/.config/kdeglobals "
                "/home/max/app/Steam/.config/kdeglobals "
                "/home/max/app/WeChat/.config/kdeglobals"
            )


if __name__ == "__main__":
    unittest.main()
