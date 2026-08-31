import importlib
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


enable_services = importlib.import_module("step.i_enable_services")
setup_apps = importlib.import_module("step.nb_setup_app_services")
app_data = importlib.import_module("step.ne_setup_app_data")


class CommunicationAppTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def _extra_packages(self, profile: str) -> list[str]:
        with (self.project_root / f"config/{profile}.toml").open("rb") as stream:
            return tomllib.load(stream)["packages"]["extra"]

    def test_base_profile_installs_isolated_clients(self) -> None:
        packages = self._extra_packages("base")

        for package in ("bubblewrap", "kdeconnect", "signal-desktop", "wechat-bin"):
            self.assertIn(package, packages)

    def test_tailscale_is_installed_from_the_base_profile(self) -> None:
        self.assertIn("tailscale", self._extra_packages("base"))
        self.assertNotIn("headscale", self._extra_packages("host/desktop"))

    def test_tailscaled_wrapper_and_service_dropin_are_installed_on_all_hosts(self) -> None:
        for hostname in ("desktop", "macbook", "deck", "legion"):
            with self.subTest(hostname=hostname), TemporaryDirectory() as temporary:
                root = Path(temporary)
                with patch.object(
                    setup_apps,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ):
                    setup_apps._install_tailscaled_wrapper(hostname)

                wrapper_path = root / "usr/local/bin/arch-setup-tailscaled"
                dropin_path = root / "etc/systemd/system/tailscaled.service.d/10-bwrap.conf"
                self.assertEqual(
                    wrapper_path.read_text(),
                    (self.project_root / "app/Tailscale.sh").read_text(),
                )
                self.assertTrue(wrapper_path.stat().st_mode & 0o111)

                dropin = dropin_path.read_text()
                self.assertIn(
                    "ExecStart=\nExecStart=/usr/local/bin/arch-setup-tailscaled",
                    dropin,
                )
                self.assertIn("NotifyAccess=all", dropin)
                self.assertIn("NoNewPrivileges=true", dropin)
                self.assertIn("ProtectSystem=strict", dropin)
                self.assertIn(
                    "ReadWritePaths=/var/lib/tailscale /run/tailscale",
                    dropin,
                )
                self.assertIn(
                    "RestrictNamespaces=mnt pid ipc uts cgroup",
                    dropin,
                )
                self.assertIn(
                    "SystemCallFilter=@system-service @chown @mount @process",
                    dropin,
                )

    def test_tailscaled_wrapper_keeps_network_and_tun_access_but_drops_extra_caps(self) -> None:
        wrapper = (self.project_root / "app/Tailscale.sh").read_text()

        for path in (
            "/var/lib/tailscale",
            "/run/tailscale",
            "/dev/net/tun",
        ):
            self.assertIn(path, wrapper)
        self.assertIn("--cap-drop ALL", wrapper)
        self.assertIn("--cap-add CAP_NET_ADMIN", wrapper)
        self.assertIn("--cap-add CAP_NET_RAW", wrapper)
        self.assertIn("host network namespace", wrapper)
        self.assertNotIn("--unshare-net", wrapper)
        self.assertIn("--unshare-pid", wrapper)
        self.assertIn("--unshare-ipc", wrapper)
        self.assertIn("--unshare-uts", wrapper)
        self.assertIn("--unshare-cgroup", wrapper)

    def test_tailscaled_wrapper_is_removed_from_unsupported_builds(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            wrapper_path = root / "usr/local/bin/arch-setup-tailscaled"
            dropin_path = root / "etc/systemd/system/tailscaled.service.d/10-bwrap.conf"
            wrapper_path.parent.mkdir(parents=True)
            dropin_path.parent.mkdir(parents=True)
            wrapper_path.write_text("old wrapper\n")
            dropin_path.write_text("old dropin\n")

            with patch.object(
                setup_apps,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                setup_apps._install_tailscaled_wrapper("unsupported")

            self.assertFalse(wrapper_path.exists())
            self.assertFalse(dropin_path.exists())

    def test_gui_wrappers_use_private_homes_and_process_isolation(self) -> None:
        wrappers = {
            "Signal": "signal_home=\"/home/max/app/Signal\"",
            "WeChat": "wechat_home=\"/home/max/app/WeChat\"",
            "KDEConnect": "kdeconnect_home=\"/home/max/app/KDEConnect\"",
        }

        for name, home_declaration in wrappers.items():
            wrapper = (self.project_root / f"app/{name}.sh").read_text()
            self.assertIn(home_declaration, wrapper)
            self.assertIn('--bind "$', wrapper)
            for option in (
                "--unshare-pid",
                "--unshare-ipc",
                "--unshare-uts",
                "--unshare-cgroup",
                "--cap-drop ALL",
            ):
                self.assertIn(option, wrapper, name)
            self.assertNotIn("--ro-bind /home/max /home/max", wrapper)
            self.assertNotIn("$HOME", wrapper)

    def test_nextcloud_treats_optional_libheif_as_optional(self) -> None:
        wrapper = (self.project_root / "app/Nextcloud.sh").read_text()

        self.assertIn("if [ -d /usr/lib/libheif ]; then", wrapper)
        self.assertIn('"${libheif_binds[@]}"', wrapper)
        self.assertNotIn(
            "  --ro-bind /usr/lib/libheif /usr/lib/libheif \\",
            wrapper.splitlines(),
        )

    def test_signal_keeps_keyring_integration_without_plaintext_storage(self) -> None:
        wrapper = (self.project_root / "app/Signal.sh").read_text()

        self.assertIn('--ro-bind /usr/lib/signal-desktop /usr/lib/signal-desktop', wrapper)
        self.assertIn('"/usr/lib/signal-desktop/signal-desktop"', wrapper)
        self.assertIn('--ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus"', wrapper)
        self.assertIn('signal_config="$signal_home/.config/Signal/config.json"', wrapper)
        self.assertIn('native_signal_config="/home/max/.config/Signal/config.json"', wrapper)
        self.assertIn('install -m 600 "$native_signal_config" "$signal_config"', wrapper)
        self.assertNotIn("--password-store=basic", wrapper)

    def test_wechat_mounts_the_vendor_runtime_and_media_devices(self) -> None:
        wrapper = (self.project_root / "app/WeChat.sh").read_text()

        self.assertIn("--ro-bind /opt/wechat /opt/wechat", wrapper)
        self.assertIn('"/opt/wechat/wechat"', wrapper)
        self.assertIn('--setenv QT_QPA_PLATFORM "$qt_platform"', wrapper)
        self.assertIn("camera_binds", wrapper)
        self.assertIn("audio_binds", wrapper)

    def test_kde_connect_keeps_native_daemon_integration_and_shares_only_state(self) -> None:
        wrapper = (self.project_root / "app/KDEConnect.sh").read_text()

        self.assertIn("The daemon remains host-native", wrapper)
        self.assertIn("/home/max/.config/kdeconnect", wrapper)
        self.assertIn("/home/max/.local/share/kdeconnect", wrapper)
        self.assertIn('--ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus"', wrapper)
        self.assertNotIn("--unshare-net", wrapper)

    def test_tailscaled_is_enabled_on_all_supported_hosts(self) -> None:
        for hostname, should_enable in (
            ("desktop", True),
            ("macbook", True),
            ("deck", True),
            ("legion", True),
            ("unsupported", False),
        ):
            with TemporaryDirectory() as temporary:
                home = Path(temporary) / "home/max"
                with (
                    patch.object(enable_services, "chroot") as chroot,
                    patch.object(enable_services, "user_home", return_value=home),
                ):
                    enable_services.i_enable_services("max", hostname)

                enabled = any(
                    call.args == ("systemctl enable tailscaled.service",)
                    for call in chroot.call_args_list
                )
                self.assertEqual(enabled, should_enable, hostname)

    def test_tailscale_state_is_persistent_from_the_base_profile(self) -> None:
        with (self.project_root / "config/base.toml").open("rb") as stream:
            base_config = tomllib.load(stream)

        self.assertIn("/var/lib/tailscale", base_config["persisting_dirs"])

        for hostname in ("desktop", "deck", "legion", "macbook"):
            with (self.project_root / f"config/host/{hostname}.toml").open("rb") as stream:
                host_config = tomllib.load(stream)

            self.assertNotIn("persisting_dirs", host_config, hostname)

    def test_tailscale_systray_is_installed_for_graphical_hosts(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            with (
                patch.object(
                    setup_apps,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ),
                patch.object(setup_apps, "user_home", return_value=home),
            ):
                setup_apps._install_tailscale_systray("max", "macbook")

            service_path = root / "etc/systemd/user/tailscale-systray.service"
            wants_path = root / (
                "etc/systemd/user/graphical-session.target.wants/"
                "tailscale-systray.service"
            )
            service = service_path.read_text()

            self.assertIn("ExecStartPre=/usr/bin/sudo -n /usr/bin/tailscale set --operator=%u", service)
            self.assertIn("ExecStart=/usr/bin/tailscale systray", service)
            self.assertIn("After=graphical-session.target dbus.service", service)
            self.assertIn("PartOf=graphical-session.target", service)
            self.assertIn(
                "Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/%U/bus",
                service,
            )
            self.assertIn("Environment=XDG_RUNTIME_DIR=/run/user/%U", service)
            self.assertIn("Environment=XDG_CURRENT_DESKTOP=KDE", service)
            self.assertIn("WantedBy=graphical-session.target", service)
            self.assertIn("Restart=on-failure", service)
            self.assertTrue(wants_path.is_symlink())
            self.assertEqual(wants_path.readlink(), Path("../tailscale-systray.service"))
            self.assertFalse(
                (home / ".config/systemd/user/tailscale-systray.service").exists()
            )
            self.assertFalse(
                (home / ".config/systemd/user/default.target.wants/tailscale-systray.service").exists()
            )
            self.assertFalse(
                (home / ".config/autostart/tailscale-systray.desktop").exists()
            )

    def test_tailscale_systray_setup_is_removed_from_unsupported_builds(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = root / "home/max"
            global_service_path = root / "etc/systemd/user/tailscale-systray.service"
            global_wants_path = root / (
                "etc/systemd/user/graphical-session.target.wants/"
                "tailscale-systray.service"
            )
            global_default_wants_path = root / (
                "etc/systemd/user/default.target.wants/tailscale-systray.service"
            )
            service_path = home / ".config/systemd/user/tailscale-systray.service"
            wants_path = home / (
                ".config/systemd/user/default.target.wants/tailscale-systray.service"
            )
            autostart_path = home / ".config/autostart/tailscale-systray.desktop"
            for path in (
                global_service_path,
                global_wants_path,
                global_default_wants_path,
                service_path,
                wants_path,
                autostart_path,
            ):
                path.parent.mkdir(parents=True, exist_ok=True)
                if path in (global_wants_path, global_default_wants_path, wants_path):
                    path.symlink_to("../tailscale-systray.service")
                else:
                    path.write_text("legacy\n")

            with (
                patch.object(
                    setup_apps,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ),
                patch.object(setup_apps, "user_home", return_value=home),
            ):
                setup_apps._install_tailscale_systray("max", "unsupported")

            self.assertFalse(global_service_path.exists())
            self.assertFalse(global_wants_path.exists())
            self.assertFalse(global_default_wants_path.exists())
            self.assertFalse(service_path.exists())
            self.assertFalse(wants_path.exists())
            self.assertFalse(autostart_path.exists())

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

            for app in ("KDEConnect", "Signal", "WeChat"):
                self.assertTrue((home / f"app/{app}").is_dir(), app)

            for emulator in ("Cemu", "RPCS3", "RetroArch", "Ryujinx", "ShadPS4"):
                self.assertTrue((home / f"app/{emulator}").is_dir(), emulator)

            self.assertFalse((home / "cloud/Dropbox/video_game").exists())


if __name__ == "__main__":
    unittest.main()
