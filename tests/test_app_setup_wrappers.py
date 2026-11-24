import importlib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from config.apps import app_wrappers as registered_wrappers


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
            # Cemu, RPCS3, Ryujinx and ShadPS4 share app/Emulator.sh.
            "Emulator": 'app_home="/home/max/app/$app_name"',
            "RetroArch": 'app_home="/home/max/app/RetroArch"',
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

    def test_proton_sees_only_its_home_and_the_game_folder(self) -> None:
        wrapper = (self.project_root / "app/Proton.sh").read_text()
        self.assertIn('app_home="/home/max/app/Proton"', wrapper)
        self.assertIn("--ro-bind / /", wrapper)
        self.assertIn("--tmpfs /home", wrapper)
        self.assertIn('--bind "$app_home" "$app_home"', wrapper)
        self.assertIn('--bind "$game_dir" "$game_dir"', wrapper)
        self.assertIn("--cap-drop ALL", wrapper)
        self.assertNotIn("--bind / /", wrapper)
        # umu's runtime and every XDG folder stay in app_home, whatever the caller's XDG_*.
        for var, sub in (("DATA", ".local/share"), ("CONFIG", ".config"),
                         ("CACHE", ".cache"), ("STATE", ".local/state")):
            self.assertIn(f'--setenv XDG_{var}_HOME "$app_home/{sub}"', wrapper)
        # X11's MIT-SHM needs the host's System V shared memory.
        self.assertNotIn("  --unshare-ipc", wrapper)
        # The game folder can never be the whole home or Proton's own folder.
        self.assertIn("/ | /home | /home/max | /home/max/app | /home/max/app/*)", wrapper)

    def test_proton_is_offline_unless_started_as_online(self) -> None:
        wrapper = (self.project_root / "app/Proton.sh").read_text()
        self.assertIn("x86-64-setup-umu)          network_args=(--unshare-net) ;;", wrapper)
        self.assertIn("x86-64-setup-umu-online)   network_args=() ;;", wrapper)
        self.assertIn("x86-64-setup-proton-steam) network_args=(); steam=1 ;;", wrapper)
        self.assertIn('"${network_args[@]}"', wrapper)
        self.assertEqual(
            {c: s for c, s in registered_wrappers().items() if s == "app/Proton.sh"},
            {"x86-64-setup-umu": "app/Proton.sh", "x86-64-setup-umu-online": "app/Proton.sh",
             "x86-64-setup-proton-steam": "app/Proton.sh"},
        )

    def test_proton_shares_steam_only_when_started_for_it(self) -> None:
        wrapper = (self.project_root / "app/Proton.sh").read_text()
        # By default: private shared memory and process list, through umu
        self.assertIn("isolation_args=(--tmpfs /dev/shm --unshare-pid)", wrapper)
        self.assertIn("runner=(/usr/bin/umu-run)", wrapper)
        # For Steam: its files read-only, its ~/.steam, the real /dev/shm, Proton directly
        self.assertIn('--ro-bind "$steam_home/.local/share/Steam" /home/max/.local/share/Steam', wrapper)
        self.assertIn('--bind "$steam_home/.steam" "$app_home/.steam"', wrapper)
        self.assertIn("isolation_args=(--bind /dev/shm /dev/shm)", wrapper)
        self.assertIn('-- "${runner[@]}" "$@"', wrapper)
        # Without Steam: Steam's save folder (userdata) only, read-write
        self.assertIn('steam_userdata="/home/max/app/Steam/.local/share/Steam/userdata"', wrapper)
        self.assertIn('steam_binds=(--bind "$steam_userdata" "$steam_userdata")', wrapper)

    def test_retroarch_binds_shared_dropbox_data(self) -> None:
        wrapper = (self.project_root / "app/RetroArch.sh").read_text()

        self.assertIn(
            'retroarch_data="/home/max/cloud/Proton Drive/consume/play/digital/self/RetroArch"',
            wrapper,
        )
        self.assertIn('"/home/max/cloud/Proton Drive/consume/play/digital/content"', wrapper)
        self.assertIn('"/home/max/mnt/SD_512GB"', wrapper)
        self.assertIn(
            'retroarch_launch_config="$retroarch_data/retroarch-launch.cfg"',
            wrapper,
        )
        self.assertIn('for shared_dir in saves states; do', wrapper)
        self.assertIn(
            'data_binds+=(--bind "$retroarch_data/$shared_dir" "$retroarch_data/$shared_dir")',
            wrapper,
        )
        self.assertNotIn('--bind "$retroarch_data" "$retroarch_data"', wrapper)
        self.assertIn('"${data_binds[@]}"', wrapper)
        self.assertIn('content_binds+=(--ro-bind "$content_path" "$content_path")', wrapper)
        self.assertIn('"${content_binds[@]}"', wrapper)
        self.assertIn('WAYLAND_DISPLAY "__retroarch_x11_only__"', wrapper)
        self.assertIn('XDG_SESSION_TYPE "x11"', wrapper)
        self.assertIn('QT_QPA_PLATFORM "xcb"', wrapper)
        self.assertIn('for nvidia_device in /dev/nvidia*', wrapper)
        self.assertIn(
            'vulkan_env+=(--setenv VK_ICD_FILENAMES /usr/share/vulkan/icd.d/nvidia_icd.json)',
            wrapper,
        )
        self.assertIn('retroarch_args+=(--appendconfig="$retroarch_launch_config")', wrapper)
        self.assertIn('"${retroarch_args[@]}" "$@"', wrapper)

    def test_vscodium_can_write_real_home_but_not_system_paths(self) -> None:
        wrapper = (self.project_root / "app/VSCodium.sh").read_text()

        self.assertIn('codium_runtime_dir="$codium_home/.runtime"', wrapper)
        self.assertIn('mkdir -p "$codium_runtime_dir"', wrapper)
        self.assertIn('chmod 700 "$codium_runtime_dir"', wrapper)
        self.assertIn('--setenv XDG_RUNTIME_DIR "$codium_runtime_dir"', wrapper)
        self.assertIn(
            '--ro-bind "$XDG_RUNTIME_DIR/bus" "$codium_runtime_dir/bus"',
            wrapper,
        )
        self.assertIn(
            '--ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" '
            '"$codium_runtime_dir/$WAYLAND_DISPLAY"',
            wrapper,
        )
        self.assertIn("--ro-bind / /", wrapper)
        self.assertIn('--bind "$real_home" "$real_home"', wrapper)
        self.assertIn("--dev /dev", wrapper)
        self.assertIn("--tmpfs /tmp", wrapper)
        self.assertNotIn("--unshare-net", wrapper)
        self.assertIn("--cap-drop ALL", wrapper)
        self.assertNotIn("--die-with-parent", wrapper)
        self.assertNotIn("--dev-bind / /", wrapper)

    def test_ludusavi_uses_private_home_and_explicit_save_roots(self) -> None:
        wrapper = (self.project_root / "app/Ludusavi.sh").read_text()

        self.assertIn("--ro-bind / /", wrapper)
        self.assertIn('ludusavi_home="/home/max/app/Ludusavi"', wrapper)
        self.assertIn(
            'backup_path="/home/max/cloud/Proton Drive/consume/play/digital/self/Ludusavi"',
            wrapper,
        )
        self.assertIn('--tmpfs /home', wrapper)
        self.assertIn('--bind "$ludusavi_home/.config" "$sandbox_home/.config"', wrapper)
        self.assertIn('--bind "$ludusavi_home/.local" "$sandbox_home/.local"', wrapper)
        self.assertIn('--bind "$ludusavi_home/.cache" "$sandbox_home/.cache"', wrapper)
        self.assertIn('--bind "$backup_path" "$backup_path"', wrapper)
        self.assertNotIn("RetroArch", wrapper)
        self.assertIn('--bind "$path" "$path"', wrapper)
        self.assertNotIn('--bind "$real_home" "$real_home"', wrapper)
        self.assertIn("--setenv HOME \"$sandbox_home\"", wrapper)
        self.assertIn(
            '--setenv XDG_CONFIG_HOME "$sandbox_home/.config"',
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
        for setting in (
            "Session\\\\Preallocation=true",
            "Session\\\\QueueingSystemEnabled=false",
            "[Toolbar]",
            "textPosition=0",
        ):
            self.assertIn(setting, source)
        for setting in (
            "Session\\\\CheckingMemUsageSize=16",
            "Session\\\\MaxActiveCheckingTorrents=1",
            "Session\\\\DiskIOType=4",
            "Session\\\\DiskIOReadMode=1",
            "Session\\\\DiskIOWriteMode=1",
            "Session\\\\DiskQueueSize=268435456",
            "Session\\\\FilePoolSize=256",
            "Session\\\\MaxOutstandingBlockRequests=200",
            "Session\\\\MaxActiveDownloads=8",
            "Session\\\\MaxActiveUploads=-1",
            "Session\\\\MaxActiveTorrents=-1",
            "Session\\\\RequestQueueSize=100",
            "Session\\\\QueueingSystemEnabled=true",
            "Session\\\\DiskIOReadMode=0",
            "Session\\\\DiskIOWriteMode=0",
            "Session\\\\MaxConnections=",
            "Session\\\\MaxConnectionsPerTorrent=",
        ):
            self.assertNotIn(setting, source)
        self.assertIn("General\\\\SystrayEnabled=true", source)
        self.assertIn("General\\\\StartMinimized=true", source)
        self.assertIn("WebUI\\\\Enabled=false", source)
        self.assertNotIn("_setup_qbittorrent_service", source)
        self.assertEqual(
            registered_wrappers()["x86-64-setup-qbittorrent"], "app/qBittorrent.sh"
        )

        wrapper = (self.project_root / "app/qBittorrent.sh").read_text()
        self.assertIn("    bwrap \\", wrapper)
        self.assertIn("exec /usr/bin/systemd-run", wrapper)
        self.assertIn("--scope", wrapper)
        self.assertIn("--collect", wrapper)
        self.assertNotIn("--property=MemoryHigh=", wrapper)
        self.assertIn("--property=MemoryMax=24G", wrapper)
        self.assertIn("--property=MemorySwapMax=4G", wrapper)
        self.assertIn("--property=OOMPolicy=stop", wrapper)
        restart_dropin = (
            self.project_root
            / "home_file/all/.config/systemd/user/"
            "app-qBittorrent@autostart.service.d/override.conf"
        ).read_text()
        self.assertIn("Restart=on-failure", restart_dropin)
        self.assertIn("RestartSec=10s", restart_dropin)
        self.assertIn("RestartForceExitStatus=SIGTERM", restart_dropin)
        self.assertIn('qbit_home="/home/max/app/qBittorrent"', wrapper)
        self.assertIn('--bind "$qbit_home" "$qbit_home"', wrapper)
        self.assertIn('--setenv HOME "$qbit_home"', wrapper)
        self.assertIn('--setenv XDG_CONFIG_HOME "$qbit_home/.config"', wrapper)
        self.assertIn('--setenv XDG_DATA_HOME "$qbit_home/.local/share"', wrapper)
        self.assertIn('qbit_lockfile="$qbit_config/lockfile"', wrapper)
        self.assertIn(
            'if [ -e "$qbit_lockfile" ] && ! fuser -s "$qbit_lockfile"',
            wrapper,
        )
        self.assertIn(
            'qbit_synced_root="/home/max/cloud/Proton Drive/consume/qBittorrent"',
            wrapper,
        )
        self.assertIn('qbit_machine="$(< /etc/hostname)"', wrapper)
        self.assertIn('qbit_synced_state="$qbit_synced_root/$qbit_machine"', wrapper)
        self.assertIn(
            'sandbox_require_proton_drive "qBittorrent"',
            wrapper,
        )
        self.assertIn(
            '--bind "$qbit_synced_state" "$qbit_synced_state"',
            wrapper,
        )
        self.assertIn(
            '--dir "$qbit_synced_root"',
            wrapper,
        )
        self.assertIn('--dir "$qbit_synced_state"', wrapper)
        self.assertNotIn('/home/max/.config/qBittorrent', wrapper)
        self.assertNotIn('/home/max/.local/share/qBittorrent', wrapper)
        self.assertNotIn("qbit_torrent_watch", wrapper)
        self.assertNotIn("qbit_torrent_listen", wrapper)
        self.assertNotIn("qbit_torrent_play", wrapper)
        self.assertNotIn("/home/max/cloud/Proton Drive/consume/watch/torrent", wrapper)
        self.assertNotIn("/home/max/cloud/Proton Drive/consume/listen/torrent", wrapper)
        self.assertNotIn("/home/max/cloud/Proton Drive/consume/play/digital/torrent", wrapper)
        self.assertIn(
            'content_rw_binds+=(--bind "$path" "$path")',
            wrapper,
        )
        self.assertIn("qbit_persist_rw_mounts=()", wrapper)
        self.assertIn(
            'qbit_persist_rw_mounts+=("/persist$path")',
            wrapper,
        )
        self.assertIn(
            'for path in "${qbit_rw_mounts[@]}" "${qbit_persist_rw_mounts[@]}"; do',
            wrapper,
        )
        self.assertIn(
            'persist_content_dirs+=(--dir "$path")',
            wrapper,
        )
        self.assertIn('"${persist_content_dirs[@]}"', wrapper)
        for path in (
            "/home/max/consume#play#digital#content#19851120 Windows",
            "/home/max/mnt/SATA_HDD_8000GB",
            "/home/max/mnt/NVMe_SSD_1000GB",
            "/home/max/mnt/SATA_SSD_240GB",
            "/home/max/mnt/SATA_SSD_480GB",
            "/home/max/mnt/SD_512GB",
            "/home/max/mnt/USB_HDD_2000GB",
        ):
            with self.subTest(path=f"/persist{path}"):
                self.assertIn(f'"{path}"', wrapper)
        for path in (
            "/home/max/mnt/SATA_HDD_8000GB/watch#content",
            "/home/max/mnt/SATA_HDD_8000GB/play#digital#content",
        ):
            with self.subTest(removed_path=path):
                self.assertNotIn(path, wrapper)
        self.assertIn('home_binds+=(', wrapper)
        self.assertIn('"${content_rw_binds[@]}"', wrapper)
        self.assertNotIn("watch-content", wrapper)
        self.assertIn("--cap-drop ALL", wrapper)
        self.assertIn("--unshare-pid", wrapper)
        self.assertNotIn("--unshare-net", wrapper)

    def test_kdeconnect_gui_and_daemon_use_the_private_app_home(self) -> None:
        gui_wrapper = (self.project_root / "app/KDEConnect.sh").read_text()
        daemon_wrapper = (
            self.project_root / "app/KDEConnectDaemon.sh"
        ).read_text()

        self.assertIn('kdeconnect_home="/home/max/app/KDEConnect"', gui_wrapper)
        self.assertIn('--tmpfs /home', gui_wrapper)
        self.assertIn('--bind "$kdeconnect_home" "$sandbox_home"', gui_wrapper)
        self.assertNotIn('/home/max/.config/kdeconnect', gui_wrapper)
        self.assertNotIn('/home/max/.local/share/kdeconnect', gui_wrapper)

        for setting in (
            'HOME="$kdeconnect_home"',
            'XDG_CONFIG_HOME="$kdeconnect_home/.config"',
            'XDG_DATA_HOME="$kdeconnect_home/.local/share"',
            'XDG_STATE_HOME="$kdeconnect_home/.local/state"',
            'XDG_CACHE_HOME="$kdeconnect_home/.cache"',
        ):
            self.assertIn(setting, daemon_wrapper)
        self.assertIn('/usr/bin/kdeconnectd', daemon_wrapper)

    def test_claude_uses_only_app_local_xdg_directories(self) -> None:
        wrapper = (self.project_root / "app/claude.sh").read_text()

        for setting in (
            'CLAUDE_XDG_CONFIG_HOME="$CLAUDE_HOME/.config"',
            'CLAUDE_XDG_DATA_HOME="$CLAUDE_HOME/.local/share"',
            'CLAUDE_XDG_STATE_HOME="$CLAUDE_HOME/.local/state"',
            'CLAUDE_XDG_CACHE_HOME="$CLAUDE_HOME/.cache"',
            'XDG_CONFIG_HOME="$CLAUDE_XDG_CONFIG_HOME"',
            'XDG_DATA_HOME="$CLAUDE_XDG_DATA_HOME"',
            'XDG_STATE_HOME="$CLAUDE_XDG_STATE_HOME"',
            'XDG_CACHE_HOME="$CLAUDE_XDG_CACHE_HOME"',
        ):
            self.assertIn(setting, wrapper)
        self.assertIn('BROWSER=/usr/local/bin/x86-64-setup-claude-browser', wrapper)
        self.assertNotIn('HOST_XDG_CONFIG_HOME', wrapper)
        self.assertNotIn('HOST_XDG_DATA_HOME', wrapper)

    def test_generated_services_use_installed_wrappers(self) -> None:
        source = (self.project_root / "step/nb_setup_app_services.py").read_text()
        self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-jellyfin", source)
        self.assertNotIn("/home/{username}/cloud/arch_setup/app/", source)

    def test_jellyfin_exposes_watch_content_read_write(self) -> None:
        wrapper = (self.project_root / "app/Jellyfin.sh").read_text()

        self.assertIn(
            'media_path="/home/max/mnt/SATA_HDD_8000GB/watch#content"',
            wrapper,
        )
        self.assertIn('if [ -d "$media_path" ]; then', wrapper)
        self.assertIn(
            'storage_binds+=(--mount "type=bind,src=$media_path,dst=$media_path,rw")',
            wrapper,
        )
        self.assertNotIn("watch-content; do", wrapper)
        self.assertNotIn("/home/max/mnt/*/watch-content", wrapper)
        self.assertNotIn("watch-content", wrapper)

    def test_apollo_uses_host_kms_and_sandboxed_helpers(self) -> None:
        wrapper = (self.project_root / "app/Apollo.sh").read_text()

        self.assertIn('export XDG_CONFIG_HOME="$apollo_home/.config"', wrapper)
        self.assertIn(
            'ln -sfn /usr/local/bin/x86-64-setup-steam "$apollo_bin/steam"',
            wrapper,
        )
        self.assertIn(
            'ln -sfn /usr/local/bin/x86-64-setup-open-url "$apollo_bin/xdg-open"',
            wrapper,
        )
        self.assertIn("capture_args=(capture=kms)", wrapper)
        self.assertIn(
            'capture_args+=(output_name="$APOLLO_OUTPUT_NAME")', wrapper
        )
        self.assertIn(
            'exec "$apollo_binary" "${capture_args[@]}" "$@"', wrapper
        )
        self.assertIn('apollo_binary="$(readlink -f /usr/bin/apollo', wrapper)
        self.assertNotIn("bwrap", wrapper)
        self.assertNotIn("capture=x11", wrapper)

    def test_apollo_service_dropin_uses_the_installed_wrapper(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            legacy_dropin = (
                root / "etc/systemd/user/apollo.service.d/10-bwrap.conf"
            )
            legacy_dropin.parent.mkdir(parents=True)
            legacy_dropin.write_text("legacy\n")
            with patch.object(
                app_services,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ), patch.object(app_services, "user_home", return_value=home):
                app_services.install_apollo_service("max", "2")

            dropin = (
                root / "etc/systemd/user/apollo.service.d/10-kms.conf"
            ).read_text()
            self.assertFalse(legacy_dropin.exists())
            self.assertIn("ExecStart=\n", dropin)
            self.assertIn("Environment=APOLLO_OUTPUT_NAME=2\n", dropin)
            self.assertIn(
                "ExecStart=/usr/bin/newgrp input -c /usr/local/bin/x86-64-setup-apollo",
                dropin,
            )
            self.assertIn("cap_sys_admin", dropin)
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
