import importlib
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


enable_services = importlib.import_module("step.i_enable_services")
setup_apps = importlib.import_module("step.n_setup_apps")


class CommunicationAppTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def _extra_packages(self, profile: str) -> list[str]:
        with (self.project_root / f"config/{profile}.toml").open("rb") as stream:
            return tomllib.load(stream)["packages"]["extra"]

    def test_base_profile_installs_isolated_clients(self) -> None:
        packages = self._extra_packages("base")

        for package in ("bubblewrap", "kdeconnect", "signal-desktop", "wechat-bin"):
            self.assertIn(package, packages)

    def test_headscale_is_limited_to_the_always_on_desktop(self) -> None:
        self.assertIn("headscale", self._extra_packages("host/desktop"))
        for hostname in ("deck", "legion", "macbook"):
            self.assertNotIn("headscale", self._extra_packages(f"host/{hostname}"))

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

    def test_headscale_is_enabled_only_on_desktop(self) -> None:
        for hostname, should_enable in (("desktop", True), ("deck", False)):
            with TemporaryDirectory() as temporary:
                home = Path(temporary) / "home/max"
                with (
                    patch.object(enable_services, "chroot") as chroot,
                    patch.object(enable_services, "user_home", return_value=home),
                ):
                    enable_services.i_enable_services("max", hostname)

                enabled = any(
                    call.args == ("systemctl enable headscale.service",)
                    for call in chroot.call_args_list
                )
                self.assertEqual(enabled, should_enable, hostname)

    def test_headscale_state_is_persistent_only_on_desktop(self) -> None:
        for hostname in ("desktop", "deck", "legion", "macbook"):
            with (self.project_root / f"config/host/{hostname}.toml").open("rb") as stream:
                config = tomllib.load(stream)

            paths = config.get("persisting_dirs", [])
            if hostname == "desktop":
                self.assertEqual(
                    paths,
                    ["/etc/headscale", "/var/lib/headscale"],
                )
            else:
                self.assertNotIn("/etc/headscale", paths)
                self.assertNotIn("/var/lib/headscale", paths)

    def test_headscale_wrapper_and_service_dropin_are_installed_on_desktop(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            with patch.object(
                setup_apps,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                setup_apps._install_headscale_wrapper("desktop")

            wrapper_path = root / "usr/local/bin/arch-setup-headscale"
            dropin_path = root / "etc/systemd/system/headscale.service.d/10-bwrap.conf"
            self.assertEqual(
                wrapper_path.read_text(),
                (self.project_root / "app/Headscale.sh").read_text(),
            )
            self.assertTrue(wrapper_path.stat().st_mode & 0o111)

            dropin = dropin_path.read_text()
            self.assertIn(
                "ExecStart=\nExecStart=/usr/local/bin/arch-setup-headscale",
                dropin,
            )
            self.assertIn(
                "RestrictNamespaces=mnt user pid ipc uts cgroup",
                dropin,
            )
            self.assertIn(
                "SystemCallFilter=@system-service @chown @mount @process",
                dropin,
            )
            self.assertIn("AmbientCapabilities=\n", dropin)
            self.assertIn("CapabilityBoundingSet=\n", dropin)

    def test_headscale_wrapper_is_private_but_keeps_host_network(self) -> None:
        wrapper = (self.project_root / "app/Headscale.sh").read_text()

        for path in (
            "/etc/headscale",
            "/var/lib/headscale",
            "/run/headscale",
        ):
            self.assertIn(path, wrapper)
        for option in (
            "--unshare-user",
            "--unshare-pid",
            "--unshare-ipc",
            "--unshare-uts",
            "--unshare-cgroup",
            "--cap-drop ALL",
            "--disable-userns",
            "--die-with-parent",
        ):
            self.assertIn(option, wrapper)

        # Caddy reaches Headscale through its host-loopback listener.
        self.assertNotIn("--unshare-net", wrapper)
        self.assertIn("host network namespace shared", wrapper)

    def test_headscale_wrapper_is_removed_from_non_desktop_builds(self) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            wrapper_path = root / "usr/local/bin/arch-setup-headscale"
            dropin_path = root / "etc/systemd/system/headscale.service.d/10-bwrap.conf"
            wrapper_path.parent.mkdir(parents=True)
            dropin_path.parent.mkdir(parents=True)
            wrapper_path.write_text("old wrapper\n")
            dropin_path.write_text("old dropin\n")

            with patch.object(
                setup_apps,
                "build_path",
                side_effect=lambda path: root / path.lstrip("/"),
            ):
                setup_apps._install_headscale_wrapper("deck")

            self.assertFalse(wrapper_path.exists())
            self.assertFalse(dropin_path.exists())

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
        source = (self.project_root / "step/n_setup_apps.py").read_text()

        for filename in ("signal.desktop", "wechat.desktop", "org.kde.kdeconnect.app.desktop"):
            self.assertIn(f'"{filename}"', source)
        self.assertNotIn('"org.kde.kdeconnect.daemon.desktop"', source)

    def test_persistent_homes_are_created_for_all_gui_clients(self) -> None:
        with TemporaryDirectory() as temporary:
            home = Path(temporary) / "home/max"
            with patch.object(setup_apps, "user_home", return_value=home):
                setup_apps._create_app_directories("max")

            for app in ("KDEConnect", "Signal", "WeChat"):
                self.assertTrue((home / f"app/{app}").is_dir(), app)

            for emulator in ("Cemu", "RPCS3", "RetroArch", "Ryujinx", "ShadPS4"):
                self.assertTrue((home / f"app/{emulator}").is_dir(), emulator)

            self.assertFalse((home / "cloud/Dropbox/video_game").exists())


if __name__ == "__main__":
    unittest.main()
