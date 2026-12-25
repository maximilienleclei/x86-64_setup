import importlib
import unittest
from pathlib import Path

from config.apps import app_wrappers as registered_wrappers


app_data = importlib.import_module("build.ne_setup_app_data")
app_services = importlib.import_module("build.nb_setup_app_services")
app_wrappers = importlib.import_module("build.na_setup_app_wrappers")


class AppSetupWrapperTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def test_brave_does_not_bind_proc_mounts_symlink(self) -> None:
        wrapper = (self.project_root / "config/app/Brave/Brave.sh").read_text()
        self.assertNotIn('proc_dir/mounts" /proc/mounts', wrapper)

    def test_brave_binds_downloads_only_when_it_exists(self) -> None:
        wrapper = (self.project_root / "config/app/Brave/Brave.sh").read_text()
        self.assertIn("downloads_binds=()", wrapper)
        self.assertIn("if [ -d /home/max/Downloads ]; then", wrapper)
        self.assertIn('"${downloads_binds[@]}"', wrapper)

    def test_brave_keeps_chromium_sandbox_enabled(self) -> None:
        wrapper = (self.project_root / "config/app/Brave/Brave.sh").read_text()
        self.assertNotIn("--no-sandbox", wrapper)
        self.assertIn("--cap-drop ALL", wrapper)

    def test_emulators_get_both_wayland_and_x11(self) -> None:
        # Eden's and Lichii's AppImages turn Wayland off: their interface then needs X11
        wrapper = (self.project_root / "config/app/lib/standalone_emulator.sh").read_text()
        self.assertNotIn('elif [ -n "${DISPLAY:-}" ]', wrapper)
        self.assertIn('if [ -n "${DISPLAY:-}" ]; then', wrapper)
        self.assertIn('display_binds+=(--ro-bind /tmp/.X11-unix /tmp/.X11-unix)', wrapper)
        self.assertIn('display_binds+=(--ro-bind "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY")', wrapper)

    def test_offline_emulator_wrappers_make_the_system_readonly(self) -> None:
        wrappers = {
            # Eden, ShadPS4, Lichii and SharpEmu share config/app/lib/standalone_emulator.sh.
            "config/app/lib/standalone_emulator.sh": 'app_home="/home/max/app/$app_name"',
            "config/app/RetroArch/RetroArch.sh": 'app_home="/home/max/app/RetroArch"',
        }

        for name, home_declaration in wrappers.items():
            with self.subTest(name=name):
                wrapper = (self.project_root / name).read_text()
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
        wrapper = (self.project_root / "config/app/Proton/Proton.sh").read_text()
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
        wrapper = (self.project_root / "config/app/Proton/Proton.sh").read_text()
        self.assertIn("x86-64-setup-umu)          network_args=(--unshare-net) ;;", wrapper)
        self.assertIn("x86-64-setup-umu-online)   network_args=() ;;", wrapper)
        self.assertIn("x86-64-setup-proton-steam) network_args=(); steam=1 ;;", wrapper)
        self.assertIn("x86-64-setup-umu-apps)     network_args=(); several=1 ;;", wrapper)
        self.assertIn("x86-64-setup-proton-steam-home) network_args=(--unshare-net); steam=1", wrapper)
        # A launcher's second start (a link it handles) reaches the running one: same /tmp and /dev/shm
        self.assertIn('tmp_args=(--bind "$shared/tmp" /tmp)', wrapper)
        self.assertIn('"${network_args[@]}"', wrapper)
        self.assertEqual(
            {c: s for c, s in registered_wrappers().items() if s == "config/app/Proton/Proton.sh"},
            {"x86-64-setup-umu": "config/app/Proton/Proton.sh", "x86-64-setup-umu-online": "config/app/Proton/Proton.sh",
             "x86-64-setup-proton-steam": "config/app/Proton/Proton.sh",
             "x86-64-setup-proton-steam-home": "config/app/Proton/Proton.sh",
             "x86-64-setup-umu-apps": "config/app/Proton/Proton.sh"},
        )

    def test_proton_shares_steam_only_when_started_for_it(self) -> None:
        wrapper = (self.project_root / "config/app/Proton/Proton.sh").read_text()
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

    def test_proton_shows_every_controller_as_an_xbox_360_one_without_steam(self) -> None:
        wrapper = (self.project_root / "config/app/Proton/Proton.sh").read_text()
        # Through umu, Proton passes every controller on as Steam Input would, under the Xbox 360's
        # ids, which every game knows (an 8BitDo's own ids are unknown to some, Overcooked's InControl)
        self.assertIn(
            "controller_env=(--setenv PROTON_EMULATE_STEAMINPUT 1 --setenv PROTON_SPOOF_STEAMINPUT_VIDPID 1)",
            wrapper,
        )
        self.assertIn('"${controller_env[@]}"', wrapper)
        # Through Steam, its own Steam Input does it
        steam_branch = wrapper[wrapper.index('if [ "$steam" = 1 ]; then'):]
        self.assertIn("controller_env=()", steam_branch[:steam_branch.index("\nfi\n")])

    def test_retroarch_binds_shared_data(self) -> None:
        wrapper = (self.project_root / "config/app/RetroArch/RetroArch.sh").read_text()

        self.assertIn(
            'retroarch_data="/home/max/consume/play/digital/app/RetroArch"',
            wrapper,
        )
        self.assertIn('"/home/max/consume/play/digital/content"', wrapper)
        self.assertNotIn("consume#play#digital#content", wrapper)
        self.assertIn('"/home/max/mnt/SATA_HDD_8000GB/play#digital#content"', wrapper)
        self.assertIn(
            'retroarch_launch_config="$retroarch_data/retroarch-launch.cfg"',
            wrapper,
        )
        self.assertIn('for shared_dir in saves config shaders system; do', wrapper)
        self.assertIn('data_binds+=(--bind "$retroarch_data/$shared_dir" "$retroarch_data/$shared_dir")', wrapper)
        self.assertNotIn('$retroarch_data/states', wrapper)
        # The PS2 BIOS stays read-only inside the shared system folder (the memory cards, the Wii U,
        # PS3, Xbox and Xbox 360 cores' files are written there)
        self.assertIn('data_binds+=(--ro-bind "$ps2_bios" "$ps2_bios")', wrapper)
        self.assertLess(wrapper.index("for shared_dir in saves config shaders system"),
                        wrapper.index('--ro-bind "$ps2_bios"'))
        # The PPSSPP core's files: this PC's, over the shared folder's
        self.assertIn('data_binds+=(--ro-bind /usr/share/ppsspp/assets "$retroarch_data/system/PPSSPP")', wrapper)
        # A PC's own presets over the shared ones of the same name, after the config folder's bind
        self.assertIn('host_presets="/usr/local/share/x86-64-setup/retroarch/host-presets"', wrapper)
        self.assertIn('data_binds+=(--ro-bind "$preset" "$shared_preset")', wrapper)
        self.assertIn("-name '*.slangp' -o -name '*.opt'", wrapper)
        self.assertLess(wrapper.index("for shared_dir in saves config shaders system"),
                        wrapper.index('--ro-bind "$preset" "$shared_preset"'))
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
        # No save states: the build's file, appended after the launch config
        self.assertIn('no_save_states="/usr/local/share/x86-64-setup/retroarch/no-save-states.cfg"', wrapper)
        # Shaders on and the shared system folder (pc-settings.cfg), first
        self.assertIn('pc_settings="/usr/local/share/x86-64-setup/retroarch/pc-settings.cfg"', wrapper)
        # The screen's HDR and VRR (screen-profile --retroarch), after them
        self.assertIn('/home/max/.local/bin/screen-profile "${profile_args[@]}" > "$display_settings"', wrapper)
        self.assertIn('profile_args+=(--sdr)', wrapper)  # A core without a shader: no HDR
        # As many players as controllers on: the ports past them have none, the Wii U's a Pro Controller
        self.assertIn('ports+="input_libretro_device_p$port = \\"0\\""', wrapper)
        self.assertIn('input_remapping_directory = "/home/max/%s"', wrapper)  # Read from the remaps alone
        self.assertIn('appended="$pc_settings|$display_settings_inside|$ports_settings_inside|$no_save_states"',
                      wrapper)
        self.assertIn('appended="$pc_settings|$display_settings_inside|$ports_settings_inside|'
                      '$retroarch_launch_config|$no_save_states"', wrapper)
        self.assertIn('retroarch_args=(--appendconfig="$appended")', wrapper)
        self.assertIn('"${retroarch_args[@]}" "$@"', wrapper)

    def test_vscodium_can_write_real_home_but_not_system_paths(self) -> None:
        wrapper = (self.project_root / "config/app/VSCodium/VSCodium.sh").read_text()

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
        wrapper = (self.project_root / "config/app/Ludusavi/Ludusavi.sh").read_text()

        self.assertIn("--ro-bind / /", wrapper)
        self.assertIn('ludusavi_home="/home/max/app/Ludusavi"', wrapper)
        self.assertIn(
            'backup_path="/home/max/consume/play/digital/app/Ludusavi"',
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
                (self.project_root / "build/ne_setup_app_data.py").read_text(),
                (self.project_root / "build/na_setup_app_wrappers.py").read_text(),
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
            "Session\\\\QueueingSystemEnabled=true",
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
            "Session\\\\DiskIOReadMode=0",
            "Session\\\\DiskIOWriteMode=0",
            "Session\\\\MaxConnections=",
            "Session\\\\MaxConnectionsPerTorrent=",
        ):
            self.assertNotIn(setting, source)
        self.assertIn("General\\\\SystrayEnabled=true", source)
        self.assertIn("General\\\\StartMinimized=true", source)
        self.assertIn("[WebUI]\nEnabled=false", source)
        self.assertNotIn("WebUI\\\\Enabled", source)  # qBittorrent < 5.3's key
        self.assertNotIn("_setup_qbittorrent_service", source)
        self.assertEqual(
            registered_wrappers()["x86-64-setup-qbittorrent"], "config/app/qBittorrent/qBittorrent.sh"
        )

        wrapper = (self.project_root / "config/app/qBittorrent/qBittorrent.sh").read_text()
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
            / "config/home/.config/systemd/user/"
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
            'qbit_synced_root="/home/max/consume/app/qBittorrent"',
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
            "/home/max/consume/play/digital/content",
            "/home/max/mnt/SATA_HDD_8000GB",
            "/home/max/mnt/NVMe_SSD_1000GB",
            "/home/max/mnt/SATA_SSD_240GB",
            "/home/max/mnt/SATA_SSD_480GB",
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

    def test_claude_uses_only_app_local_xdg_directories(self) -> None:
        wrapper = (self.project_root / "config/app/Claude Code/Claude Code.sh").read_text()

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
        source = (self.project_root / "build/nb_setup_app_services.py").read_text()
        self.assertIn("ExecStart=/usr/local/bin/x86-64-setup-jellyfin", source)
        self.assertNotIn("/home/{username}/cloud/arch_setup/app/", source)

    def test_jellyfin_exposes_media_read_only(self) -> None:
        wrapper = (self.project_root / "config/app/Jellyfin/Jellyfin.sh").read_text()

        for content in ("watch#content", "listen#content"):
            with self.subTest(content=content):
                self.assertIn(
                    f'  "/home/max/mnt/SATA_HDD_8000GB/{content}"\n', wrapper
                )
        self.assertIn('for media_path in "${media_paths[@]}"; do', wrapper)
        self.assertIn('if [ -d "$media_path" ]; then', wrapper)
        self.assertIn(
            'storage_binds+=(--mount "type=bind,src=$media_path,dst=$media_path,ro")',
            wrapper,
        )
        self.assertNotIn(",rw", wrapper)
        # Reached from the internet: no capability, none gained later
        self.assertIn("--cap-drop=ALL", wrapper)
        self.assertIn("--security-opt=no-new-privileges", wrapper)
        self.assertNotIn("watch-content; do", wrapper)
        self.assertNotIn("/home/max/mnt/*/watch-content", wrapper)
        self.assertNotIn("watch-content", wrapper)



if __name__ == "__main__":
    unittest.main()
