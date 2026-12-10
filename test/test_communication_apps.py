import importlib
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from util.testing import fake_build


setup_apps = importlib.import_module("build.nb_setup_app_services")


class CommunicationAppTests(unittest.TestCase):
    project_root = Path(__file__).parents[1]

    def _extra_packages(self, profile: str) -> list[str]:
        with (self.project_root / f"config/{profile}.toml").open("rb") as stream:
            return tomllib.load(stream)["packages"]["extra"]

    def test_base_profile_installs_isolated_clients(self) -> None:
        packages = self._extra_packages("base")

        for package in (
            "bubblewrap",
            "signal-desktop",
            "wechat",
        ):
            self.assertIn(package, packages)

    def test_tailscale_is_installed_from_the_base_profile(self) -> None:
        self.assertIn("tailscale", self._extra_packages("base"))

    def test_tailscaled_wrapper_and_service_dropin_are_installed_on_all_hosts(self) -> None:
        for hostname in ("desktop", "macbook", "deck", "legion"):
            with self.subTest(hostname=hostname), TemporaryDirectory() as temporary:
                root = Path(temporary)
                with patch.object(
                    setup_apps,
                    "build_path",
                    side_effect=lambda path: root / path.lstrip("/"),
                ):
                    setup_apps.install_tailscaled_wrapper(hostname)

                wrapper_path = root / "usr/local/bin/x86-64-setup-tailscaled"
                dropin_path = root / "etc/systemd/system/tailscaled.service.d/10-bwrap.conf"
                self.assertEqual(
                    wrapper_path.read_text(),
                    (self.project_root / "config/app/Tailscale/Tailscale.sh").read_text(),
                )
                self.assertTrue(wrapper_path.stat().st_mode & 0o111)

                dropin = dropin_path.read_text()
                self.assertIn(
                    "ExecStart=\nExecStart=/usr/local/bin/x86-64-setup-tailscaled",
                    dropin,
                )
                self.assertIn("NotifyAccess=all", dropin)
                # The tray binds /run/tailscale: a restart must keep that folder, not make a new one
                self.assertIn("RuntimeDirectoryPreserve=yes", dropin)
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
        wrapper = (self.project_root / "config/app/Tailscale/Tailscale.sh").read_text()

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
        wrapper = (self.project_root / "config/app/Tailscale/TailscaleSystray.sh").read_text()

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
        # The tray icon needs the session bus; it gets the filtered one.
        self.assertIn(
            'sandbox_session_bus "Tailscale systray" "${sandbox_bus_desktop_rules[@]}"',
            wrapper,
        )
        self.assertIn('"${session_bus_binds[@]}"', wrapper)
        self.assertIn('"${url_opener_binds[@]}"', wrapper)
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
                setup_apps.install_tailscale_systray("max", "desktop")

            wrapper_path = root / "usr/local/bin/x86-64-setup-tailscale-systray"
            service_path = root / "etc/systemd/user/tailscale-systray.service"
            self.assertEqual(
                wrapper_path.read_text(),
                (self.project_root / "config/app/Tailscale/TailscaleSystray.sh").read_text(),
            )
            self.assertTrue(wrapper_path.stat().st_mode & 0o111)
            service = service_path.read_text()
            self.assertIn(
                "ExecStart=/usr/local/bin/x86-64-setup-tailscale-systray",
                service,
            )
            self.assertNotIn("ExecStart=/usr/bin/tailscale systray", service)

    def test_tailscaled_wrapper_is_removed_from_unsupported_builds(self) -> None:
        with fake_build() as build:
            root = build.root
            wrapper_path = root / "usr/local/bin/x86-64-setup-tailscaled"
            dropin_path = root / "etc/systemd/system/tailscaled.service.d/10-bwrap.conf"
            wrapper_path.parent.mkdir(parents=True)
            dropin_path.parent.mkdir(parents=True)
            wrapper_path.write_text("old wrapper\n")
            dropin_path.write_text("old dropin\n")

            setup_apps.install_tailscaled_wrapper("unsupported")

            self.assertFalse(wrapper_path.exists())
            self.assertFalse(dropin_path.exists())

    def test_gui_wrappers_use_private_homes_and_process_isolation(self) -> None:
        wrappers = {
            "Signal": "signal_home=\"/home/max/app/Signal\"",
            "WeChat": "wechat_home=\"/home/max/app/WeChat\"",
        }

        for name, home_declaration in wrappers.items():
            wrapper = (self.project_root / f"config/app/{name}/{name}.sh").read_text()
            self.assertIn(home_declaration, wrapper)
            self.assertIn('--bind "$', wrapper)
            # The isolation flags themselves are in the shared library
            # (sandbox_namespace_args, test/test_sandbox_library.py).
            self.assertIn("\nsandbox_namespace_args\n", wrapper, name)
            self.assertIn('    "${namespace_args[@]}" \\\n', wrapper, name)
            self.assertNotIn("--ro-bind /home/max /home/max", wrapper)
            self.assertNotIn("$HOME", wrapper)

    def test_nextcloud_treats_optional_libheif_as_optional(self) -> None:
        wrapper = (self.project_root / "config/app/Nextcloud/Nextcloud.sh").read_text()

        self.assertIn("if [ -d /usr/lib/libheif ]; then", wrapper)
        self.assertIn('"${libheif_binds[@]}"', wrapper)
        self.assertNotIn(
            "  --ro-bind /usr/lib/libheif /usr/lib/libheif \\",
            wrapper.splitlines(),
        )

    def test_nextcloud_account_window_gets_the_qt_effects_library(self) -> None:
        # Its buttons use QtQuick.Effects: without libQt6QuickEffects the
        # "Add account" window fails to load and nothing opens.
        wrapper = (self.project_root / "config/app/Nextcloud/Nextcloud.sh").read_text()
        self.assertIn("       /usr/lib/qt6/qml/QtQuick/Effects \\\n", wrapper)

    def test_signal_keeps_keyring_integration_without_plaintext_storage(self) -> None:
        wrapper = (self.project_root / "config/app/Signal/Signal.sh").read_text()

        self.assertIn('--ro-bind /usr/lib/signal-desktop /usr/lib/signal-desktop', wrapper)
        self.assertIn('"/usr/lib/signal-desktop/signal-desktop"', wrapper)
        # The database key is in KWallet: Signal needs the wallet rules.
        self.assertIn('    "${sandbox_bus_secret_rules[@]}"\n', wrapper)
        self.assertIn('    "${session_bus_binds[@]}" \\\n', wrapper)
        # Without /etc/os-release Signal fails right after creating the
        # database key and never opens ("Can't Open Signal").
        self.assertIn("--symlink ../usr/lib/os-release /etc/os-release", wrapper)
        self.assertNotIn("--password-store=basic", wrapper)

    def test_discord_runs_its_downloaded_client_in_its_private_home(self) -> None:
        wrapper = (self.project_root / "config/app/Discord/Discord.sh").read_text()

        self.assertIn('discord_home="/home/max/app/Discord"', wrapper)
        self.assertIn('--bind "$discord_home" "$sandbox_home"', wrapper)
        self.assertIn("--ro-bind /usr/share/discord /usr/share/discord", wrapper)
        self.assertIn('    "${namespace_args[@]}" \\\n', wrapper)
        self.assertIn('    "${session_bus_binds[@]}" \\\n', wrapper)
        # Calls: microphone, speakers, camera.
        self.assertIn('    "${audio_binds[@]}" \\\n', wrapper)
        self.assertIn('    "${camera_binds[@]}" \\\n', wrapper)
        # No wallet and no system bus.
        self.assertNotIn("sandbox_bus_secret_rules", wrapper)
        self.assertNotIn("system_bus_binds", wrapper)
        self.assertNotIn("--no-sandbox", wrapper)

    def test_discord_tray_names_do_not_collide_with_other_sandboxes(self) -> None:
        # Tray names hold the owner's process id; the other sandboxes' main
        # processes are process 2. Discord is started by a shell, so it is
        # process 3 and owns the "-3-" names.
        wrapper = (self.project_root / "config/app/Discord/Discord.sh").read_text()

        self.assertIn(
            "-- /usr/bin/bash -c '/usr/share/discord/discord \"$@\"; exit \"$?\"' discord",
            wrapper,
        )
        for prefix in ("org.freedesktop", "org.kde"):
            for number in (1, 2):
                self.assertIn(
                    f"--own={prefix}.StatusNotifierItem-3-{number}", wrapper
                )

    def test_wechat_mounts_the_vendor_runtime_and_media_devices(self) -> None:
        wrapper = (self.project_root / "config/app/WeChat/WeChat.sh").read_text()

        self.assertIn("--ro-bind /opt/wechat /opt/wechat", wrapper)
        self.assertIn('"/opt/wechat/wechat"', wrapper)
        self.assertIn('--setenv QT_QPA_PLATFORM "$qt_platform"', wrapper)
        self.assertIn("camera_binds", wrapper)
        self.assertIn("audio_binds", wrapper)


if __name__ == "__main__":
    unittest.main()
