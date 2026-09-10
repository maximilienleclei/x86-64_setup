import importlib
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch


setup_apps = importlib.import_module("step.nb_setup_app_services")


class CommunicationAppTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def _extra_packages(self, profile: str) -> list[str]:
        with (self.project_root / f"config/{profile}.toml").open("rb") as stream:
            return tomllib.load(stream)["packages"]["extra"]

    def test_base_profile_installs_isolated_clients(self) -> None:
        packages = self._extra_packages("base")

        for package in (
            "apollo",
            "moonlight-qt",
            "bubblewrap",
            "kdeconnect",
            "signal-desktop",
            "wechat-bin",
        ):
            self.assertIn(package, packages)

    def test_nicotine_is_installed_only_on_desktop(self) -> None:
        package = "nicotine-plus-git"

        self.assertNotIn(package, self._extra_packages("base"))
        self.assertIn(package, self._extra_packages("host/desktop"))
        for hostname in ("deck", "legion", "macbook"):
            with self.subTest(hostname=hostname):
                self.assertNotIn(package, self._extra_packages(f"host/{hostname}"))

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

    def test_tailscale_systray_is_sandboxed_and_uses_the_installed_wrapper(self) -> None:
        wrapper = (self.project_root / "app/TailscaleSystray.sh").read_text()

        for option in (
            "exec bwrap",
            "--ro-bind /run/tailscale /run/tailscale",
            "--unshare-pid",
            "--unshare-ipc",
            "--unshare-uts",
            "--unshare-cgroup",
            "--cap-drop ALL",
            "--new-session",
            "--die-with-parent",
        ):
            self.assertIn(option, wrapper)

        self.assertIn('--tmpfs /home', wrapper)
        self.assertIn('--bind "$tray_home" "$sandbox_home"', wrapper)
        self.assertIn(
            '--ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus"',
            wrapper,
        )
        self.assertIn('"${display_binds[@]}"', wrapper)
        self.assertIn('"${command_binds[@]}"', wrapper)
        self.assertIn('"${etc_binds[@]}"', wrapper)
        self.assertIn('"${share_binds[@]}"', wrapper)
        self.assertNotIn('--ro-bind /home/max /home/max', wrapper)
        self.assertNotIn('$HOME', wrapper)

    def test_tailscale_systray_wrapper_and_service_are_installed_together(self) -> None:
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
                setup_apps._install_tailscale_systray("max", "desktop")

            wrapper_path = root / "usr/local/bin/arch-setup-tailscale-systray"
            service_path = root / "etc/systemd/user/tailscale-systray.service"
            self.assertEqual(
                wrapper_path.read_text(),
                (self.project_root / "app/TailscaleSystray.sh").read_text(),
            )
            self.assertTrue(wrapper_path.stat().st_mode & 0o111)
            service = service_path.read_text()
            self.assertIn(
                "ExecStart=/usr/local/bin/arch-setup-tailscale-systray",
                service,
            )
            self.assertNotIn("ExecStart=/usr/bin/tailscale systray", service)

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
            "Nicotine+": "nicotine_home=\"/home/max/app/Nicotine+\"",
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

    def test_kde_connect_keeps_native_daemon_integration_with_private_state(self) -> None:
        wrapper = (self.project_root / "app/KDEConnect.sh").read_text()

        self.assertIn("The daemon remains host-native", wrapper)
        self.assertIn('kdeconnect_home="/home/max/app/KDEConnect"', wrapper)
        self.assertIn('--bind "$kdeconnect_home" "$sandbox_home"', wrapper)
        self.assertNotIn("/home/max/.config/kdeconnect", wrapper)
        self.assertNotIn("/home/max/.local/share/kdeconnect", wrapper)
        self.assertIn('--ro-bind "$XDG_RUNTIME_DIR/bus" "$XDG_RUNTIME_DIR/bus"', wrapper)
        self.assertNotIn("--unshare-net", wrapper)

    def test_moonlight_keeps_network_and_streaming_device_access_inside_bwrap(self) -> None:
        wrapper = (self.project_root / "app/Moonlight.sh").read_text()

        for option in (
            "exec bwrap",
            'moonlight_home="/home/max/app/Moonlight"',
            '--bind "$moonlight_home" "$sandbox_home"',
            '--dev-bind "$path" "$path"',
            "/dev/input",
            "/dev/snd",
            "--unshare-pid",
            "--unshare-ipc",
            "--unshare-uts",
            "--unshare-cgroup",
            "--cap-drop ALL",
            "--new-session",
            "--die-with-parent",
            "-- /usr/bin/moonlight",
        ):
            self.assertIn(option, wrapper)

        self.assertIn("pipewire-0", wrapper)
        self.assertIn('PULSE_SERVER "unix:$XDG_RUNTIME_DIR/pulse/native"', wrapper)
        self.assertNotIn("--unshare-net", wrapper)
        self.assertNotIn("--ro-bind /home/max /home/max", wrapper)
        self.assertNotIn("$HOME", wrapper)


if __name__ == "__main__":
    unittest.main()
